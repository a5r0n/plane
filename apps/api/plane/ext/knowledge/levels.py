# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The level of a revision: the rules it falls under, and the highest level the policy gives any of them.

Code says which rules apply and the policy says their levels. What no rule names falls under `record`."""

import logging

from django.db.models import Q

from plane.db.models import Issue, IssueActivity, IssueRelation, State
from plane.ext.knowledge.models import Doc, Entry, LevelsPolicy
from plane.ext.knowledge.operations import ENTRY_COLUMNS
from plane.ext.knowledge.policy import RULES, PolicyError, check

log = logging.getLogger("plane.ext.knowledge")

KIND, DOC = Entry.Kind, Doc.Kind
# every other kind binds, so a new kind does until it's listed here
LOOSE = {KIND.BEHAVIOUR, KIND.FACT, KIND.QUESTION, KIND.INCIDENT, KIND.TEXT, KIND.SOURCE}
TIGHT = {KIND.MUST_HOLD, KIND.OUT_OF_SCOPE, KIND.DONE}
# what sits in these sections reads as a rule, whatever its kind
BINDING_SECTIONS = {"Rules", "Board rules", "Rules and decisions", "Goal", "Must hold", "Out of scope", "Done"}
PROFILES = {DOC.PROJECT_PROFILE, DOC.REPO_PROFILE}
ITEM_DOCS = {DOC.FEATURE, DOC.PRODUCT, *PROFILES}  # the docs an item's own code may make false
SHAPING = ("backlog", "unstarted", "triage")
FORWARD = ("planned", "alpha", "beta", "live")  # a feature's statuses in the order it moves forward


def load(workspace_id):
    """The workspace's policy, or None when there is none or it can't be trusted."""
    row = LevelsPolicy.objects.filter(workspace_id=workspace_id).first()
    if row is None:
        return None
    try:
        return check(row.policy)
    except PolicyError as exc:
        log.error("levels policy of workspace %s ignored: %s", workspace_id, exc)
        return None


def reviewers(policy):
    return set(policy["reviewers"]) if policy else set()


def level(rules, policy, reworded=False):
    """0 to 2, or None when it can't be told: without a policy only L0 is known."""
    if reworded:  # whatever the policy says: the confirmation would cover words the owner never saw
        return 2
    if policy is None:
        return 0 if all(RULES[rule][0] == 0 for rule in rules) else None
    levels = {rule["id"]: rule["level"] for rule in policy["knowledge"]}
    return max(levels[rule] for rule in rules)


def is_free(edit):
    """Whether nothing the doc says is agreed yet. Ask before the edit runs."""
    doc, form = edit.doc, edit.address.form
    if form == "design":
        return doc is None or doc.status == "drafting"
    if form != "spec" or (doc and (doc.status != "draft" or doc.baseline_id)):
        return False
    state = edit.issue.state
    return state is not None and state.group in SHAPING and not _ever_started(edit.issue)


def _ever_started(issue):
    """Whether it ever left shaping: moving it back must not free a spec that was agreed."""
    states = State.all_state_objects.filter(project_id=issue.project_id, group__in=SHAPING)
    shaping = list(states.values_list("pk", flat=True))
    rows = IssueActivity.objects.filter(issue_id=issue.pk, field="state")
    return rows.filter(~Q(old_identifier__in=shaping) | ~Q(new_identifier__in=shaping)).exists()


def builders(issue):
    """The items that build the design on `issue`: those it's implemented by, and its sub-items."""
    linked = IssueRelation.objects.filter(
        issue=issue, relation_type="implemented_by", related_issue__deleted_at__isnull=True
    ).values("related_issue")
    found = Issue.objects.filter(Q(pk__in=linked) | Q(parent=issue)).exclude(is_draft=True)
    return found.exclude(state__group="triage")


def all_built(issue):
    """Whether every item that builds its design is Done: cancelled ones aside, and at least one Done."""
    groups = set(builders(issue).values_list("state__group", flat=True)) - {"cancelled"}
    return groups == {"completed"}


def binds(entry):
    return entry.kind not in LOOSE or entry.section in BINDING_SECTIONS


class Judge:
    """The rules one run of an edit falls under. `planned` is whether the owner approved it as part of a plan."""

    def __init__(self, edit, free, item=None, planned=False, challenged=None, policy=None):
        self.edit, self.free, self.item = edit, free, item
        # a rule the policy doesn't name yet isn't in force: the change falls under the one before it
        self.named = {rule["id"] for rule in policy["knowledge"]} if policy else set()
        self.planned, self.challenged = planned and item is not None, challenged
        self.reworded = False  # whether it edits what a confirmed entry says, which only an owner's own act may
        self.unproven = False  # whether it replaces a fact without saying where the new one is from

    def rules(self, done):
        found = set()
        for op, changed in zip(done, self.edit.changed, strict=True):
            found |= getattr(self, f"_{op['op']}", self._other)(op, changed) or {"record"}
        return sorted(found, key=list(RULES).index)

    @property
    def kind(self):
        return self.edit.doc.kind

    def _other(self, op, changed):
        return {"record"}

    def _levels(self, op, changed):
        return {"policy"}

    # records

    def _doc(self, op, changed):
        found, before = {"note"}, op["result"]["before"] or {}
        was = before.get("status", Doc.STATUSES[self.kind][0])
        if op.get("status", was) != was:
            if self._settles_built(op):
                found.add("settle_done")
            else:
                # from drafting, settling would skip the owner's approval
                settles = self.kind == DOC.DESIGN and op["status"] == "settled" and was != "drafting" and self.item
                found.add("item_change" if settles else "retire" if op["status"] == "retired" else "record")
        if op.get("budget", before.get("budget")) != before.get("budget"):
            found.add("record")
        return found

    def _settles_built(self, op):
        """Only the status, to settled, of a design whose builders are all Done."""
        only = set(op) - {"op", "result"} == {"status"}
        design = self.kind == DOC.DESIGN and op["status"] == "settled" and self.edit.issue is not None
        return "settle_done" in self.named and only and design and all_built(self.edit.issue)

    def _feature(self, op, changed):
        found, before = set(), op["result"]["before"] or {}
        was = before.get("status", "planned")
        if op.get("status", was) != was:
            now = op["status"]
            # a feature made in this revision had no status to move forward from
            forward = bool(before) and was in FORWARD and now in FORWARD and FORWARD.index(now) > FORWARD.index(was)
            forward = forward and self.item is not None and "feature_forward" in self.named
            found.add("feature_forward" if forward else "feature_status")
        if set(op) - {"op", "result", "status"} or not found:
            found.add("item_change" if self.item else "record")
        return found

    def _changes(self, op, changed):
        if self.free:
            return {"free"}
        return {"record"} if op.get("remove") else {"note"}

    # entries

    def _add(self, op, changed):
        _, new = changed
        return self._gains(new) | self._overrides(new)

    def _edit(self, op, changed):
        (old,), new = changed
        found = self._alters(old, new, replaces=False) | self._overrides(new)
        said = (*ENTRY_COLUMNS, "overrides_id")  # all but its watches
        if old.confirmed and any(getattr(old, field) != getattr(new, field) for field in said):
            self.reworded = True
            if not found & {"charter", "rule", "override"}:
                found = found - {"free"} | {"confirmed"}
        return found

    def _supersede(self, op, changed):
        olds, new = changed
        found = self._overrides(new)
        for old in olds:
            found |= self._alters(old, new)
            if not self.free and binds(old) and not binds(new):
                found.add("retire")  # a rule turned into something that doesn't bind
            if old.kind == KIND.FACT and not self.free and not (op.get("from_source") or "").strip():
                self.unproven = True
        if len(olds) > 1 and not self.free:
            found.add("retire")
        return found

    def _retire(self, op, changed):
        ((old,), _) = changed
        if self.kind == DOC.CHARTER and binds(old):
            return {"charter"}
        return {"free"} if self.free else {"retire"}

    @staticmethod
    def _overrides(entry):
        return {"override"} if entry.overrides_id else set()

    def _gains(self, entry):
        if self.free:
            return {"free"}
        if not binds(entry):
            return self._loose()
        if self.kind == DOC.CHARTER:
            return {"charter"}
        if self.kind == DOC.SPEC and entry.kind in TIGHT:
            return {"tighten"}
        return {"planned" if self.planned else "rule"}

    def _loose(self):
        return {"note", "item_change"} if self.item and self.kind in ITEM_DOCS else {"note"}

    def _alters(self, old, new, replaces=True):
        if self.free:
            return {"free"}
        if not binds(old):
            found = self._gains(new) if binds(new) else self._loose()
            if old.confirmed and "item_change" not in found:
                found = found | {"confirmed"}
            return found
        if self.kind == DOC.CHARTER:
            return {"charter"}
        if not old.confirmed:
            return {"unconfirmed"}
        challenged = replaces and self.challenged is not None and self.challenged.pk == old.pk
        if challenged and self.item and self.kind in PROFILES:
            return {"challenge"}
        return {"planned" if self.planned else "rule"}
