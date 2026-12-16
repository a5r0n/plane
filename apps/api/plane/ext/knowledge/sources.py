# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The sources in scope: the docs' source entries, and the item's own links, each marked readable or not."""

import re
from urllib.parse import urlsplit

from django.conf import settings

from plane.db.models import IssueLink
from plane.ext.github.match import PR_RE
from plane.ext.knowledge.models import Doc, Entry
from plane.ext.knowledge.scope import name_of

# an item's links that aren't sources: its PRs and its agents' sessions
NOT_SOURCES = re.compile(rf"\s*(?:{PR_RE.pattern}|https://claude\.ai/code/session_)", re.IGNORECASE)


def _split(url):
    """(host, path parts), or (None, []) when it's no web address."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname if parts.scheme in ("http", "https") else None
    except ValueError:
        return None, []
    return host, [part for part in parts.path.split("/") if part] if host else []


class Sources:
    """Reads the sources of many scopes of one reader at once."""

    def __init__(self, reader, scopes):
        self.slug = reader.slug
        self.links = {}
        items = [scope.item.pk for scope in scopes if scope.item is not None]
        for link in IssueLink.objects.filter(issue__in=items).order_by("created_at", "id") if items else ():
            if not NOT_SOURCES.match(link.url):
                self.links.setdefault(link.issue_id, {}).setdefault(link.url.strip(), link)
        self.plane = {_split(url)[0] for url in (settings.WEB_URL, settings.APP_BASE_URL) if url} - {None}
        self.github = set()
        if self.links:
            self.github = {name.lower() for name in reader.repos().values_list("github", flat=True) if name}

    def _opens(self, url, hosts):
        """Whether an agent's tools can open a link: it's in this workspace, in a repo of ours, or on a host
        that the charter has a readable source on."""
        host, path = _split(url)
        if host is None:
            return False
        if host in self.plane and path[:1] == [self.slug]:
            return True
        return host in hosts or (host == "github.com" and "/".join(path[:2]).lower() in self.github)

    def of(self, scope):
        found, hosts = [], set()
        for placed in scope.docs:
            for entry in placed.entries:
                if entry.kind != Entry.Kind.SOURCE:
                    continue
                if placed.doc.kind == Doc.Kind.CHARTER and entry.readable:
                    hosts.add(_split(entry.target)[0])
                found.append(
                    {
                        "address": entry.address,
                        "target": entry.target,
                        "text": entry.body,
                        "readable": entry.readable,
                        "required": entry.required,
                        "why": placed.why,
                    }
                )
        for url, link in self.links.get(scope.item.pk, {}).items() if scope.item is not None else ():
            found.append(
                {
                    "address": None,
                    "target": url,
                    "text": link.title or "",
                    "readable": self._opens(url, hosts),
                    "required": True,
                    "why": f"linked from {name_of(scope.item)}",
                }
            )
        return found
