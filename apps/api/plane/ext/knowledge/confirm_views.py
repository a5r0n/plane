# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What cites an entry, Confirm and Unconfirm, and the owner's words marked local to their item."""

from rest_framework import status
from rest_framework.response import Response

from plane.ext.knowledge import causes, confirming, identities
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError
from plane.ext.knowledge.models import Citation, Entry, LocalMark
from plane.ext.knowledge.operations import RevisionError
from plane.ext.knowledge.revisions import find_item
from plane.ext.knowledge.views import KnowledgeBase, _error, entry_data
from plane.ext.session import Session
from plane.ext.waits.foldback import recheck


def _name(issue):
    return f"{issue.project.identifier}-{issue.sequence_id}"


def _body(request):
    return request.data if isinstance(request.data, dict) else {}


class CitedByEndpoint(KnowledgeBase):
    """GET ?address=<entry or doc>: the comments and step notes naming it, or any entry of the doc, newest first."""

    def get(self, request, slug):
        if not request.query_params.get("address"):
            return _error("address is required")
        try:
            address = self.address()
        except AddressError as exc:
            return _error(str(exc))
        reader = Reader(request.user, slug)
        doc = reader.doc_at(address)
        if doc is None or (address.key and reader.entry_at(address) is None):
            return _error("Nothing found at that address", status.HTTP_404_NOT_FOUND)
        found = Citation.objects.filter(
            entry__doc=doc, issue__in=reader.issues().values("pk"), comment__deleted_at__isnull=True
        )
        if address.key:
            found = found.filter(entry__key=address.key)
        return self.paginate(
            request=request,
            queryset=found.select_related("entry", "issue__project").order_by("-created_at", "-id"),
            on_results=lambda rows: [
                {
                    "entry": f"{address.doc}#{row.entry.key}",
                    "item": _name(row.issue),
                    "comment": row.comment_id,
                    "step": row.step_id,
                    "cited_at": row.created_at,
                }
                for row in rows
            ],
            default_per_page=100,
            max_per_page=100,
        )


class ConfirmEndpoint(KnowledgeBase):
    """POST {"address": <entry>}, from an owner account: confirm the entry."""

    http_method_names = ["post"]
    refusal = "only an owner account confirms an entry"

    def allowed(self, user_id):
        return user_id in identities.owners()

    def act(self, entries):
        confirming.confirm(entries)

    def post(self, request, slug):
        try:
            address = self.address(entry=True, text=_body(request).get("address") or "")
        except AddressError as exc:
            return _error(str(exc))
        reader = Reader(request.user, slug)
        entry = reader.entry_at(address)
        if entry is None:
            return _error("Entry not found", status.HTTP_404_NOT_FOUND)
        try:
            if not self.allowed(str(request.user.id)):
                return _error(self.refusal, status.HTTP_403_FORBIDDEN)
        except identities.IdentityError as exc:
            return _error(f"nothing can be confirmed: {exc}", status.HTTP_503_SERVICE_UNAVAILABLE)
        if entry.status != Entry.Status.ACTIVE:
            return _error(f"{entry.address} is {entry.status}: only an active entry is confirmed or not")
        self.act(Entry.objects.filter(pk=entry.pk))
        return Response(entry_data(reader, [reader.entry_at(address)])[0])


class UnconfirmEndpoint(ConfirmEndpoint):
    """POST {"address": <entry>}, from Tower's account: take the confirmation back."""

    refusal = "only Tower's account unconfirms an entry"

    def allowed(self, user_id):
        return user_id == identities.tower()

    def act(self, entries):
        confirming.unconfirm(entries)


class LocalMarkEndpoint(KnowledgeBase):
    """GET ?item=KEY-1: its marks that stand. POST {"comment": <id>} or {"step": <id>}: mark the owner's words
    there as local to the item; with "local": false, take the mark back."""

    http_method_names = ["get", "post"]

    def row(self, mark):
        return {
            "item": _name(mark.issue),
            "comment": mark.comment_id,
            "step": mark.step_id,
            "marked_by": mark.marked_by_id,
            "marked_at": mark.created_at,
        }

    def get(self, request, slug):
        text = request.query_params.get("item", "")
        if "\x00" in text:
            return _error("item can't hold a null character")
        try:
            item = find_item(Reader(request.user, slug), text)
        except RevisionError as exc:
            return _error(str(exc))
        marks = LocalMark.objects.filter(issue=item).select_related("issue__project", "comment", "step")
        return Response([self.row(mark) for mark in marks if mark.stands])

    def post(self, request, slug):
        data = {**_body(request)}
        local = data.pop("local", True)
        if not isinstance(local, bool) or "quote" in data:
            return _error('send "comment" or "step", and maybe "local": true or false')
        try:
            said = causes.find(Reader(request.user, slug, writing=True), data, gone=True)
        except RevisionError as exc:
            return _error(str(exc))
        place = {"comment": said.comment} if said.comment else {"step": said.step}
        if not local:
            LocalMark.objects.filter(**place).delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        if not identities.readable():
            return _error("the config doesn't say who the owner is", status.HTTP_503_SERVICE_UNAVAILABLE)
        if not causes.is_owners(said):
            return _error("only the owner's own words are marked local")
        text = said.comment.comment_html if said.comment else said.step.note
        values = {"issue": said.issue, "text": text, "marked_by": request.user}
        mark, _ = LocalMark.objects.update_or_create(**place, defaults=values)
        recheck(said.issue.workspace_id, request.user.id)
        return Response(self.row(mark))


# the web app's session twins


class SessionCitedByEndpoint(Session, CitedByEndpoint):
    pass


class SessionConfirmEndpoint(Session, ConfirmEndpoint):
    pass


class SessionUnconfirmEndpoint(Session, UnconfirmEndpoint):
    pass


class SessionLocalMarkEndpoint(Session, LocalMarkEndpoint):
    pass
