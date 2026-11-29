# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Wait steps: a `wait: <type> k=v ...` line in a step's detail, finished by Plane when its event lands."""

import json
import re
from fnmatch import fnmatchcase

from django.db import transaction

from plane.ext.waits import config
from plane.ext.waits.children import PLUGINS
from plane.utils.exception_logger import log_exception

WAIT_RE = re.compile(r"^[ \t]*(wait):[ \t]*([\w-]+)([^\n]*)$", re.M | re.I)  # one line
PARAM_RE = re.compile(r"^([A-Za-z_][\w-]*)=(\S+)$")
SCAN = 500  # newest rows of the type's field looked at per decision
DONE, FAILED, RESET = "done", "failed", "reset"


class WaitError(ValueError):
    pass


def parse(detail):
    """(type, {param: value}) from the first wait line, None without one; WaitError when it's malformed."""
    # any casing names a known type; a capitalised line with another word is prose
    match = next(
        (m for m in WAIT_RE.finditer(detail or "") if m.group(1) == "wait" or m.group(2).lower() in known()),
        None,
    )
    if not match:
        return None
    params = {}
    for token in match.group(3).split():
        found = PARAM_RE.match(token)
        if not found:
            raise WaitError(f"wait parameter {token!r} is not key=value")
        params[found.group(1)] = found.group(2)
    return match.group(2).lower(), params


def known():
    """{name: required params} for configured and plug-in types; plug-ins win a name clash."""
    found = {name: tuple(spec["params"]) for name, spec in config.types().items()}
    found.update({name: tuple(plugin.params) for name, plugin in PLUGINS.items()})
    return found


def validate(detail):
    """Raise WaitError when the detail's wait line names an unknown type or the wrong parameters."""
    parsed = parse(detail)
    if parsed is None:
        return
    name, params = parsed
    types = known()
    if name not in types:
        raise WaitError(f"unknown wait type {name!r}; known: {', '.join(sorted(types))}")
    missing = [p for p in types[name] if p not in params]
    if missing:
        raise WaitError(f"wait: {name} needs {', '.join(missing)}")
    extra = [p for p in params if p not in types[name]]
    if extra:
        raise WaitError(f"wait: {name} takes no {', '.join(extra)}")
    spec = {} if name in PLUGINS else config.types().get(name, {})  # a plug-in's name is never configured
    for key, pattern in spec.get("match", {}).items():
        if not re.fullmatch(pattern, params[key]):
            raise WaitError(f"wait: {name} {key}={params[key]} doesn't match {pattern}")


def _escape(value):
    return re.sub(r"([*?\[])", r"[\1]", value)


def _value(row):
    try:
        data = json.loads(row.new_value) if row.new_value else None
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _text(value):
    if isinstance(value, list):
        # a name repeated across runs reads once
        return ", ".join(dict.fromkeys(str(v) for v in value))
    return "" if value is None else str(value)


def _matches(matcher, row, data, params):
    if row.verb != matcher["verb"]:
        return False
    fill = {key: _escape(value) for key, value in params.items()}
    if "new_value" in matcher and not fnmatchcase(row.new_value or "", matcher["new_value"].format_map(fill)):
        return False
    for key, pattern in matcher.get("json", {}).items():
        if data is None or key not in data or not fnmatchcase(_text(data[key]), str(pattern).format_map(fill)):
            return False
    return True


def classify(spec, row, params):
    """DONE, FAILED or RESET when the row matches that outcome of the type, else None."""
    if row.field != spec["field"]:
        return None
    data = _value(row)
    for outcome in (RESET, FAILED, DONE):
        matcher = spec.get(outcome)
        try:
            if matcher and _matches(matcher, row, data, params):
                return outcome
        except (KeyError, IndexError, ValueError):  # a pattern naming a parameter the step lacks
            return None
    return None


def note(spec, outcome, row):
    template = (spec.get(outcome) or {}).get("note")
    if not template:
        return row.comment or ""
    data = {key: _text(value) for key, value in (_value(row) or {}).items()}
    try:
        return config.Blank().format(template, **data)
    except Exception:
        return row.comment or ""


def decide(spec, issue_id, params):
    """(DONE or FAILED, row) from the newest rows back to the last reset, or None."""
    from plane.db.models import IssueActivity

    verbs = {spec[o]["verb"] for o in (DONE, FAILED, RESET) if spec.get(o)}
    rows = (
        IssueActivity.objects.filter(issue_id=issue_id, field=spec["field"], verb__in=verbs)
        .only("id", "issue_id", "field", "verb", "new_value", "comment", "actor_id", "created_at")
        .order_by("-created_at")[:SCAN]
    )
    candidates, same = [], spec.get("same")
    for row in rows:
        outcome = classify(spec, row, params)
        if outcome in (DONE, FAILED):
            if not same:
                return outcome, row
            candidates.append((outcome, row))
        elif outcome == RESET:  # with `same`, only a verdict for the pushed head counts
            head = (_value(row) or {}).get(same)
            return next(((o, r) for o, r in candidates if (_value(r) or {}).get(same) == head), None)
    return candidates[0] if candidates else None


def _current(issue_id):
    from plane.ext.models import WorkItemStep

    return (
        WorkItemStep.objects.filter(issue_id=issue_id, status__in=WorkItemStep.OPEN)
        .order_by(*WorkItemStep.ORDER)
        .first()
    )


def _wait_of(step):
    try:
        return parse(step.detail)
    except WaitError:
        return None


def _finish(issue, step, status, text, actor_id, name):
    from plane.ext.steps import write_step

    write_step(issue, step, {"status": status, "note": text}, actor_id, f"wait:{name}")


def evaluate(issue_id, actor_id, row=None):
    """Finish the item's current wait step if its event is in, then the next one; `row` is the new event."""
    from plane.db.models import Issue

    issue = Issue.all_objects.select_for_update(of=("self",)).filter(pk=issue_id).first()
    if issue is None:
        return
    types = config.types()
    for _ in range(100):  # one pass per step finished; a path is never this long
        step = _current(issue_id)
        wait = step and _wait_of(step)
        if not wait:
            return
        name, params = wait
        if name in PLUGINS:
            found = PLUGINS[name].decide(issue_id, params) if step.status == "pending" else None
            if not found:
                return
            _finish(issue, step, found[0], found[1], actor_id, name)
            row = None
            continue
        spec = types.get(name)
        if spec is None:
            return
        kind = classify(spec, row, params) if row is not None else None
        if step.status != "pending" and kind is None:
            return
        found = decide(spec, issue_id, params)
        if step.status != "pending":  # a failure moves only for a push or for this row's own verdict
            if kind == RESET and found is None:
                _finish(issue, step, "pending", "", actor_id, name)
                return
            if found is None or found[1].id != row.id:
                return
        if found is None:
            return
        outcome, source = found
        text = note(spec, outcome, source)
        if step.status == outcome and step.note == text:
            return
        _finish(issue, step, outcome, text, actor_id, name)
        if outcome != DONE:
            return
        row = None


def _work(rows):
    types = config.types()
    by_field = {}
    for name, spec in types.items():
        if name not in PLUGINS:
            by_field.setdefault(spec["field"], []).append(spec)
    plugin_fields = {field for plugin in PLUGINS.values() for field in plugin.fields}
    for row in rows:
        if not row.issue_id:
            continue
        if row.field == "step":
            evaluate(row.issue_id, row.actor_id)
        elif row.field in by_field:
            evaluate(row.issue_id, row.actor_id, row)
        if row.field in plugin_fields:
            for plugin in PLUGINS.values():
                if row.field in plugin.fields:
                    for issue_id in plugin.affected(row):
                        evaluate(issue_id, row.actor_id)


def on_activity(rows):
    """After activity rows are written: finish the wait steps they decide. Never raises."""
    rows = [row for row in rows or [] if getattr(row, "field", None)]
    if not rows:
        return
    try:
        with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
            _work(rows)
    except Exception as e:
        log_exception(e)
