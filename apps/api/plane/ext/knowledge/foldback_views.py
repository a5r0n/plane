# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The web app's read of an item's foldback list, and the marks that take a row off it."""

import re

from django.db import transaction
from rest_framework import status
from rest_framework.response import Response

from plane.ext.github.match import PR_RE
from plane.ext.knowledge import identities
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.confirm_views import _body, _name
from plane.ext.knowledge.foldback import collect, foldback, shown
from plane.ext.knowledge.models import FoldbackMark, KeptComment
from plane.ext.knowledge.operations import RevisionError
from plane.ext.knowledge.revisions import find_item
from plane.ext.knowledge.scope import address_of_feature
from plane.ext.knowledge.views import KnowledgeBase, _error
from plane.ext.session import Session
from plane.ext.waits.foldback import recheck

URL = re.compile(r"https?://[^\s\x00]+")
KINDS = ("feature", "source", "note", "purged")
WORDS = ("note", "purged")
SHAPE = 'send "item", one of "feature", "source", "note" with "step", or "purged", and maybe "url" and "done"'


class SessionFoldbackEndpoint(Session, KnowledgeBase):
    """GET the web app's twin of `fields=foldback`."""

    def get(self, request, slug, project_id, issue_id):
        reader = Reader(request.user, slug)
        if not reader.issues().filter(pk=issue_id, project_id=project_id, workspace__slug=slug).exists():
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        return Response(foldback(reader, [issue_id])[issue_id])


def _read(data):
    """(the row's key, its url, whether it's done) from a POST body, or None when it isn't one."""
    named = [kind for kind in KINDS if kind in data]
    texts = {name: data[name] for name in (*named, "step", "url") if name in data}
    if len(named) != 1 or ("step" in data) != (named == ["note"]):
        return None
    if set(data) - {"item", "done", *texts} or not isinstance(data.get("done", True), bool):
        return None
    if not all(isinstance(text, str) and "\x00" not in text for text in (data.get("item"), *texts.values())):
        return None
    url = texts.pop("url", "").strip()
    return (named[0], *texts.values()), url, data.get("done", True)


class FoldbackMarkEndpoint(KnowledgeBase):
    """GET ?item=KEY-1: its marks. POST a row's `mark` body with "item": it's dealt with, in "url" or with nothing to
    change; with "done": false, take the mark back."""

    http_method_names = ["get", "post"]

    def row(self, mark):
        return {
            "item": _name(mark.issue),
            "feature": address_of_feature(mark.feature) if mark.feature else None,
            "source": mark.entry.address if mark.entry else None,
            "note": mark.activity_id,
            "step": mark.step,
            "purged": mark.kept.comment if mark.kept else None,
            "url": mark.url,
            "marked_by": mark.marked_by_id,
            "marked_at": mark.created_at,
        }

    def get(self, request, slug):
        reader, text = Reader(request.user, slug), request.query_params.get("item", "")
        if "\x00" in text:
            return _error("item can't hold a null character")
        try:
            item = find_item(reader, text)
        except RevisionError as exc:
            return _error(str(exc))
        marks = FoldbackMark.objects.filter(issue=item).select_related(
            "issue__project", "feature__project", "entry__doc__feature__project", "kept"
        )
        features = [(mark, mark.feature or (mark.entry and mark.entry.doc.feature)) for mark in marks]
        return Response(
            [self.row(mark) for mark, feature in features if not feature or feature.project_id in reader.projects]
        )

    def post(self, request, slug):
        asked = _read(_body(request))
        if asked is None:
            return _error(SHAPE)
        key, url, done = asked
        reader = Reader(request.user, slug, writing=True)
        try:
            item = find_item(reader, request.data["item"])
        except RevisionError as exc:
            return _error(str(exc))
        if url and key[0] in WORDS:
            return _error("the owner's words are recorded by a revision that names them as its cause, not by a url")
        if url and not (PR_RE if key[0] == "feature" else URL).fullmatch(url):
            return _error("url must be a GitHub pull request" if key[0] == "feature" else "url must be a web address")
        if len(url) > FoldbackMark._meta.get_field("url").max_length:
            return _error("url is too long")
        if key[0] in WORDS and not identities.readable():
            return _error("the config doesn't say who the owner is", status.HTTP_503_SERVICE_UNAVAILABLE)
        found = next((row for row in collect([item.pk])[item.pk].rows if row.key == key), None)
        if found is None or not shown(found, reader, ()):
            return _error(f"{_name(item)} has no such {key[0]} to fold back")
        if not done and key[0] == "purged":
            return _error("a purged comment's mark can't be taken back: its words went with it")
        if not done:
            FoldbackMark.objects.filter(issue=item, **found.place).delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        values = {"url": url, "marked_by": request.user}
        with transaction.atomic():
            mark, _ = FoldbackMark.objects.update_or_create(issue=item, **found.place, defaults=values)
            if mark.kept_id:
                KeptComment.objects.filter(pk=mark.kept_id).update(text="")
            recheck(item.workspace_id, request.user.id)
        return Response(self.row(mark))


class SessionFoldbackMarkEndpoint(Session, FoldbackMarkEndpoint):
    pass
