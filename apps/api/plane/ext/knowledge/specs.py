# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A work item's spec: there with the item, baselined when the item first starts, and closed with it."""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.db import transaction
from django.utils import timezone

from plane.db.models import Issue, IssueActivity, State
from plane.ext.effects.core import CLOSED_GROUPS
from plane.ext.knowledge.addresses import Address
from plane.ext.knowledge.models import Doc, Revision
from plane.ext.knowledge.operations import lock
from plane.utils.exception_logger import log_exception

SPEC, STARTED = Doc.Kind.SPEC, "started"
OPENING = "Nothing was written here when this was baselined."


def address_of(issue):
    return Address("spec", project=issue.project.identifier, number=issue.sequence_id)


def is_closed(issue):
    return issue.state is not None and issue.state.group in CLOSED_GROUPS


def ensure(issues):
    """Create the specs these items lack."""
    issues = list(issues)
    have = set(Doc.objects.filter(kind=SPEC, issue__in=issues).values_list("issue_id", flat=True))
    missing = [
        Doc(
            workspace_id=issue.workspace_id,
            kind=SPEC,
            issue=issue,
            status="closed" if is_closed(issue) else "draft",
        )
        for issue in issues
        if issue.pk not in have
    ]
    if missing:
        Doc.objects.bulk_create(missing, ignore_conflicts=True)  # someone else may be creating the same one


def on_activity(rows):
    """Follow the items these rows create or move. Never raises."""
    for row in rows:
        created = row.verb == "created" and not row.field
        if not row.issue_id or not (created or row.field in ("state", "intake")):  # an intake accept moves the item
            continue
        try:
            with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
                _follow(row)
        except Exception as e:
            log_exception(e)


def _follow(row):
    issue = Issue.objects.select_related("project").filter(pk=row.issue_id).first()
    if issue is None:
        return
    lock(issue.workspace_id, address_of(issue))
    issue = Issue.objects.select_related("state", "project").get(pk=issue.pk)  # as it is now that we hold the lock
    ensure([issue])
    doc = Doc.objects.filter(kind=SPEC, issue=issue).first()
    if doc is None:
        return
    groups = _groups([row.old_identifier, row.new_identifier]) if row.field == "state" else {}
    _set_status(doc, issue, groups.get(row.old_identifier))
    if row.field == "state":
        starts = groups.get(row.new_identifier) == STARTED and groups.get(row.old_identifier) != STARTED
        first = starts and not _started_before(row)
    else:  # created in a started state, or accepted into one: no state row says so
        starts, first = issue.state is not None and issue.state.group == STARTED, False
    if not starts:
        return
    moved_at = _moved_at(row)
    from plane.ext.knowledge.baselines import approved_by  # it imports this module

    if approved_by(issue, moved_at):  # its baseline stands
        if doc.baseline_id is None:  # or it's missing: protect the spec, and record no time, so readiness still says so
            baseline(doc, moved_at, Doc.Via.START)
            Doc.objects.filter(pk=doc.pk).update(baselined_at=None)
        return
    # the first move also corrects what its item's own late "created" row recorded
    if doc.baselined_at is None or (first and doc.baselined_at <= moved_at):
        baseline(doc, moved_at, Doc.Via.START)


def _groups(state_ids):
    found = State.all_state_objects.filter(pk__in=[pk for pk in state_ids if pk])
    return dict(found.values_list("pk", "group"))


def _started_before(row):
    """Whether an earlier row already had the item in a started state."""
    earlier = IssueActivity.objects.filter(issue_id=row.issue_id, field="state", epoch__lte=row.epoch or 0)
    moves = earlier.exclude(pk=row.pk).values_list("old_identifier", "new_identifier")
    return STARTED in _groups({pk for move in moves for pk in move}).values()


def _moved_at(row):
    """When the item moved: the row itself may be written much later."""
    return datetime.fromtimestamp(row.epoch, dt_timezone.utc) if row.epoch else row.created_at


def _set_status(doc, issue, old_group):
    closed = is_closed(issue)
    if closed and doc.status != "closed":
        status = "closed"
    elif not closed and doc.status == "closed" and old_group in CLOSED_GROUPS:
        status = "draft"  # reopened; its baseline still keeps it from being free to edit
    else:
        return
    Doc.objects.filter(pk=doc.pk).update(status=status, updated_at=timezone.now())


def baseline(doc, at, via, by=None):
    """Record the revision that was current at `at`, and what set it (`via`, and `by` whose approval). Call it holding
    the doc's lock."""
    applied = Revision.objects.filter(doc=doc, status=Revision.Status.APPLIED)
    # a move's time is in whole seconds, so what was applied within that second counts as before it
    revision = applied.filter(decided_at__lt=at + timedelta(seconds=1)).order_by("-decided_at", "-created_at").first()
    if revision is None:
        revision = Revision(
            workspace_id=doc.workspace_id,
            doc=doc,
            issue_id=doc.issue_id,
            address=doc.address.doc,
            status=Revision.Status.APPLIED,
            level=0,
            reason=OPENING,
            decided_at=at,
        )
        revision.save(disable_auto_set_user=True)
    record(doc, revision, at, via, by)


def record(doc, revision, at, via, by=None):
    Doc.objects.filter(pk=doc.pk).update(
        baseline=revision, baselined_at=at, baselined_via=via, baselined_by=by, updated_at=timezone.now()
    )
