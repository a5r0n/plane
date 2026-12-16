# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Every knowledge address: parsed in one place, written in one place. Pure text; nothing here reads the database."""

import posixpath
import re
from dataclasses import dataclass

NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"  # a repo or group
SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"  # a feature or reference
PROJECT = r"[^\s\x00/#:]+"
KEY = r"[A-Z]+[1-9][0-9]*"

# form -> its doc address; the named groups are the Address fields it fills
DOC_FORMS = {
    "charter": r"charter",
    "spec": rf"(?P<project>{PROJECT})-(?P<number>[1-9][0-9]*)/spec",
    "design": rf"(?P<project>{PROJECT})-(?P<number>[1-9][0-9]*)/design",
    "feature": rf"feature:(?P<project>{PROJECT})/(?P<name>{SLUG})",
    "repo": rf"repo:(?P<name>{NAME})/profile",
    "group": rf"group:(?P<name>{NAME})/profile",
    "profile": rf"project:(?P<project>{PROJECT})/profile",
    "product": rf"project:(?P<project>{PROJECT})/product",
    "reference": rf"ref:(?P<name>{SLUG})",
    "levels": r"levels",
}
_DOCS = {form: re.compile(pattern) for form, pattern in DOC_FORMS.items()}
_FILE = re.compile(rf"repo:(?P<name>{NAME}):(?P<path>[^#\x00]+)(?:#(?P<heading>[^\x00]+))?", re.DOTALL)
_KEY = re.compile(KEY)
_FORMS = "|".join(re.sub(r"\?P<\w+>", "?:", form.replace(PROJECT, r"\w+")) for form in DOC_FORMS.values())
_ENTRY = re.compile(rf"(?<![\w/:#.-])(?:{_FORMS})#{KEY}(?!\w)")  # in running text, and not inside a URL or a path
_BULLET = re.compile(r"\s*(?:(?:[-*+•]|\d+[.)])\s+)?(?:\[[ xX]\]\s+)?[`*_\[(]*")
_CLOSE = r"[`*_\])]*(?:\([^()\s]*\)[`*_]*)?"  # the markup after an address, a link's target included
_NEXT = re.compile(rf"{_CLOSE}\s*,\s*[`*_\[(]*")
_LAST = re.compile(rf"{_CLOSE}(?:\s*(?:[.,;]\s*)?$|\s*:(?!\S)|\s+[-–—]+\s)")  # the line ends, or a description follows


class AddressError(ValueError):
    pass


@dataclass(frozen=True)
class Address:
    form: str  # a DOC_FORMS key, or "file"
    project: str | None = None  # project identifier
    number: int | None = None  # work item number
    name: str | None = None  # repo, group, feature or reference
    key: str | None = None  # the entry, None for the whole doc
    path: str | None = None  # form "file" only
    heading: str | None = None

    @property
    def doc(self):
        """The doc's address, without the entry."""
        return {
            "charter": "charter",
            "spec": f"{self.project}-{self.number}/spec",
            "design": f"{self.project}-{self.number}/design",
            "feature": f"feature:{self.project}/{self.name}",
            "repo": f"repo:{self.name}/profile",
            "group": f"group:{self.name}/profile",
            "profile": f"project:{self.project}/profile",
            "product": f"project:{self.project}/product",
            "reference": f"ref:{self.name}",
            "levels": "levels",
            "file": f"repo:{self.name}:{self.path}",
        }[self.form]

    def __str__(self):
        tail = self.heading if self.form == "file" else self.key
        return f"{self.doc}#{tail}" if tail else self.doc


def clean_path(path):
    """A path inside a repo, with a folder's trailing slash kept; AddressError when it leaves the repo."""
    clean = posixpath.normpath(path)
    if path.startswith("/") or clean == "." or clean.split("/")[0] == "..":
        raise AddressError(f"{path!r} is not a path inside the repo")
    return clean + "/" if path.endswith("/") else clean


def parse(text):
    """The Address `text` names; AddressError when it has no known form."""
    text = text.strip() if isinstance(text, str) else ""
    found = _FILE.fullmatch(text)
    if found:
        return Address("file", name=found["name"], path=clean_path(found["path"]), heading=found["heading"])
    doc, mark, key = text.partition("#")
    if mark and not _KEY.fullmatch(key):
        raise AddressError(f"{text!r} is not a knowledge address: {key!r} is not an entry key")
    for form, pattern in _DOCS.items():
        found = pattern.fullmatch(doc)
        if found:
            parts = found.groupdict()
            if "number" in parts:
                parts["number"] = int(parts["number"])
            return Address(form, key=key or None, **parts)
    raise AddressError(f"{text!r} is not a knowledge address")


def find(text):
    """The entry addresses a text names, each once, in order."""
    return [parse(found) for found in dict.fromkeys(_ENTRY.findall(text))]


def listed(text):
    """The entry addresses a text lists: lines of one or more, after a bullet and before a description.
    A sentence lists none, also one that starts with an address."""
    out = []
    for line in text.splitlines():
        here, found = [], _ENTRY.match(line, _BULLET.match(line).end())
        while found:
            here.append(found[0])
            end = found.end()
            more = _NEXT.match(line, end)
            found = more and _ENTRY.match(line, more.end())
        if here and _LAST.match(line, end):
            out += here
    return [parse(address) for address in dict.fromkeys(out)]


def covering(path):
    """Every watch that covers `path`: the path itself, and each folder above it."""
    parts = path.rstrip("/").split("/")
    return ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]
