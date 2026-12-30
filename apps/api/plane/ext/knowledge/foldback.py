# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What an item learned that no doc records yet: the owner's words, sources in other repos, public docs, and the
design of an idea it's the last to build.

The list is worked out for nobody in particular, so whether it's empty never depends on who asks. A reader is
shown only the rows they may read."""

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.db.models import Q

from plane.db.models import Description, Issue, IssueActivity, IssueComment, IssueLabel, IssueRelation
from plane.ext.effects.core import CLOSED_GROUPS, written_note
from plane.ext.effects.plugins import WAIT_SOURCE
from plane.ext.epics.scope import epic_scope
from plane.ext.knowledge import identities, specs
from plane.ext.knowledge.addresses import AddressError, parse
from plane.ext.knowledge.causes import Cause, _bare, posted_by, spoken
from plane.ext.knowledge.citations import steps_of
from plane.ext.knowledge.models import Doc, Entry, FeatureChange, FoldbackMark, KeptComment, LocalMark, Repo, Revision
from plane.ext.knowledge.scope import LABEL, LARGE, address_of_feature, name_of
from plane.ext.knowledge.sources import _split
from plane.ext.models import WorkItemStep

TWIN = timedelta(seconds=60)  # how soon after a note its step posts it as a comment
NO_OWNER = "The config doesn't say who the owner is, so their comments and step notes can't be listed."
SETTLE = (
    "The last open item that implements this idea: reconcile the design with what shipped, move its lasting "
    "decisions into feature docs or profiles, then mark it settled."
)


@dataclass
class Row:
    group: str  # answers, sources, docs or designs
    data: dict
    cleared: bool
    key: tuple = ()  # what a foldback mark names it by
    place: dict = field(default_factory=dict)  # the mark's own fields
    project_id: object = None  # who reads it, when that's not whoever reads the item
    issue_id: object = None


@dataclass
class Foldback:
    item: object
    started: bool = False
    since: datetime | None = None  # None on a started item: from its creation
    problem: str | None = None
    rows: list = field(default_factory=list)

    @property
    def empty(self):
        return self.problem is None and all(row.cleared for row in self.rows)

    def counts(self, at):
        return self.started and (self.since is None or at >= self.since)


def collect(pks):
    """{item id: its Foldback}, cleared rows included, in a fixed number of queries."""
    issues = Issue.objects.filter(pk__in=pks).select_related("project", "state").defer(*LARGE)
    found = {issue.pk: Foldback(issue) for issue in issues}
    if found:
        _starts(found)
        _answers(found)
        _features(found)
        _designs(found)
    return found


@epic_scope("all")
def all_empty(pks):
    """Those of these items with nothing left to fold back, in a fixed number of queries."""
    return {pk for pk, one in collect(pks).items() if one.empty}


def is_empty(issue_id):
    """Whether nothing is left to fold back, hidden from a reader or not. False for an item that isn't there."""
    return issue_id in all_empty([issue_id])


@epic_scope("all")  # an item list hides epics, and the idea may be one
def foldback(reader, pks):
    """{item id: its list} for those of these items the reader can read."""
    found = collect(reader.issues().filter(pk__in=pks).values_list("pk", flat=True))
    wanted = {row.issue_id for one in found.values() for row in one.rows if row.issue_id}
    readable = set(reader.issues().filter(pk__in=wanted).values_list("pk", flat=True)) if wanted else set()
    out = {}
    for pk, one in found.items():
        since = (one.since or one.item.created_at) if one.started else None
        data = {"since": since, "empty": one.empty, "problem": one.problem}
        data.update({group: [] for group in ("answers", "sources", "docs", "designs")})
        for row in one.rows:
            if not row.cleared and shown(row, reader, readable):
                data[row.group].append(row.data)
        out[pk] = data
    return out


def shown(row, reader, readable):
    if row.project_id:
        return row.project_id in reader.projects
    return row.issue_id is None or row.issue_id in readable


# since when


def _starts(found):
    """From the first move into a started state. An approval may baseline an item before that, so a baseline says only
    that an item closed with no move on record was open before: its row is on the way."""
    moves = defaultdict(list)
    rows = IssueActivity.objects.filter(issue__in=found, field="state").order_by("epoch", "created_at")
    for row in rows.only("issue_id", "old_identifier", "new_identifier", "epoch", "created_at"):
        moves[row.issue_id].append(row)
    ids = {pk for rows in moves.values() for row in rows for pk in (row.old_identifier, row.new_identifier)}
    groups = specs._groups(ids)
    still = [pk for pk, one in found.items() if not moves[pk] and specs.is_closed(one.item)]
    docs = Doc.objects.filter(kind=Doc.Kind.SPEC, issue__in=still, baseline__isnull=False)
    baselined = set(docs.values_list("issue_id", flat=True))

    def started(state_id):
        return state_id is not None and groups.get(state_id, specs.STARTED) == specs.STARTED  # a state that's gone too

    for pk, one in found.items():
        state = one.item.state
        one.started = state is not None and state.group == specs.STARTED or pk in baselined
        for row in moves[pk]:
            if started(row.old_identifier):  # it had started before the first move we know of
                one.started = True
                break
            if started(row.new_identifier):
                one.started, one.since = True, specs._moved_at(row)
                break


# the owner's words


@dataclass
class Said:
    """One thing an owner wrote: a comment, one that was purged, or a step note."""

    issue_id: object
    actor_id: object
    at: datetime
    text: str
    cleared: bool
    changed: str | None
    key: tuple = ()
    place: dict = field(default_factory=dict)
    comment: object = None
    step: object = None
    note: object = None
    words: str = ""  # a hash of the text, when that is gone

    def __post_init__(self):
        self.words = self.words or hashed(self.text)

    def data(self):
        if self.comment and self.changed != "purged":
            mark = {"route": "local-marks", "body": {"comment": self.comment}}
        else:
            kind, *ids = self.key
            mark = {"route": "foldback-marks", "body": dict(zip(("note", "step") if ids[1:] else (kind,), ids))}
        return {
            "comment": self.comment,
            "step": self.step,
            "note": self.note,
            "text": self.text.strip(),
            "by": self.actor_id,
            "said_at": self.at,
            "changed": self.changed,
            "mark": mark,
        }


def hashed(text):
    return hashlib.sha256(_bare(text).encode()).hexdigest()


def said_at(comment):
    """When its words last changed. Its description keeps that: v1 takes a comment's `created_at` from the request,
    and a delete moves its `updated_at`."""
    return comment.description.updated_at if comment.description else comment.updated_at


def _answers(found):
    try:
        owners = identities.owners()
    except identities.IdentityError:
        for one in found.values():
            one.problem = NO_OWNER
        return
    comments = [*_comments(found, owners), *_purged(found, owners)]
    by_words = defaultdict(list)
    for said in comments:
        by_words[said.issue_id, said.actor_id, said.words].append(said)
    notes = []
    for note in _notes(found, owners):
        same = by_words[note.issue_id, note.actor_id, note.words]
        twin = next((said for said in same if timedelta(0) <= said.at - note.at <= TWIN), None)
        if twin is None:
            notes.append(note)
        else:  # its step posted it too: one thing said, listed once
            same.remove(twin)
            twin.cleared = twin.cleared or note.cleared
    for said in sorted([*comments, *notes], key=lambda said: said.at):
        one = found[said.issue_id]
        if one.counts(said.at):
            one.rows.append(Row("answers", said.data(), said.cleared, said.key, said.place))


def _standing():
    return Revision.objects.filter(status__in=(Revision.Status.PROPOSED, Revision.Status.APPLIED))


def _comments(found, owners):
    comments = IssueComment.all_objects.filter(
        Q(actor__in=owners) | Q(description__created_by__in=owners), issue__in=found
    )
    comments = list(comments.select_related("description").order_by("created_at", "id"))
    waits = _by_waits(comments)
    comments = [comment for comment in comments if comment.pk not in waits]
    cited = defaultdict(list)
    for pk, at in _standing().filter(cause_comment__in=comments).values_list("cause_comment_id", "created_at"):
        cited[pk].append(at)
    marked = dict(LocalMark.objects.filter(comment__in=comments).values_list("comment_id", "text"))
    writers = {comment.pk: posted_by(comment, owners) for comment in comments}
    before = _before_edits(comments, writers)
    for comment in comments:
        at, writer = said_at(comment), writers[comment.pk]
        cleared = any(when >= at for when in cited[comment.pk]) or marked.get(comment.pk) == comment.comment_html
        if _taken_back(comment, writer) and not cleared:
            continue
        changed = None
        if comment.deleted_at:
            changed = "deleted"
        elif (
            comment.actor_id != writer
            or comment.updated_by_id not in (None, writer)
            or _worded_by_others(comment, writer)
        ):
            changed = "edited"
        yield Said(
            comment.issue_id,
            writer,
            at,
            spoken(before.get(comment.pk, comment.comment_html)),
            cleared,
            changed,
            comment=comment.pk,
        )


def _worded_by_others(comment, writer):
    """Whether somebody else changed the text last. Its description keeps that; the comment only who saved it last."""
    last = comment.description or comment
    return last.updated_by_id not in (None, writer)


def _before_edits(comments, writers):
    """{comment id: what it said before others edited it}, from the history, which keeps the text an edit replaced."""
    touched = {c.pk: c.issue_id for c in comments if _worded_by_others(c, writers[c.pk])}
    if not touched:
        return {}
    rows = IssueActivity.objects.filter(
        issue__in=set(touched.values()),  # the index
        field="comment",
        verb="updated",
        old_identifier__in=touched,
    )
    before = {}
    for row in rows.order_by("created_at", "id"):
        if row.actor_id != writers[row.old_identifier]:
            before.setdefault(row.old_identifier, row.old_value or "")
        elif row.new_value:  # blank when the edit left the words alone
            before.pop(row.old_identifier, None)
    return before


def _taken_back(comment, writer):
    """Whether its writer deleted it. A delete records who did it as it saves, so one that came after the last save
    doesn't say who."""
    return (
        comment.deleted_at is not None and comment.updated_by_id == writer and comment.updated_at >= comment.deleted_at
    )


def _by_waits(comments):
    """The ids of those that post what a wait wrote. The mark on a comment isn't enough, as any member can set it:
    the history must hold the wait's note."""
    marked = [comment for comment in comments if comment.external_source == WAIT_SOURCE]
    if not marked:
        return set()
    rows = IssueActivity.objects.filter(
        issue__in={comment.issue_id for comment in marked},
        field="step",
        squadron_provenance__client_agent__startswith="wait:",
    )
    notes = defaultdict(list)
    for row in rows:
        for step in steps_of(row.new_value).values():
            notes[row.issue_id, _bare(step["note"])].append(row.created_at)
    return {
        comment.pk
        for comment in marked
        for at in notes[comment.issue_id, _bare(Cause(None, comment=comment).text)]
        if timedelta(0) <= said_at(comment) - at <= TWIN
    }


def _purged(found, owners):
    kept = list(KeptComment.objects.filter(issue__in=found, actor__in=owners))
    marked = set(FoldbackMark.objects.filter(kept__in=kept).values_list("kept_id", flat=True))
    for row in kept:
        text = spoken(row.text)
        cleared = row.cleared or row.pk in marked
        key, place = ("purged", str(row.comment)), {"kept": row}
        yield Said(
            row.issue_id, row.actor_id, row.said_at, text, cleared, "purged", key, place, row.comment, words=row.words
        )


def _notes(found, owners):
    """Every note they wrote, from the history: another write may have replaced it, or its step be gone."""
    rows = IssueActivity.objects.filter(issue__in=found, field="step", actor__in=owners)
    notes = []
    for row in rows.select_related("squadron_provenance").order_by("created_at", "id"):
        provenance = getattr(row, "squadron_provenance", None)
        if provenance and provenance.client_agent.startswith("wait:"):
            continue
        old, new = steps_of(row.old_value), steps_of(row.new_value)
        for step_id in new:
            text = written_note([*old.values()], [*new.values()], step_id)
            if text.strip():
                notes.append((row, step_id, text))
    steps = {step_id for _, step_id, _ in notes}
    now = {str(pk): note for pk, note in WorkItemStep.objects.filter(pk__in=steps).values_list("pk", "note")}
    local = {str(pk): text for pk, text in LocalMark.objects.filter(step__in=steps).values_list("step_id", "text")}
    marks = FoldbackMark.objects.filter(activity__in=[row for row, _, _ in notes])
    marked = {(activity, str(step)) for activity, step in marks.values_list("activity_id", "step")}
    cited = set()
    revisions = _standing().filter(cause_step__in=steps)
    for step_id, at, quote in revisions.values_list("cause_step_id", "created_at", "quote"):
        # a revision speaks of the note as it stood, so of one of them
        before = [(row, text) for row, step, text in notes if step == str(step_id) and row.created_at <= at]
        if before and _bare(quote) in _bare(before[-1][1]):
            cited.add((before[-1][0].pk, str(step_id)))
    for row, step_id, text in notes:
        place = (row.pk, step_id)
        yield Said(
            row.issue_id,
            row.actor_id,
            row.created_at,
            text,
            place in cited or place in marked or local.get(step_id) == text,
            None if now.get(step_id) == text else "replaced",
            ("note", str(row.pk), step_id),
            {"activity": row, "step": step_id},
            step=step_id if step_id in now else None,
            note=row.pk,
        )


def keep(sender, instance, origin=None, **kwargs):
    """Before a comment is erased for good, keep what an owner said in it, unless that was dealt with or they deleted
    it themselves. If this fails, so does the erasing."""
    if getattr(origin, "model", type(origin)) not in (IssueComment, Description):
        return  # its item or project is erased with it
    writer = posted_by(instance, identities.owners()) if identities.readable() else instance.actor_id
    if writer is None or _by_waits([instance]):
        return
    at = said_at(instance)
    recorded = Revision.objects.filter(
        cause_comment=instance, status=Revision.Status.APPLIED, created_at__gte=at
    )  # not one that waits: its reject would have to put the words back
    local = LocalMark.objects.filter(comment=instance, text=instance.comment_html)
    cleared = recorded.exists() or local.exists()
    if _taken_back(instance, writer) and not cleared:
        return
    text = _before_edits([instance], {instance.pk: writer}).get(instance.pk, instance.comment_html)
    values = {
        "issue_id": instance.issue_id,
        "actor_id": writer,
        "text": "" if cleared else text,
        "words": hashed(spoken(text)),
        "said_at": at,
        "cleared": cleared,
    }
    KeptComment.objects.get_or_create(comment=instance.pk, defaults=values)


# the features it changes


def _features(found):
    changes = FeatureChange.objects.filter(issue__in=found, feature__deleted_at__isnull=True)
    changes = list(changes.select_related("feature__project").order_by("feature__slug"))
    if not changes:
        return
    docs = Doc.objects.filter(kind=Doc.Kind.FEATURE, feature__in={change.feature_id for change in changes})
    entries = Entry.objects.filter(
        doc__in=docs.exclude(status="retired"), kind=Entry.Kind.SOURCE, status=Entry.Status.ACTIVE
    )
    sources = defaultdict(list)
    for entry in entries.select_related("doc__feature__project"):
        sources[entry.doc.feature_id].append(entry)
    labels = IssueLabel.objects.filter(
        issue__in=found, label__deleted_at__isnull=True, label__name__startswith=LABEL
    ).values_list("issue_id", "label__name")
    own = defaultdict(set)
    for issue_id, name in labels:
        own[issue_id].add(name.removeprefix(LABEL))
    repos = Repo.objects.filter(workspace__in={one.item.workspace_id for one in found.values()}).exclude(github="")
    by_github = {(repo.workspace_id, repo.github.lower()): repo.name for repo in repos}
    marks = FoldbackMark.objects.filter(issue__in=found).values_list("issue_id", "feature_id", "entry_id")
    marked = {(issue_id, feature or entry) for issue_id, feature, entry in marks}

    for change in changes:
        one, feature = found[change.issue_id], change.feature
        address, public = address_of_feature(feature), []
        for entry in sources[feature.pk]:
            if entry.public_docs:
                public.append({"address": entry.address, "target": entry.target, "text": entry.body})
                continue
            repo = _repo_of(entry.target, one.item.workspace_id, by_github)
            if repo is None or repo in own[one.item.pk]:
                continue
            data = {
                "address": entry.address,
                "target": entry.target,
                "text": entry.body,
                "repo": repo,
                "feature": address,
                "mark": {"route": "foldback-marks", "body": {"source": entry.address}},
            }
            cleared = (one.item.pk, entry.pk) in marked
            key, place = ("source", entry.address), {"entry": entry}
            one.rows.append(Row("sources", data, cleared, key, place, project_id=feature.project_id))
        if public:
            mark = {"route": "foldback-marks", "body": {"feature": address}}
            data = {"feature": address, "sources": public, "mark": mark}
            cleared = (one.item.pk, feature.pk) in marked
            key, place = ("feature", address), {"feature": feature}
            one.rows.append(Row("docs", data, cleared, key, place, project_id=feature.project_id))


def _repo_of(target, workspace_id, by_github):
    """The name of the repo a source is in, or None when it's in none we know."""
    try:
        address = parse(target)
    except AddressError:
        host, path = _split(target)
        github = "/".join(path[:2]).lower().removesuffix(".git") if host in ("github.com", "www.github.com") else None
        return by_github.get((workspace_id, github))
    return address.name if address.form == "file" else None


# the ideas it implements


def _is_open(issue):
    return not (issue.state and issue.state.group in CLOSED_GROUPS)


def _designs(found):
    asked = [pk for pk, one in found.items() if _is_open(one.item)]
    built = IssueRelation.objects.filter(relation_type="implemented_by")
    ideas = set(built.filter(related_issue__in=asked).values_list("issue_id", flat=True)) if asked else ()
    if not ideas:
        return
    designs = Doc.objects.filter(kind=Doc.Kind.DESIGN, issue__in=ideas, issue__deleted_at__isnull=True)
    designs = list(designs.exclude(status="settled").select_related("issue__project"))
    builders = defaultdict(set)
    rows = built.filter(issue__in=ideas, related_issue__deleted_at__isnull=True)
    for row in rows.select_related("related_issue__state"):
        if _is_open(row.related_issue):
            builders[row.issue_id].add(row.related_issue_id)
    waiting = Revision.objects.filter(doc__in=designs, status=Revision.Status.PROPOSED)
    settling = {
        doc_id
        for doc_id, operations in waiting.values_list("doc_id", "operations")
        if any(op.get("op") == "doc" and op.get("status") == "settled" for op in operations)
    }
    for design in sorted(designs, key=lambda doc: name_of(doc.issue)):
        if len(builders[design.issue_id]) != 1:
            continue
        (last,) = builders[design.issue_id]
        if last in found:
            data = {
                "address": str(design.address),
                "idea": name_of(design.issue),
                "status": design.status,
                "text": SETTLE,
            }
            found[last].rows.append(Row("designs", data, design.pk in settling, issue_id=design.issue_id))
