# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What a revision came from: the comment or step note it names, and whether the owner wrote it."""

import html
import json
import re
import uuid
from dataclasses import dataclass

from django.utils.html import strip_tags

from plane.db.models import Issue, IssueActivity, IssueComment
from plane.ext.effects.core import written_note
from plane.ext.effects.plugins import WAIT_SOURCE
from plane.ext.knowledge import identities
from plane.ext.knowledge.operations import RevisionError
from plane.ext.models import WorkItemStep


MIN_WORDS = 3  # in a quote that isn't the whole text: one word is in most comments
QUOTED = re.compile(r"<blockquote\b[^>]*>(?:(?!<blockquote\b).)*?</blockquote>", re.DOTALL | re.IGNORECASE)


@dataclass
class Cause:
    issue: Issue
    comment: IssueComment | None = None
    step: WorkItemStep | None = None
    quote: str = ""

    @property
    def text(self):
        """What its writer said, without what a comment quotes of somebody else's."""
        if not self.comment:
            return self.step.note
        return spoken(self.comment.comment_html)

    def short_quote(self):
        return len(self.quote.split()) < MIN_WORDS and _bare(self.quote) != _bare(self.text)

    def holds_quote(self):
        """Compared without spaces: markup may sit between words."""
        wanted = _bare(self.quote)
        return bool(wanted) and wanted in _bare(self.text)

    def writer(self):
        """The id of the account whose words these are, or None when it can't be told."""
        return _comment_writer(self.comment) if self.comment else _note_writer(self.step)


def spoken(markup):
    """A comment's words, without what it quotes."""
    found = 1
    while found:  # innermost first
        markup, found = QUOTED.subn("", markup)
    return html.unescape(strip_tags(markup))


def _bare(text):
    return re.sub(r"\s+", "", text).casefold()


def _comment_writer(comment):
    # `created_by` comes from the request body on v1, and others may edit a comment under its author's name
    if comment.external_source == WAIT_SOURCE or comment.updated_by_id not in (None, comment.actor_id):
        return None
    return comment.actor_id


def _note_writer(step):
    """Who wrote the step's note: a step keeps only its last writer, who may have changed something else."""
    rows = (
        IssueActivity.objects.filter(issue_id=step.issue_id, field="step")
        .select_related("squadron_provenance")
        .order_by("-created_at")
    )
    for row in rows.iterator(chunk_size=50):
        old, new = (json.loads(value) if value else None for value in (row.old_value, row.new_value))
        note = written_note(old, new, str(step.pk))
        if not note:
            continue
        provenance = getattr(row, "squadron_provenance", None)
        if note != step.note or (provenance and provenance.client_agent.startswith("wait:")):
            return None
        return row.actor_id
    return None


def find(reader, data, gone=False):
    """The Cause `data` names, among the items the caller reads. `gone` takes a deleted or wordless comment too."""
    if not isinstance(data, dict) or not set(data) <= {"comment", "step", "quote"}:
        raise RevisionError('cause takes "comment" or "step", and "quote"')
    if ("comment" in data) == ("step" in data):
        raise RevisionError("a cause is one comment or one step")
    quote = data.get("quote", "")
    if not isinstance(quote, str):
        raise RevisionError("quote must be text")
    name = "comment" if "comment" in data else "step"
    try:
        pk = uuid.UUID(str(data[name]))
    except ValueError:
        raise RevisionError(f"{data[name]!r} is not a {name} id") from None
    model = IssueComment if name == "comment" else WorkItemStep
    rows = model.all_objects if gone and name == "comment" else model.objects
    row = rows.filter(pk=pk, issue__in=reader.issues()).select_related("issue").first()
    if row is None:
        raise RevisionError(f"no {name} {pk} that you can read")
    cause = Cause(row.issue, quote=quote.strip(), **{name: row})
    if not cause.text.strip() and not (gone and cause.comment):
        raise RevisionError(f"{name} {pk} holds no words")
    return cause


def is_owners_word(cause):
    writer = cause.writer()
    return writer is not None and identities.is_owner(writer)


def posted_by(comment, owners):
    """The owner who posted it, or None. Its description keeps who sent it, as an edit can name another `actor`."""
    sent_by = comment.description.created_by_id if comment.description else None
    return next((pk for pk in (comment.actor_id, sent_by) if str(pk) in owners), None)


def is_owners(cause):
    """Whether an owner wrote it, even if someone edited or deleted it since: theirs to keep, not their word."""
    if cause.comment is None:
        return is_owners_word(cause)
    return posted_by(cause.comment, identities.owners()) is not None
