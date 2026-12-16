# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Citations: which entries a comment or step note names, kept as its text now reads."""

import html
import json
import re

from django.db import transaction
from django.utils import timezone

from plane.db.models import IssueComment
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import find
from plane.ext.knowledge.models import Citation, Entry
from plane.ext.models import WorkItemStep
from plane.utils.exception_logger import log_exception

TAG = re.compile(r"<[^>]*>")


def on_activity(rows):
    """Cite what newly written comments and step notes name. Never raises."""
    try:
        with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
            for row in rows:
                if row.issue_id and row.field == "comment" and row.verb != "deleted":
                    _comments(row)
                elif row.issue_id and row.field == "step":
                    _notes(row)
    except Exception as e:
        log_exception(e)


def _comments(row):
    said = IssueComment.objects.filter(issue_id=row.issue_id)
    # a comment created over v1 writes a row without its id; the same words cite the same entries
    said = said.filter(pk=row.issue_comment_id) if row.issue_comment_id else said.filter(comment_html=row.new_value)
    for comment in said.select_for_update(of=("self",)):  # so the last edit's text is what stays cited
        # a space per tag: words in two paragraphs aren't one word
        _sync(row, comment.actor, html.unescape(TAG.sub(" ", comment.comment_html)), comment=comment)


def steps_of(value):
    """The steps an activity row's old or new value holds, by id."""
    found = json.loads(value) if value else []
    return {step["id"]: step for step in (found if isinstance(found, list) else [found])}


def _notes(row):
    old, new = steps_of(row.old_value), steps_of(row.new_value)
    changed = {pk: step["note"] for pk, step in new.items() if step["note"] != old.get(pk, {}).get("note", "")}
    for step in WorkItemStep.objects.filter(pk__in=changed):
        _sync(row, row.actor, changed[str(step.pk)], step=step)


def _sync(row, writer, text, **place):
    """Make the citations of one comment or note match its text. It cites only what its writer can read."""
    addresses = find(text) if writer else []
    entries = Reader(writer, row.workspace.slug).entries_at(addresses) if addresses else []
    there = Citation.objects.filter(**place)
    there.exclude(entry__in=entries).delete()
    cited = set(there.values_list("entry_id", flat=True))
    new = [entry for entry in entries if entry.pk not in cited]
    if new:
        Citation.objects.bulk_create([Citation(entry=entry, issue_id=row.issue_id, **place) for entry in new])
        Entry.objects.filter(pk__in=[entry.pk for entry in new]).update(last_cited_at=timezone.now())
