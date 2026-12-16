# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copying the specs descriptions hold into spec docs."""

import re
from io import StringIO
from unittest import mock

import pytest
from bs4 import BeautifulSoup
from django.core.management import CommandError, call_command
from django.utils import timezone

from plane.db.models import Issue, IssueActivity, State
from plane.ext.knowledge import importing
from plane.ext.knowledge.importing import read
from plane.ext.knowledge.models import Doc, Entry, Revision
from plane.ext.knowledge.operations import RevisionError
from plane.ext.tests.conftest import make_issue

WHOLE = """<p>Some background.</p>
<h2>Goal</h2><p>Reports open <strong>fast</strong>.</p>
<h2>Behaviour</h2>
<ul>
  <li><p>Opens from the list:</p><ul><li><p>on a click</p></li><li><p>with <code>Enter</code></p></li></ul></li>
  <li><p>Shows a <a href="https://example.com/a">spinner</a>.</p></li>
</ul>
<h2>Must hold</h2>
<ul>
  <li>No report is lost, because people file them once.</li>
  <li>Ids are stable, so old links work.</li>
  <li>Exports keep their columns.</li>
</ul>
<h2>Out of scope</h2><ol><li>Printing.</li><li>Sharing.</li></ol>
<h2>Done:</h2><p>It opens in a second.</p><p>Then it's shipped.</p>"""

SAID = [
    ("goal", "Goal", "Reports open fast.", ""),
    ("behaviour", "Behaviour", "Opens from the list:\n- on a click\n- with `Enter`", ""),
    ("behaviour", "Behaviour", "Shows a spinner (https://example.com/a).", ""),
    (
        "must_hold",
        "Must hold",
        "No report is lost, because people file them once.",
        "because people file them once.",
    ),
    ("must_hold", "Must hold", "Ids are stable, so old links work.", "so old links work."),
    ("text", "Must hold", "Exports keep their columns.", ""),
    ("out_of_scope", "Out of scope", "Printing.", ""),
    ("out_of_scope", "Out of scope", "Sharing.", ""),
    ("done", "Done", "It opens in a second.", ""),
    ("done", "Done", "Then it's shipped.", ""),
]


@pytest.fixture
def described(project):
    """An item whose stored description is exactly this, as no save has touched it."""

    def make(markup, name="Reports", **fields):
        item = make_issue(project, name, **fields)
        Issue.objects.filter(pk=item.pk).update(description_html=markup)
        item.refresh_from_db()
        return item

    return make


@pytest.fixture
def run(workspace, create_user):
    def call(*extra, project="EP", email=None):
        out = StringIO()
        call_command(
            "import_specs",
            *("--workspace", workspace.slug, "--project", project, "--as", email or create_user.email, *extra),
            stdout=out,
        )
        return out.getvalue()

    return call


def entries(item):
    rows = Entry.objects.filter(doc__issue=item, doc__kind="spec").order_by("created_at", "id")
    return [(row.kind, row.section, row.body, row.reason) for row in rows]


def letters(text):
    return re.sub(r"\W", "", re.sub(r"\(https://\S+\)", "", text))


# reading a description


@pytest.mark.parametrize(
    "markup, found",
    [
        ("<h3>GOAL</h3><p>A.</p>", [("Goal", "A.")]),
        ("<p><strong>Goal:</strong> A.</p><p>B.</p>", [("Goal", "A."), ("Goal", "B.")]),
        ("<p><strong>Goal</strong>: A.</p>", [("Goal", "A.")]),
        ("<p><b>Must hold</b></p><ul><li>A.</li></ul>", [("Must hold", "A.")]),
        ("<div><h2>Done</h2><div><p>A.</p></div></div>", [("Done", "A.")]),
        ("<h2>Goal</h2><p>A.<br>B.</p>", [("Goal", "A.\nB.")]),
        ("<h2>Goal</h2><p><strong>Bold</strong> start.</p>", [("Goal", "Bold start.")]),
        ("<h2>Goal</h2><p>A.</p><p>Done:</p><p>B.</p>", [("Goal", "A."), ("Done", "B.")]),
        ("<p><em><strong>Done:</strong></em> A.</p>", [("Done", "A.")]),
        ("<h2>Goal</h2><p></p><!-- no --><ul><li></li></ul>", []),
        ("<p>No headings at all.</p>", []),
        ("", []),
        (None, []),
    ],
)
def test_statements_are_found_under_their_heading(markup, found):
    assert read(markup) == (found, [])


@pytest.mark.parametrize("name", ["Done when", "Behaviour (ideas)", "Goals", "Verify after merge"])
def test_a_heading_it_cannot_place_ends_the_section_and_is_named(name):
    markup = f"<h2>Behaviour</h2><p>A.</p><h2>{name}</h2><p>Not this.</p><h2>Goal</h2><p>B.</p>"
    found, notes = read(markup)
    assert found == [("Behaviour", "A."), ("Goal", "B.")]
    assert notes == [f"not copied, not a spec heading: {name!r}"]


@pytest.mark.parametrize(
    "label",
    [
        "<strong>Done</strong> (after deploy):",
        "<strong>Owner steps</strong>, before the live checks:",
        "<b>What we saw</b> (on a phone, twice): it is slow.",
        "<span><strong>Ideas</strong></span>, best first:",
    ],
)
@pytest.mark.parametrize("before", ["", "<h2>Out of scope</h2><ul><li>Printing.</li></ul>"])
def test_a_bold_label_with_more_than_a_name_ends_the_section_and_is_named(label, before):
    found, notes = read(f"{before}<p>{label}</p><ul><li>Not this.</li></ul><h2>Goal</h2><p>B.</p>")
    assert found == ([("Out of scope", "Printing.")] if before else []) + [("Goal", "B.")]
    assert notes == [f"not copied, not a spec heading: {BeautifulSoup(label, 'html.parser').get_text()!r}"]


def test_a_plain_paragraph_that_may_be_a_heading_is_copied_and_named():
    assert read("<h2>Behaviour</h2><p>It shows:</p><ul><li>A.</li></ul>") == (
        [("Behaviour", "It shows:"), ("Behaviour", "A.")],
        ["copied, but may be a heading: Behaviour: 'It shows:'"],
    )


@pytest.mark.parametrize(
    "label",
    [
        "Behaviour: the card shows text.",
        "<strong>Out of scope</strong> for now: printing.",
        "<strong>Done</strong> (after deploy)",
        "must hold, always",
    ],
)
def test_what_opens_with_a_section_name_is_copied_and_named(label):
    text = BeautifulSoup(label, "html.parser").get_text()
    assert read(f"<h2>Goal</h2><p>A.</p><p>{label}</p><ul><li>Done later.</li></ul>") == (
        [("Goal", "A."), ("Goal", text), ("Goal", "Done later.")],
        [f"copied, but may be a heading: Goal: {text!r}"],
    )


def test_what_has_no_words_is_named():
    assert read('<h2>Goal</h2><p>A.</p><p><img src="x"></p><p>Then.</p>') == (
        [("Goal", "A."), ("Goal", "Then.")],
        ["not copied, in Goal: img"],
    )


# importing


@pytest.mark.django_db
def test_every_heading_lands_in_its_section(described, run, create_user):
    item = described(WHOLE)
    output = run()
    assert entries(item) == SAID
    doc, revision = Doc.objects.get(issue=item), Revision.objects.get()
    assert doc.status == "draft" and doc.baseline is None
    assert (revision.status, revision.doc, revision.level) == ("applied", doc, None)
    assert revision.decided_by == create_user and len(revision.operations) == len(SAID)
    assert set(Entry.objects.values_list("from_issue", "created_by", "confirmed")) == {(item.pk, create_user.pk, False)}
    assert "Goal 1, Behaviour 2, Must hold 3, Out of scope 2, Done 2" in output
    assert "copied as text, gives no reason: Must hold: 'Exports keep their columns.'" in output


@pytest.mark.django_db
def test_the_description_keeps_all_its_text(described, run):
    item = described(WHOLE)
    run()
    item.refresh_from_db()
    pointer = item.description_html.removesuffix(WHOLE)
    assert pointer != item.description_html and f"EP-{item.sequence_id}/spec" in pointer
    assert pointer.count("<p>") == 1 and "Some background." in item.description_stripped


@pytest.mark.django_db
def test_nothing_is_made_up(described, run):
    markup = "<h2>Must hold</h2><p>A, because B.</p><h2>Must keep</h2><p>Secret.</p>" + WHOLE
    item = described(markup)
    output = run()
    held = letters(BeautifulSoup(markup, "html.parser").get_text())
    assert len(entries(item)) == len(SAID) + 1
    for _, _, body, reason in entries(item):
        assert reason in body and letters(body) in held and "Secret" not in body
    assert "not copied, not a spec heading: 'Must keep'" in output


@pytest.mark.django_db
def test_a_long_must_hold_keeps_the_reason_it_gives(described, run):
    why, long = "because " + "it matters " * 10, "word " * 90
    item = described(f"<h2>Must hold</h2><ul><li>{long}, {why}</li><li>{long}</li></ul>")
    output = run()
    (first, second) = entries(item)
    assert (first[0], first[3]) == ("text", why.strip()) and first[2].endswith(why.strip())
    assert (second[0], second[3]) == ("text", "")
    assert "copied as text, over 400 characters: Must hold" in output
    assert "copied as text, over 400 characters, gives no reason: Must hold" in output


@pytest.mark.django_db
def test_every_open_item_is_listed_and_no_other(described, run, done_state, project):
    cancelled = State.objects.create(name="Gone", project=project, workspace=project.workspace, group="cancelled")
    described(WHOLE, "Plain")
    described(WHOLE, "Big", epic=True)
    described("<p>Only notes.</p>", "Bare")
    described(WHOLE, "Over", state=done_state)
    described(WHOLE, "Dropped", state=cancelled)
    described(WHOLE, "Filed away", archived_at=timezone.now().date())
    output = run()
    listed = [line.split(" ", 1)[1] for line in output.splitlines() if line.startswith("EP-")]
    assert listed == ["Plain", "Big", "Bare"]
    assert "skipped: nothing under a spec heading" in output
    assert "EP: 3 open items: 2 copied, 1 skipped, 0 failed" in output


@pytest.mark.django_db
def test_a_second_run_changes_nothing(described, run):
    item = described(WHOLE)
    run()
    item.refresh_from_db()
    html = item.description_html
    assert "skipped: its spec already has entries" in run()
    item.refresh_from_db()
    assert item.description_html == html and len(entries(item)) == len(SAID) and Revision.objects.count() == 1


@pytest.mark.django_db
def test_a_dry_run_says_the_same_and_keeps_nothing(described, run, project):
    started = State.objects.create(name="Doing", project=project, workspace=project.workspace, group="started")
    items = [described(WHOLE), described(WHOLE, "Two", state=started), described("<p>x</p>", "Three")]
    dry = run("--dry-run")
    assert not (Doc.objects.exists() or Entry.objects.exists() or Revision.objects.exists())
    for item, html in zip(items, (WHOLE, WHOLE, "<p>x</p>"), strict=True):
        updated_at = item.updated_at
        item.refresh_from_db()
        assert (item.description_html, item.updated_at) == (html, updated_at)
    first, rest = dry.split("\n", 1)
    assert first == "Dry run: nothing is kept." and rest == run()


@pytest.mark.django_db
def test_a_started_item_gets_the_import_as_its_baseline(described, run, project):
    started = State.objects.create(name="Doing", project=project, workspace=project.workspace, group="started")
    item = described(WHOLE, state=started)
    assert "already started" in run()
    doc, revision = Doc.objects.get(issue=item), Revision.objects.get()
    assert (doc.baseline, doc.baselined_at) == (revision, revision.decided_at)


@pytest.mark.django_db
@pytest.mark.parametrize("error", [RevisionError, ValueError])
def test_an_item_that_fails_is_left_whole_and_the_rest_go_on(described, run, error):
    bad, good = described(WHOLE, "Bad"), described(WHOLE, "Good")
    real = importing.Edit

    class Failing(real):
        def run(self, operations):
            done = super().run(operations)
            if f"EP-{bad.sequence_id}/" in str(self.address):
                raise error("no")
            return done

    with mock.patch.object(importing, "Edit", Failing), pytest.raises(CommandError, match="1 items failed"):
        run()
    bad.refresh_from_db()
    assert bad.description_html == WHOLE and not entries(bad) and len(entries(good)) == len(SAID)


@pytest.mark.django_db
@pytest.mark.parametrize("extra", [(), ("--dry-run",)])
def test_it_writes_no_activity_and_queues_nothing(described, run, extra, django_capture_on_commit_callbacks):
    described(WHOLE)
    with mock.patch("celery.app.task.Task.apply_async") as queued, django_capture_on_commit_callbacks(execute=True):
        run(*extra)
    assert not queued.called and not IssueActivity.objects.exists()


@pytest.mark.django_db
def test_it_says_who_or_what_is_missing(run):
    with pytest.raises(CommandError, match="no active user"):
        run(email="nobody@plane.so")
    with pytest.raises(CommandError, match="no project NO"):
        run(project="NO")
