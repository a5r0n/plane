# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What an approval agreed to: the baselines it records, those it should have and didn't, and what that makes of a
design."""

import logging
import re
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from plane.db.models import IssueRelation
from plane.ext.effects.core import resolve
from plane.ext.knowledge import identities, specs
from plane.ext.knowledge.approvals import STEP
from plane.ext.knowledge.models import Doc
from plane.ext.knowledge.operations import lock
from plane.ext.models import WorkItemStep
from plane.utils.exception_logger import log_exception

log = logging.getLogger("plane.ext.knowledge")

SPEC, DESIGN = Doc.Kind.SPEC, Doc.Kind.DESIGN
SESSION = "design session"  # the title of the owner's live step, which may be renamed and keep its kind
SESSION_KIND = re.compile(r"^[ \t]*kind:[ \t]*design[ \t]*$", re.M | re.I)
RELATIONS = ("implemented_by", "implements")


def agree(ctx, design):
    """The `baseline` effect."""
    if ctx.step.status != WorkItemStep.Status.DONE:
        return
    by = _approver(ctx)
    if not identities.is_owner(by):  # or an agent could move the baseline past its own changes
        log.warning("%s not baselined: only an owner's approval records a baseline", ctx.issue.id)
        return
    specs.ensure([ctx.issue])
    at = max(timezone.now(), ctx.step.finished_at or timezone.now())  # never before the finish it answers
    _record(ctx.issue, SPEC, at, by)
    if not design:
        return
    if not _owners_act(ctx):  # an approved design lets agents make binding changes at level 1
        log.warning("design of %s not baselined: only an owner's own finish approves one", ctx.issue.id)
        return
    doc = _record(ctx.issue, DESIGN, at, by)
    if doc is None:
        log.warning("design of %s not baselined: there is none to approve", ctx.issue.id)
        return
    Doc.objects.filter(pk=doc.pk, status="drafting").update(status="approved", updated_at=timezone.now())
    _build([ctx.issue.pk])


def _record(issue, kind, at, by):
    """Baseline the item's doc of this kind as it stands, and return it; None when there is none that's open."""
    lock(issue.workspace_id, Doc(kind=kind, issue=issue).address)
    doc = Doc.objects.filter(kind=kind, issue=issue).exclude(status="settled").first()
    if doc is not None:
        specs.baseline(doc, at, Doc.Via.APPROVAL, by)
    return doc


def _approver(ctx):
    """Whose approval it was: an owner's own step is theirs, also when an agent records an approval they gave in a
    comment; any other step is its finisher's. A finish that a wait set off is nobody's."""
    if _by_wait(ctx):
        return None
    actor = ctx.step.actor_id
    return actor if actor and identities.is_owner(actor) else ctx.actor_id


def _owners_act(ctx):
    return identities.is_owner(ctx.actor_id) and not _by_wait(ctx)


def _by_wait(ctx):
    """A wait runs its effects as whoever set it off, who approved nothing."""
    return ctx.provenance["agent"].startswith("effect:wait:")


# what is missing


def _asks(step):
    """(whether the step agrees a spec, whether it's a design session, whether it names the design itself)."""
    title = step.title.strip().casefold()
    session = title == SESSION or bool(SESSION_KIND.search(step.detail))
    values = [value for name, value in resolve(step.detail, step.actor_id).get("done", []) if name == "baseline"]
    return title == STEP or session or bool(values), session, "design" in values


def _finished(issue_ids):
    """The done steps we know the time of, oldest first. One finished before that was kept has none."""
    steps = WorkItemStep.objects.filter(issue__in=issue_ids, status=WorkItemStep.Status.DONE)
    return steps.filter(finished_at__isnull=False).order_by("finished_at")


def approved_by(issue, at):
    """Whether a step that agrees the spec was done by `at`, a time in whole seconds."""
    return any(_asks(step)[0] for step in _finished([issue.pk]).filter(finished_at__lt=at + timedelta(seconds=1)))


def missed(issue_ids):
    """{item id: {doc kind: (the newest done step that should have baselined that doc and didn't, the doc or None)}}"""
    docs = {(doc.issue_id, doc.kind): doc for doc in Doc.objects.filter(kind__in=(SPEC, DESIGN), issue__in=issue_ids)}
    found = defaultdict(dict)
    for step in _finished(issue_ids):
        agrees, session, named = _asks(step)
        design = docs.get((step.issue_id, DESIGN))
        if design is not None and design.status == "settled":
            session = named = False
        for kind, wanted in ((SPEC, agrees), (DESIGN, named or (session and design is not None))):
            doc = docs.get((step.issue_id, kind))
            if wanted and (doc is None or doc.baselined_at is None or doc.baselined_at < step.finished_at):
                found[step.issue_id][kind] = (step, doc)
    return found


# a design being built


def on_activity(rows):
    """An item started, or was linked to the idea it implements: that idea's approved design is being built.
    Never raises."""
    for row in rows:
        if not row.issue_id or row.field not in ("state", "intake", *RELATIONS):
            continue
        try:
            with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
                ideas = IssueRelation.objects.filter(relation_type="implemented_by", related_issue=row.issue_id)
                _build([row.issue_id, *ideas.values_list("issue_id", flat=True)])
        except Exception as e:
            log_exception(e)


def _build(ideas):
    """Only an approved design: one still drafting would skip the owner's approval."""
    begun = IssueRelation.objects.filter(
        issue__in=ideas,
        relation_type="implemented_by",
        related_issue__deleted_at__isnull=True,
        related_issue__state__group__in=(specs.STARTED, "completed"),
    )
    designs = Doc.objects.filter(kind=DESIGN, status="approved", issue__in=begun.values("issue_id"))
    for doc in designs.select_related("issue__project").order_by("pk"):
        lock(doc.workspace_id, doc.address)
        Doc.objects.filter(pk=doc.pk, status="approved").update(status="building", updated_at=timezone.now())
