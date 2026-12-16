# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Confirming: marking an entry as what the owner stands behind. Callers check that the act is the owner's own."""

from django.db import transaction
from django.utils import timezone

from plane.ext.effects.core import finishes
from plane.ext.knowledge import identities
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import listed
from plane.ext.knowledge.citations import steps_of
from plane.ext.knowledge.models import Entry
from plane.utils.exception_logger import log_exception


def confirm(entries):
    """Confirm the active ones among `entries`, a queryset."""
    # an update, so it can't undo what a revision writes to the same entry meanwhile
    now = timezone.now()
    entries.filter(status=Entry.Status.ACTIVE).update(confirmed=True, last_confirmed_at=now, updated_at=now)


def unconfirm(entries):
    entries.update(confirmed=False, updated_at=timezone.now())


def touched(edit):
    """An owner proposed or accepted this revision: confirm every entry it touches."""
    confirm(Entry.objects.filter(doc=edit.doc, key__in=edit.touched))


def written(edit, done):
    """A revision applied on the owner's quoted words: confirm what it wrote, not what it only edits."""
    keys = [op["result"]["touches"][-1] for op in done if op["op"] in ("add", "supersede")]
    confirm(Entry.objects.filter(doc=edit.doc, key__in=keys))


def on_activity(rows):
    """Confirm the entries listed on each step an owner finished as done. Never raises."""
    try:
        with transaction.atomic():  # a savepoint: a failure here must not abort the caller's write
            for row in rows:
                if row.issue_id and row.field == "step" and identities.is_owner(row.actor_id):
                    _approved(row)
    except Exception as e:
        log_exception(e)


def _approved(row):
    old, new = steps_of(row.old_value), steps_of(row.new_value)
    for step_id, outcome in finishes(list(old.values()), list(new.values())):
        addresses = listed(new[step_id]["detail"]) if outcome == "done" else []
        if addresses:
            entries = Reader(row.actor, row.workspace.slug).entries_at(addresses)
            confirm(Entry.objects.filter(pk__in=[entry.pk for entry in entries]))
