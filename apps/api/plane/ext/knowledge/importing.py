# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copy the spec an item's description holds into its spec doc. The description stays whole, as notes.

Only words the description has are copied. What can't be placed is reported, never guessed."""

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from django.db import transaction
from django.utils import timezone

from plane.db.models import Issue
from plane.ext.effects.core import CLOSED_GROUPS
from plane.ext.knowledge import specs
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.causes import Cause
from plane.ext.knowledge.baselines import missed
from plane.ext.knowledge.models import MAX_STATEMENT, Doc, Entry, Revision
from plane.ext.knowledge.operations import Edit, lock

KINDS = {
    "Goal": "goal",
    "Behaviour": "behaviour",
    "Must hold": "must_hold",
    "Out of scope": "out_of_scope",
    "Done": "done",
}
SECTIONS = {name.lower(): name for name in KINDS}
OPENS_WITH_NAME = re.compile(rf"({'|'.join(KINDS)})\b", re.IGNORECASE)
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
LISTS = ("ul", "ol")
WRAPPERS = {"div", "section", "article"}
MEDIA = ("img", "image-component", "mention-component", "video", "iframe")  # they hold no words of their own
REASON = re.compile(r"\bbecause\b.*|(?<=,)\s+so\b(?!\s+far\b).*", re.DOTALL | re.IGNORECASE)
POINTER = "<p><em>The spec is now {address}. The text below is notes, kept as it was.</em></p>"


@dataclass
class Report:
    issue: Issue
    copied: dict = field(default_factory=dict)  # section -> how many statements
    notes: list = field(default_factory=list)  # what a person should look at
    skipped: str = ""  # why nothing was copied
    failed: str = ""
    baselined: bool = False


def open_items(workspace, project):
    """Every open item of a project, epics included."""
    items = Issue.objects.filter(project=project, workspace=workspace, archived_at__isnull=True, is_draft=False)
    return items.exclude(state__group__in=CLOSED_GROUPS).order_by("sequence_id")


# reading a description


def _words(node, depth=0):
    """A node as plain text: nested bullets indented, code and link targets kept."""
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return re.sub(r"\s+", " ", node)
    if node.name in LISTS:
        bullets = (_words(li, depth + 1).strip() for li in node.find_all("li", recursive=False))
        return "".join(f"\n{'  ' * depth}- {text}" for text in bullets) + "\n"
    if node.name == "br":
        return "\n"
    if node.name == "tr":
        return "\n" + " | ".join(_words(cell).strip() for cell in node.find_all(["td", "th"], recursive=False))
    if node.name == "pre":
        return node.get_text() + "\n"
    text = "".join(_words(child, depth) for child in node.children)
    if node.name == "code" and text.strip():
        return f"`{text.strip()}`"
    if node.name == "a" and node.get("href") and node["href"] != text.strip():
        return f"{text} ({node['href']})"
    return f"{text.strip()}\n" if node.name in ("p", "div", "blockquote") else text


def _clean(text):
    return re.sub(r"[ \t]*\n\s*\n", "\n", text).strip()


def _blocks(node):
    for child in node.children:
        if isinstance(child, Comment) or (isinstance(child, NavigableString) and not child.strip()):
            continue
        if isinstance(child, Tag) and child.name in WRAPPERS:
            yield from _blocks(child)
        else:
            yield child


def _name(text):
    """The section a heading names, or None."""
    return SECTIONS.get(re.sub(r"\s+", " ", text.rstrip(": ")).lower())


def _heading(block):
    """(its text, what follows it in the same paragraph), or None when the block isn't a heading."""
    if not isinstance(block, Tag) or block.name not in {*HEADINGS, "p"}:
        return None
    text = block.get_text().strip()
    if block.name in HEADINGS or _name(text):
        return text, None
    first = block.find(string=lambda string: string.strip() and not isinstance(string, Comment))
    bold = first and first.find_parent(["strong", "b"])
    if not bold:
        return None
    label = bold.get_text().strip()
    after = text[len(label) :].lstrip()
    if label.endswith(":") or after.startswith(":") or not after:
        bold.extract()
        if after.startswith(":"):
            colon = block.find(string=lambda string: string.strip())
            colon.replace_with(colon.lstrip()[1:])
        return label, block
    if after.endswith(":") or re.match(r"\([^)]*\)\s*:", after):
        return text, None  # it labels what follows, but with more than a name
    return None  # a paragraph that only starts bold


def read(markup):
    """([(section, statement)], [what it couldn't place]) of a description."""
    found, notes, section = [], [], None
    for block in list(_blocks(BeautifulSoup(markup or "", "html.parser"))):
        heading = _heading(block)
        if heading:
            name, block = heading
            section = _name(name)
            if section is None and name:
                notes.append(f"not copied, not a spec heading: {name[:80]!r}")
            if block is None:
                continue
        if section is None:
            continue
        if isinstance(block, Tag):
            media = [tag for tag in [block, *block.find_all(MEDIA)] if tag.name in MEDIA]
            notes += [f"not copied, in {section}: {tag.name}" for tag in media]
        is_list = isinstance(block, Tag) and block.name in LISTS
        for unit in block.find_all("li", recursive=False) if is_list else [block]:
            text = _clean(_words(unit))
            if text:
                found.append((section, text))
            if not is_list and (text.endswith(":") or OPENS_WITH_NAME.match(text)):
                notes.append(f"copied, but may be a heading: {section}: {text[:80]!r}")
    return found, notes


def reason_in(text):
    """The words that give the statement's reason, or "" when it gives none."""
    found = REASON.search(text)
    return found[0].strip() if found else ""


def operation(section, text):
    """(the `add` operation for a statement, why it is only text or None)"""
    op = {"op": "add", "kind": KINDS[section], "section": section, "body": text}
    why = None
    if section == "Must hold":
        op["reason"] = reason_in(text)
        if not op["reason"]:
            why = "gives no reason"
    if len(text) > MAX_STATEMENT:
        why = f"over {MAX_STATEMENT} characters" + (f", {why}" if why else "")
    if why:
        op["kind"] = Entry.Kind.TEXT.value
    return op, why


# writing a spec


def import_spec(issue, user, dry_run=False):
    """Import one item, all of it or nothing. A dry run does the same and undoes it."""
    report = Report(issue)
    try:
        with transaction.atomic():
            _import(report, user)
            if dry_run:
                transaction.set_rollback(True)
    except Exception as exc:  # one bad item doesn't stop the rest
        report.copied, report.baselined, report.failed = {}, False, f"{type(exc).__name__}: {exc}"
    return report


def _import(report, user):
    address = specs.address_of(report.issue)
    lock(report.issue.workspace_id, address)
    issue = Issue.objects.select_related("project", "state", "workspace").select_for_update(of=("self",))
    issue = report.issue = issue.get(pk=report.issue.pk)
    if Entry.objects.filter(doc__kind=Doc.Kind.SPEC, doc__issue=issue).exists():
        report.skipped = "its spec already has entries"
        return
    statements, report.notes = read(issue.description_html)
    if not statements:
        report.skipped = "nothing under a spec heading"
        return
    operations = []
    for section, text in statements:
        op, why = operation(section, text)
        operations.append(op)
        report.copied[section] = report.copied.get(section, 0) + 1
        if why:
            report.notes.append(f"copied as text, {why}: {section}: {text[:80]!r}")

    reader = Reader(user, issue.workspace.slug, writing=True)
    edit = Edit(issue.workspace_id, address, reader, user.pk, Cause(issue))
    done, now = edit.run(operations), timezone.now()
    revision = Revision(
        workspace_id=issue.workspace_id,
        doc=edit.doc,
        issue=issue,
        address=address.doc,
        status=Revision.Status.APPLIED,
        reason="Copied from the item's description.",
        operations=done,
        decided_by=user,
        decided_at=now,
        item=issue,
    )
    revision.save(created_by_id=user.pk)
    revision.projects.set([issue.project_id])
    if issue.state and issue.state.group == specs.STARTED:  # it made its first move with an empty spec, or none
        approval_missed = Doc.Kind.SPEC in missed([issue.pk]).get(issue.pk, {})
        # an approval that recorded nothing must keep showing as missing
        specs.record(edit.doc, revision, edit.doc.baselined_at if approval_missed else now, Doc.Via.IMPORT)
        report.baselined = True

    issue.description_html = POINTER.format(address=address.doc) + issue.description_html
    issue.updated_by = user
    issue.save(
        update_fields=["description_html", "description_stripped", "updated_at", "updated_by"],
        disable_auto_set_user=True,  # a command has no request user
    )
