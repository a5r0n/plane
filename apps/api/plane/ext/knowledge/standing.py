# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What keeps a waiting proposal from being accepted: what it changes has changed since, or a newer proposal changes
it too."""

from collections import defaultdict

from django.db.models import Q

from plane.ext.knowledge.addresses import parse
from plane.ext.knowledge.models import Entry, Revision
from plane.ext.knowledge.operations import Edit, RevisionError, entry_state

ON_ENTRIES = ("edit", "supersede", "retire")


def changed(operations):
    """{what these operations change: how it was}: an entry by its key, or the doc or record by the operation's name.
    Only the first change of each: a later one saw what the first had made of it."""
    found = {}
    for op in operations:
        before = op["result"]["before"]
        if op["op"] in ON_ENTRIES:
            for key, state in before.items():
                found.setdefault(("entry", key), state)
        elif op["op"] != "add":
            found.setdefault((op["op"], ""), before)
    return found


def newer(one, other):
    return (one.created_at, str(one.pk)) > (other.created_at, str(other.pk))


def held_by(revision):
    """A newer waiting proposal that changes what this one changes, or None."""
    mine = set(changed(revision.operations))
    if not mine:
        return None
    place = Q(address=revision.address) | (Q(doc=revision.doc_id) if revision.doc_id else Q())
    waiting = Revision.objects.filter(place, workspace=revision.workspace_id, status=Revision.Status.PROPOSED)
    return next(
        (
            one
            for one in waiting.order_by("-created_at")
            if newer(one, revision) and mine & set(changed(one.operations))
        ),
        None,
    )


class Standing:
    """The marks on a reader's waiting proposals."""

    def __init__(self, reader):
        self.reader = reader
        self.now = {}  # address: what its waiting proposals change, as it stands
        self.places = defaultdict(list)
        for row in reader.revisions().filter(status=Revision.Status.PROPOSED).order_by("-created_at", "id"):
            self.places["address", row.address].append(row)
            if row.doc_id:
                self.places["doc", row.doc_id].append(row)

    def of(self, revision):
        return {"out_of_date": self.out_of_date(revision), "overlaps": self.overlaps(revision)}

    def overlaps(self, revision):
        """The other waiting proposals that change the same thing, newest first."""
        mine = changed(revision.operations)
        near = {row.pk: row for row in self.places["address", revision.address]}
        near |= {row.pk: row for row in self.places["doc", revision.doc_id]}
        found = []
        for row in sorted(near.values(), key=lambda row: (row.created_at, str(row.pk)), reverse=True):
            shared = mine.keys() & changed(row.operations).keys()
            if row.pk == revision.pk or not shared:
                continue
            on = sorted(f"{revision.address}#{key}" if key else revision.address for _, key in shared)
            found.append(
                {"id": row.pk, "newer": newer(row, revision), "on": list(dict.fromkeys(on)), "reason": row.reason}
            )
        return found

    def out_of_date(self, revision):
        """Whether what it changes is no longer as it was: the comparison an accept makes."""
        was = changed(revision.operations)
        if not was:
            return False
        if revision.address not in self.now:
            self.now[revision.address] = self._now(revision)
        now = self.now[revision.address]
        # what isn't there yet is made by the proposal itself
        return now is None or any(now.get(what) not in (None, state) for what, state in was.items())

    def _now(self, revision):
        """What the waiting proposals at this one's address change, as it stands; None when its target is gone."""
        try:
            edit = Edit(revision.workspace_id, parse(revision.address), self.reader, None)
        except RevisionError:
            return None
        named = {what for row in self.places["address", revision.address] for what in changed(row.operations)}
        now = {(kind, key): edit.state(kind) for kind, key in named if kind != "entry"}
        keys = [key for kind, key in named if kind == "entry"]
        if keys and edit.doc:
            entries = Entry.objects.filter(doc=edit.doc, key__in=keys)
            entries = entries.select_related("overrides__doc").prefetch_related("watches__repo")
            now |= {("entry", entry.key): entry_state(entry) for entry in entries}
        return now
