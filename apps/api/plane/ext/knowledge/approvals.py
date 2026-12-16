# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Whether the owner approved what a revision says it comes from: a plan comment, or an entry of a design."""

import html
import json
import re

from django.utils.html import strip_tags

from plane.db.models import IssueActivity, IssueComment, IssueRelation
from plane.ext.effects.core import finishes
from plane.ext.knowledge import causes, identities
from plane.ext.knowledge.addresses import parse
from plane.ext.knowledge.models import Doc, Entry
from plane.ext.knowledge.operations import RevisionError

PLAN = re.compile(r"\s*plan\s*—")
STEP = "approve plan"  # the title of the owner's step
APPROVED = ("approved", "building", "settled")  # a design's statuses after its session
NAMES = (Entry.Kind.RULE, Entry.Kind.DECISION, Entry.Kind.MUST_HOLD)


def lineage(issue):
    """The ids of the item, those above it, and the ideas any of them implements."""
    found = []
    while issue is not None and issue.pk not in found:
        found.append(issue.pk)
        issue = issue.parent
    ideas = IssueRelation.objects.filter(
        related_issue__in=found, relation_type="implemented_by", issue__deleted_at__isnull=True
    )
    return {*found, *ideas.values_list("issue_id", flat=True)}


def check(reader, item, data):
    """Refuse a `plan` the owner didn't approve for `item`."""
    if not isinstance(data, dict) or set(data) not in ({"comment", "quote"}, {"entry"}):
        raise RevisionError('plan takes "comment" and "quote", or "entry"')
    if "entry" in data:
        _entry(reader, item, data["entry"])
    else:
        _comment(reader, item, data)


def _entry(reader, item, text):
    address = parse(text)
    entry = reader.entry_at(address) if address.key else None
    if entry is None or entry.doc.kind != Doc.Kind.DESIGN or entry.doc.issue_id not in lineage(item):
        raise RevisionError(f"plan: {text!r} is not an entry of a design this item builds")
    if entry.status != Entry.Status.ACTIVE or entry.kind not in NAMES:
        raise RevisionError(f"plan: {text!r} is not an active rule, decision or must hold")
    if entry.doc.status not in APPROVED:
        raise RevisionError(f"plan: {entry.doc.address} isn't approved yet")


def _is_plan(comment):
    return bool(PLAN.match(html.unescape(strip_tags(comment.comment_html))))


def _comment(reader, item, data):
    cause = causes.find(reader, data)
    if not _is_plan(cause.comment) or cause.issue.pk not in lineage(item):
        raise RevisionError("plan: that comment is not a plan of this item")
    if cause.short_quote() or not cause.holds_quote():
        raise RevisionError(f"plan: quote at least {causes.MIN_WORDS} words of the plan, exactly")
    said = cause.comment.updated_at  # not created_at, which v1 takes from the request
    # deleted ones count, so deleting the approved plan doesn't bring back the one it replaced
    later = IssueComment.all_objects.filter(issue_id=cause.issue.pk, updated_at__gt=said)
    if any(_is_plan(comment) for comment in later):
        raise RevisionError("plan: a newer plan replaced that one")
    if not _approved(cause.issue.pk, said):
        raise RevisionError("plan: the owner hasn't approved that plan as it now reads")


def _approved(issue_id, since):
    """Whether an owner finished an Approve plan step after `since`, by the row their own act wrote."""
    rows = IssueActivity.objects.filter(issue_id=issue_id, field="step", created_at__gt=since)
    for row in rows.select_related("squadron_provenance"):
        provenance = getattr(row, "squadron_provenance", None)
        if not identities.is_owner(row.actor_id) or (provenance and provenance.client_agent.startswith("wait:")):
            continue
        old, new = (json.loads(value) if value else None for value in (row.old_value, row.new_value))
        done = {step_id for step_id, outcome in finishes(old, new) if outcome == "done"}
        steps = new if isinstance(new, list) else [new]
        if any(str(step["id"]) in done and step["title"].strip().casefold() == STEP for step in steps if step):
            return True
    return False
