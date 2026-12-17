# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Wait steps: a `wait: <type> k=v ...` line in a step's detail, finished by Plane when its event lands.
An `ends: <type> k=v ...` line does the same for a step that stays its actor's."""

import json
import re
from fnmatch import fnmatchcase

from django.db import transaction

from plane.ext.waits import config
from plane.ext.waits.children import Children
from plane.ext.waits.foldback import Foldback
from plane.utils.exception_logger import log_exception

LINE_RE = re.compile(r"^[ \t]*(wait|ends):[ \t]*([\w-]+)([^\n]*)$", re.M | re.I)  # one line
PARAM_RE = re.compile(r"^([A-Za-z_][\w-]*)=(\S+)$")
SCAN = 500  # newest rows of the type's field looked at per decision
SWAP = 10  # seconds two resets handled at once may be stamped out of order
PLUGINS = {plugin.name: plugin for plugin in (Children(), Foldback())}
DONE, FAILED, RESET = "done", "failed", "reset"
HEAD_RE = re.compile(r"^[ \t]*head:[ \t]*`?([0-9a-f]{7,40})\b", re.M | re.I)  # a delivery note's commit


class WaitError(ValueError):
    pass


def _lines(detail, line):
    # any casing names a known type; a capitalised line with another word is prose
    return [
        m
        for m in LINE_RE.finditer(detail or "")
        if m.group(1).lower() == line and (m.group(1) == line or m.group(2).lower() in known(line))
    ]


def parse(detail, line="wait"):
    """(type, {param: value}) from the first line of this kind, None without one; WaitError when it's malformed."""
    match = next(iter(_lines(detail, line)), None)
    if not match:
        return None
    params = {}
    for token in match.group(3).split():
        found = PARAM_RE.match(token)
        if not found:
            raise WaitError(f"{line} parameter {token!r} is not key=value")
        params[found.group(1)] = found.group(2)
    return match.group(2).lower(), params


def known(line="wait"):
    """{name: required params} for the line's configured and plug-in types; plug-ins win a name clash."""
    found = {name: tuple(spec["params"]) for name, spec in config.types(line).items()}
    if line == "wait":
        found.update({name: tuple(plugin.params) for name, plugin in PLUGINS.items()})
    return found


def validate(detail):
    """Raise WaitError when the detail's wait or ends line names an unknown type or the wrong parameters."""
    for line in config.LINES:
        _validate(detail, line)
    ends = len(_lines(detail, "ends"))
    if ends > 1:
        raise WaitError("a step takes one ends line")
    if ends and _lines(detail, "wait"):
        raise WaitError("a step takes a wait line or an ends line, not both")


def _validate(detail, line):
    parsed = parse(detail, line)
    if parsed is None:
        return
    name, params = parsed
    types = known(line)
    if name not in types:
        raise WaitError(f"unknown {line} type {name!r}; known: {', '.join(sorted(types))}")
    missing = [p for p in types[name] if p not in params]
    if missing:
        raise WaitError(f"{line}: {name} needs {', '.join(missing)}")
    # a plug-in's name is never a configured wait
    spec = {} if line == "wait" and name in PLUGINS else config.types(line).get(name, {})
    extra = [p for p in params if p not in types[name] and p not in spec.get("optional", ())]
    if extra:
        raise WaitError(f"{line}: {name} takes no {', '.join(extra)}")
    for key, pattern in spec.get("match", {}).items():
        if key in params and not re.fullmatch(pattern, params[key]):
            raise WaitError(f"{line}: {name} {key}={params[key]} doesn't match {pattern}")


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
    # `{row[key]}` is another value of the same row; a blank one is left out, so a pattern naming it matches nothing
    texts = {key: _text(value) for key, value in (data or {}).items()}
    fill = {"row": {key: _escape(text) for key, text in texts.items() if text}}
    fill.update({key: _escape(value) for key, value in params.items()})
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
        except (KeyError, IndexError, ValueError):  # a pattern naming a parameter or row value that is missing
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


class Events:
    """The rows that speak for one wait, oldest first: its verdicts, and the resets that moved its head."""

    def __init__(self, spec, issue_id, params):
        from plane.db.models import IssueActivity

        self.spec, self.same = spec, spec.get("same")
        self.pin = params.get(spec["since"]) if spec.get("since") else None
        self.seen, self.left, self.verdicts, self.moves = set(), set(), [], []
        verbs = {spec[o]["verb"] for o in (DONE, FAILED, RESET) if spec.get(o)}
        rows = (
            IssueActivity.objects.filter(issue_id=issue_id, field=spec["field"], verb__in=verbs)
            .only("id", "issue_id", "field", "verb", "new_value", "comment", "actor_id", "created_at")
            .order_by("-created_at")[:SCAN]
        )
        for index, row in enumerate(reversed(rows)):
            outcome = classify(spec, row, params)
            if outcome is None:
                continue
            value = _value(row) or {}
            head = value.get(self.same) if self.same else None
            self.seen.add(str(head or ""))
            if outcome in (DONE, FAILED):
                self.verdicts.append((index, outcome, row, head))
            else:
                self._move(index, row, head, value.get(spec.get("prior")), value.get(spec.get("order")))

    def _move(self, index, row, head, prior, at):
        self.left.add(prior)
        if self.moves and at and self.moves[-1][4] and at < self.moves[-1][4]:
            # it came before the last one and was written late, unless it starts from it: then the stamps swapped
            if prior != self.moves[-1][2] or self.moves[-1][4] - at > SWAP:
                return
        if self.same and self.moves:
            _, _, last, last_prior, _ = self.moves[-1]
            if head == last:  # a repeat
                return
            if head == last_prior and prior != last:  # a late event for the head the last one replaced
                return
        self.moves.append((index, row, head, prior, at))

    @property
    def head(self):
        """The newest head a reset moved to, or None."""
        return self.moves[-1][2] if self.moves else None

    def moved_by(self, row):
        return bool(self.moves) and self.moves[-1][1].id == row.id

    def moved_from(self, judged):
        """Whether the head has moved on from this one, which has a verdict."""
        if self.head in (None, judged):
            return False
        at = self.moves[-1][4]
        came = max((row.created_at.timestamp() for _, _, row, head in self.verdicts if head == judged), default=0)
        # a push that came before the verdict, with none seen starting from this head, led up to it
        return not at or at >= came or bool(self.left & {None, judged})

    def failed_on(self, text):
        """The head whose failure reads like this note, or None."""
        for _, outcome, row, head in reversed(self.verdicts):
            if outcome == FAILED and note(self.spec, outcome, row) == text:
                return head
        return None

    def decide(self):
        """(DONE or FAILED, row) for the newest head, or None."""
        if self.pin and not any(head.startswith(self.pin) for head in self.seen):
            return None  # the named commit's events aren't in yet
        # a verdict may land before its own push, so it counts from the last move to another head on,
        # or from when that move came if its row was written late
        others = self.moves[:-1] if self.same else self.moves
        since, _, _, _, at = others[-1] if others else (-1, None, None, None, None)
        for index, outcome, row, head in reversed(self.verdicts):
            if index <= since and not (at and row.created_at.timestamp() > at):
                break
            if not self.same or self.head is None or head == self.head:
                return outcome, row
        return None


def decide(spec, issue_id, params):
    return Events(spec, issue_id, params).decide()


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


def _line_of(step):
    """(line, type, params) of the line that finishes this step, or None."""
    for line in config.LINES:
        try:
            parsed = parse(step.detail, line)
        except WaitError:
            continue
        if parsed:
            return line, *parsed
    return None


def _finish(issue, step, status, text, actor_id, name, result=None):
    from plane.ext.steps import write_step

    data = {"status": status, "note": text, "result": result}
    # `wait:` for an ends line too: it tells every reader that Plane, not the actor, finished the step
    write_step(issue, step, data, actor_id, f"wait:{name}")


def _headed(step):
    """(name, spec, params) when the step waits on a type whose verdicts are for one head, else None."""
    name, params = _wait_of(step) or (None, None)
    spec = None if name in PLUGINS else config.types().get(name)
    return (name, spec, params) if spec and spec.get("same") else None


def _path(issue_id):
    from plane.ext.models import WorkItemStep

    path = WorkItemStep.objects.filter(issue_id=issue_id).order_by(*WorkItemStep.ORDER)
    return [step for step in path if step.status != "skipped"]


def reopen(issue, actor_id):
    """Set a done wait back to pending when its head has moved on and the step after it is still open."""
    path = _path(issue.id)
    for step, after in zip(path, path[1:]):
        passed = (step.result or {}).get("head")  # set only when Plane finished it
        if step.status != DONE or not passed or after.status not in after.OPEN:
            continue
        wait = _headed(step)
        if not wait:
            continue
        name, spec, params = wait
        if Events(spec, issue.id, params).moved_from(passed):
            _finish(issue, step, "pending", "", actor_id, name)


def head_mismatch(issue_id, step_ids):
    """Why one of these steps can't be done: its note's `head:` isn't the commit the wait before it passed on."""
    path = _path(issue_id)
    for wait, step in zip(path, path[1:]):
        named = HEAD_RE.search(step.note or "") if str(step.id) in step_ids else None
        if not named or not _headed(wait):
            continue
        sha = named.group(1).lower()
        if wait.status in wait.OPEN:
            return f"{step.title!r} can't be done at {sha}: {wait.title!r} before it hasn't passed. Finish or skip it."
        passed = (wait.result or {}).get("head")
        if passed and not passed.startswith(sha):
            return f"{step.title!r} can't be done at {sha}: {wait.title!r} before it passed on {passed}"
    return None


def evaluate(issue_id, actor_id, row=None):
    """Finish the item's current wait or ends step if its event is in, then the next one; `row` is the new event."""
    from plane.db.models import Issue

    issue = Issue.all_objects.select_for_update(of=("self",)).filter(pk=issue_id).first()
    if issue is None:
        return
    reopen(issue, actor_id)
    for _ in range(100):  # one pass per step finished; a path is never this long
        step = _current(issue_id)
        found = step and _line_of(step)
        if not found:
            return
        line, name, params = found
        if line == "ends" and step.status != "pending":
            return  # its actor marked it failed
        if line == "wait" and name in PLUGINS:
            found = PLUGINS[name].decide(issue_id, params) if step.status == "pending" else None
            if not found:
                return
            _finish(issue, step, found[0], found[1], actor_id, name)
            row = None
            continue
        spec = config.types(line).get(name)
        if spec is None:
            return
        kind = classify(spec, row, params) if row is not None else None
        if step.status != "pending" and kind is None:
            return
        events = Events(spec, issue_id, params)
        found = events.decide()
        outcome, source = found or (None, None)
        text = note(spec, outcome, source) if found else ""
        if step.status == outcome and step.note == text:
            return
        if step.status != "pending":  # a failure moves only for a push or for this row's own verdict
            judged = events.failed_on(step.note) if events.same else None
            if kind == RESET and events.moved_by(row) and (judged is None or events.moved_from(judged)):
                _finish(issue, step, "pending", "", actor_id, name)
                row = None
                continue
            if found is None or source.id != row.id:
                return
        if found is None:
            return
        head = (_value(source) or {}).get(events.same) if events.same else None
        result = {"head": head} if outcome == DONE and head else None
        _finish(issue, step, outcome, text, actor_id, name, result)
        if outcome != DONE:
            return
        row = None


def _work(rows):
    fields = {spec["field"] for name, spec in config.types().items() if name not in PLUGINS}
    fields.update(spec["field"] for spec in config.types("ends").values())
    plugin_fields = {field for plugin in PLUGINS.values() for field in plugin.fields}
    for row in rows:
        if not row.issue_id:
            continue
        if row.field == "step":
            evaluate(row.issue_id, row.actor_id)
        elif row.field in fields:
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
