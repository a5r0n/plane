# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Parse a step's `actions:` and `on <outcome>:` lines, resolve them with the defaults, and run the
effects when the step finishes."""

import json
import logging
import re

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from plane.ext.effects import config
from plane.ext.effects.plugins import PLUGINS, EffectError
from plane.utils.exception_logger import log_exception

log = logging.getLogger("plane.ext.effects")

ON_RE = re.compile(r"^[ \t]*on[ \t]+([\w-]+)[ \t]*:[ \t]*([^\n]*)$", re.M)  # lowercase `on` only
ACTIONS_RE = re.compile(r"^[ \t]*actions[ \t]*:[ \t]*([^\n]*)$", re.M)
OUTCOMES = ("done", "failed")
OPEN = ("pending", "failed")
CLOSED_GROUPS = ("completed", "cancelled")

__all__ = ["EffectError"]


def _plugin_of(token):
    name, eq, _ = token.partition("=")
    plugin = PLUGINS.get(name)
    return plugin if plugin is not None and plugin.takes_value in (bool(eq), None) else None  # None: either way


def _effect_shaped(text):
    first = (text.split() or [""])[0]
    return bool(re.match(r"^[\w-]+(=|$)", first)) and (_plugin_of(first) is not None or "=" in first)


def parse_effects(text, outcome="done"):
    """[(name, value or None), ...]; a value runs until the next effect word, so it may hold spaces."""
    out = []
    for token in text.split():
        plugin = _plugin_of(token)
        if plugin is not None:
            _, eq, value = token.partition("=")
            out.append([plugin.name, value if eq else None])
        elif out and out[-1][1] is not None:
            out[-1][1] += " " + token
        else:
            raise EffectError(f"unknown effect {token!r}; known: {', '.join(sorted(PLUGINS))}")
    for name, value in out:
        if value is not None and not value.strip():
            raise EffectError(f"{name}= needs a value")
        if outcome not in PLUGINS[name].outcomes:
            raise EffectError(f"on {outcome}: takes no {name}")
    return [tuple(pair) for pair in out]


def parse_actions(text):
    """[{"label", "outcome", "note"}, ...] from `Label=outcome[+note], ...`."""
    out, seen = [], set()
    for item in (part.strip() for part in text.split(",")):
        if not item:
            continue
        label, eq, rhs = item.rpartition("=")
        label = label.strip()
        if not eq or not label:
            raise EffectError(f"action {item!r} is not Label=outcome")
        outcome, _, flag = rhs.strip().partition("+")
        if outcome not in OUTCOMES:
            raise EffectError(f"action {label!r}: outcome must be {' or '.join(OUTCOMES)}")
        if flag not in ("", "note"):
            raise EffectError(f"action {label!r}: only +note may follow the outcome")
        if label in seen:
            raise EffectError(f"two actions are labelled {label!r}")
        seen.add(label)
        out.append({"label": label, "outcome": outcome, "note": flag == "note" or outcome == "failed"})
    return out


def parse(detail, strict=True):
    """{"actions": [...], "done": [...], "failed": [...]}, holding only the lines the detail has.
    Not strict, a bad line is logged and left out instead of raising."""
    found = {}

    def keep(key, read):
        try:
            if key in found:
                raise EffectError(f"a step takes one {'actions' if key == 'actions' else f'on {key}'} line")
            found[key] = read()
        except EffectError as exc:
            if strict:
                raise
            log.warning("step line ignored: %s", exc)

    for match in ACTIONS_RE.finditer(detail or ""):
        keep("actions", lambda m=match: parse_actions(m.group(1)))
    for match in ON_RE.finditer(detail or ""):
        outcome, text = match.group(1), match.group(2)
        if outcome not in OUTCOMES:
            if _effect_shaped(text):
                keep(outcome, lambda o=outcome: _unknown_outcome(o))
            continue  # prose such as "on main: run the tests"
        keep(outcome, lambda o=outcome, t=text: parse_effects(t, o))
    return found


def _unknown_outcome(outcome):
    raise EffectError(f"on {outcome}: unknown outcome; use on done or on failed")


def parse_lines(lines):
    """The same as parse() for {"actions": ..., "on done": ..., "on failed": ...} config lines."""
    found = {}
    if "actions" in lines:
        found["actions"] = parse_actions(lines["actions"])
    for outcome in OUTCOMES:
        if f"on {outcome}" in lines:
            found[outcome] = parse_effects(lines[f"on {outcome}"], outcome)
    return found


def validate(detail, project_id):
    """Raise EffectError when a line is malformed or names a state or member the project lacks."""
    parsed = parse(detail)
    for outcome in OUTCOMES:
        for name, value in parsed.get(outcome, []):
            PLUGINS[name].check(value, project_id)


def resolve(detail, actor_id):
    """A step's lines over the person defaults when its actor is one of the configured people."""
    own = parse(detail, strict=False)
    settings = config.settings()
    base = {}
    if actor_id and str(actor_id) in settings.get("people", []):
        base = parse_lines(settings.get("person", {}))
    return {**base, **own}


def actions_of(detail, actor_id):
    return resolve(detail, actor_id).get("actions", [])


def effects_of(detail, actor_id):
    """{"done": [{"effect", "value"}, ...], "failed": [...]}: what each outcome will run."""
    found = resolve(detail, actor_id)
    return {
        outcome: [{"effect": name, "value": value} for name, value in found.get(outcome, [])] for outcome in OUTCOMES
    }


def finishes(old, new):
    """[(step id, outcome)] for steps that moved from open to done or failed between two step payloads."""
    as_list = lambda value: value if isinstance(value, list) else [value] if value else []  # noqa: E731
    before = {str(step["id"]): step for step in as_list(old) if step.get("id")}
    out = []
    for step in as_list(new):
        prior = before.get(str(step.get("id")))
        if prior and prior["status"] in OPEN and step["status"] in OUTCOMES and step["status"] != prior["status"]:
            out.append((str(step["id"]), step["status"]))
    return out


def written_note(old, new, step_id):
    """The step's note when this write changed it, else "": an older note is never the finisher's."""
    as_list = lambda value: value if isinstance(value, list) else [value] if value else []  # noqa: E731
    find = lambda value: next((s for s in as_list(value) if str(s.get("id")) == step_id), {})  # noqa: E731
    note = find(new).get("note") or ""
    return note if note != (find(old).get("note") or "") else ""


def held(issue, settings):
    state = issue.state
    if state is None:
        return False
    hold = {name.lower() for name in settings.get("hold", [])}
    return state.group in CLOSED_GROUPS or state.name.lower() in hold


class Context:
    def __init__(self, issue, step, actor_id, provenance, note=""):
        from plane.db.models import Workspace
        from plane.ext.models import WorkItemStep

        self.issue, self.step, self.actor_id, self.provenance = issue, step, actor_id, provenance
        self.note = note  # the note the finishing write set
        self.path = list(WorkItemStep.objects.filter(issue_id=issue.id).order_by(*WorkItemStep.ORDER))
        self.slug = Workspace.objects.values_list("slug", flat=True).get(pk=issue.workspace_id)

    def _activity(self, kind, requested, current):
        from django.utils import timezone

        publish_activity(
            {
                "type": kind,
                "requested_data": json.dumps(requested, cls=DjangoJSONEncoder),
                "current_instance": None if current is None else json.dumps(current, cls=DjangoJSONEncoder),
                "issue_id": str(self.issue.id),
                "actor_id": str(self.actor_id),
                "project_id": str(self.issue.project_id),
                "epoch": int(timezone.now().timestamp()),
                "notification": True,
                "origin": _origin(),
            },
            self.provenance,
        )

    def publish_issue(self, requested, current):
        self._activity("issue.activity.updated", requested, current)
        publish_webhook(
            model_name="issue",
            model_id=str(self.issue.id),
            requested_data=requested,
            current_instance=json.dumps(current, cls=DjangoJSONEncoder),
            actor_id=str(self.actor_id),
            slug=self.slug,
            origin=_origin(),
        )

    def publish_comment(self, data, comment_id):
        data = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
        self._activity("comment.activity.created", data, None)
        publish_webhook(
            model_name="issue_comment",
            model_id=str(comment_id),
            requested_data=data,
            current_instance=None,
            actor_id=str(self.actor_id),
            slug=self.slug,
            origin=_origin(),
        )


def _origin():
    from plane.utils.host import base_host

    return base_host(request=None, is_app=True)


def publish_activity(kwargs, provenance):
    """issue_activity after commit, carrying the effect's provenance (a header already set wins)."""
    from plane.bgtasks.issue_activities_task import issue_activity
    from plane.ext.provenance import HEADER

    transaction.on_commit(lambda: issue_activity.apply_async(kwargs=kwargs, headers={HEADER: provenance}))


def publish_webhook(**kwargs):
    from plane.bgtasks.webhook_task import model_activity

    transaction.on_commit(lambda: model_activity.delay(**kwargs))


def run(issue_id, step_id, outcome, actor_id, cause, origin=None, note=""):
    """Apply a finished step's effects as `actor_id`; never raises and never undoes the finish."""
    try:
        with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
            _run(issue_id, step_id, outcome, actor_id, cause, origin or {}, note)
    except Exception as e:
        log_exception(e)


def _run(issue_id, step_id, outcome, actor_id, cause, origin, note=""):
    from plane.db.models import Issue
    from plane.ext.models import WorkItemStep

    step = WorkItemStep.objects.filter(pk=step_id).first()
    if step is None:
        return
    effects = resolve(step.detail, step.actor_id).get(outcome)
    if not effects:
        return
    settings = config.settings()
    hop = int(origin.get("hop") or 0)
    if hop >= settings.get("max_hops", 5):
        log.warning("effects of step %s on item %s stopped: %s hops deep", step_id, issue_id, hop)
        return
    issue = Issue.objects.select_related("state").filter(pk=issue_id).first()
    if issue is None:
        return
    if held(issue, settings):
        log.info("effects of step %s skipped: item %s is %s", step_id, issue_id, issue.state.name)
        return
    actor = actor_id or step.updated_by_id or step.created_by_id
    provenance = {
        "channel": origin.get("channel") or "api",
        "token": origin.get("token"),
        "session": origin.get("session") or "",
        "agent": f"effect:{cause}"[:255],
        "hop": hop + 1,
    }
    ctx = Context(issue, step, actor, provenance, note)
    for name, value in effects:
        try:
            with transaction.atomic():  # one effect failing leaves the others
                PLUGINS[name].apply(ctx, value)
        except Exception as e:
            log_exception(e)
            ctx.issue.refresh_from_db()
