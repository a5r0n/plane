# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""`fields=foldback`: what each part lists, and the only ways a row leaves it."""

from datetime import timedelta
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.db.models import F
from django.db.models.functions import Coalesce
from django.utils import timezone

from plane.bgtasks.deletion_task import hard_delete
from plane.bgtasks.issue_activities_task import issue_activity
from plane.db.models import DeployBoard, Issue, IssueActivity, IssueComment, IssueRelation, ProjectMember, State
from plane.ext.knowledge import foldback, specs
from plane.ext.knowledge.models import (
    Doc,
    Feature,
    FeatureChange,
    FoldbackMark,
    KeptComment,
    LocalMark,
    Repo,
    Revision,
)
from plane.ext.models import WorkItemStep
from plane.ext.steps import write_step
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import results
from plane.ext.tests.test_knowledge_confirm import FACT, call, edit
from plane.ext.tests.test_knowledge_context import key, put_label, relate, write
from plane.ext.tests.test_knowledge_context import say as put
from plane.ext.tests.test_knowledge_revisions import (
    Caller,
    caused,
    comment_url,
    member,
    no_tasks,
    ok,
    path,
    refused,
    say,
    team,
)
from plane.ext.tests.test_knowledge_specs import move, tell

pytestmark = pytest.mark.django_db

__all__ = ["no_tasks", "path", "say", "team"]  # fixtures

WORDS = "You must always say why."


@pytest.fixture
def states(project):
    groups = {"todo": "unstarted", "doing": "started", "done": "completed"}
    return {
        name: State.objects.create(name=f"S {name}", project=project, workspace=project.workspace, group=group)
        for name, group in groups.items()
    }


@pytest.fixture
def item(normal, states):
    """An item dispatched an hour ago."""
    Issue.objects.filter(pk=normal.pk).update(state=states["todo"])
    normal.refresh_from_db()
    specs.ensure([normal])
    move(normal, states["doing"], timezone.now() - timedelta(hours=1))
    return normal


def read(caller, issue):
    kind = "work-items" if "/v1/" in caller.root else "issues"
    url = f"{caller.root}workspaces/{caller.slug}/projects/{issue.project_id}/{kind}/{issue.pk}/"
    response = caller.client.get(url, {"fields": "foldback"}) if kind == "work-items" else None
    response = response or caller.client.get(f"{url}foldback/")
    assert response.status_code == 200, response.content
    data = response.json()
    data = data.get("foldback", data)
    assert set(data) == {"since", "empty", "problem", "answers", "sources", "docs", "designs"}
    assert data["empty"] is foldback.is_empty(issue.pk)
    return data


def texts(caller, issue):
    return [row["text"] for row in read(caller, issue)["answers"]]


def mark(caller, issue, row, **more):
    """Deal with a row as it says to."""
    body = {**row["mark"]["body"], **more}
    if row["mark"]["route"] == "foldback-marks":
        body["item"] = key(issue)
    return call(caller, "post", row["mark"]["route"], body)


def backdate(comment, at):
    IssueComment.all_objects.filter(pk=comment.pk).update(created_at=at, updated_at=at)
    type(comment.description).objects.filter(pk=comment.description_id).update(updated_at=at)


# the owner's words: since when


def test_an_owners_comment_after_dispatch_is_listed(team, item, say):
    before = say(team.owner, item, "Said before.")
    backdate(before, timezone.now() - timedelta(hours=2))
    said = say(team.owner, item, WORDS)
    say(team.agent, item, "I heard.")
    found = read(team.agent, item)
    (row,) = found["answers"]
    assert (row["comment"], row["text"], row["by"], row["changed"]) == (
        str(said.pk),
        WORDS,
        str(team.owner.user.id),
        None,
    )
    assert found["empty"] is False and found["problem"] is None and found["since"]


def test_a_later_baseline_keeps_it_listed(team, item, say):
    say(team.owner, item, WORDS)
    doc = Doc.objects.get(kind="spec", issue=item)
    first = doc.baselined_at
    specs.baseline(doc, timezone.now() + timedelta(seconds=5), Doc.Via.START)
    doc.refresh_from_db()
    assert doc.baselined_at > first
    assert texts(team.agent, item) == [WORDS]


def test_moving_out_and_back_keeps_it_listed(team, item, states, say):
    say(team.owner, item, WORDS)
    move(item, states["todo"], timezone.now() + timedelta(minutes=1))
    assert texts(team.agent, item) == [WORDS]
    move(item, states["doing"], timezone.now() + timedelta(minutes=2))
    assert texts(team.agent, item) == [WORDS]


def test_an_item_created_started_counts_from_its_creation(team, project, states, say):
    """Its first move into a started state comes after it had started, and after the comment."""
    made = make_issue(project, "Started", state=states["doing"])
    say(team.owner, made, WORDS)
    assert texts(team.agent, made) == [WORDS]
    move(made, states["todo"], timezone.now() + timedelta(minutes=1))
    move(made, states["doing"], timezone.now() + timedelta(minutes=2))
    assert texts(team.agent, made) == [WORDS]


def test_a_purged_state_counts_as_started(team, item, states, say):
    say(team.owner, item, WORDS)
    move(item, states["todo"], timezone.now() + timedelta(minutes=1))
    move(item, states["done"], timezone.now() + timedelta(minutes=2))
    State.all_state_objects.filter(pk=states["doing"].pk).delete()
    assert texts(team.agent, item) == [WORDS]


def test_an_item_never_started_lists_no_words(team, normal, say):
    say(team.owner, normal, WORDS)
    assert read(team.agent, normal) == {
        "since": None,
        "empty": True,
        "problem": None,
        **{name: [] for name in ("answers", "sources", "docs", "designs")},
    }


def test_a_forged_date_does_not_hide_it(team, item, say):
    if team.route != "v1":
        pytest.skip("only v1 takes created_at")
    say(team.owner, item, WORDS, created_at="2020-01-01T00:00:00Z")
    assert texts(team.agent, item) == [WORDS]


# the owner's words: what takes them off


def test_a_citing_revision_takes_it_off(team, item, say):
    said, other = say(team.owner, item, WORDS), say(team.owner, item, "Another thing entirely.")
    assert texts(team.agent, item) == [WORDS, "Another thing entirely."]
    ok(team.agent.propose("charter", FACT, cause=caused(said)), "applied")
    assert texts(team.agent, item) == ["Another thing entirely."]
    assert mark(team.agent, item, read(team.agent, item)["answers"][0]).status_code == 200
    assert read(team.agent, item)["empty"] is True and LocalMark.objects.get().comment == other


def test_a_waiting_revision_takes_it_off_until_it_is_rejected(team, item, say):
    said = say(team.owner, item, WORDS)
    team.path.unlink()  # so it waits, though it quotes the owner
    pk = ok(team.agent.propose("charter", FACT, cause=caused(said)))["id"]
    team.configure()
    assert texts(team.agent, item) == []
    assert team.owner.decide(pk, "reject", note="Not so.").status_code == 200
    assert texts(team.agent, item) == [WORDS]


def test_new_words_put_it_back(team, item, say):
    cited, local = say(team.owner, item, WORDS), say(team.owner, item, "Blue, for this one.")
    ok(team.agent.propose("charter", FACT, cause=caused(cited)), "applied")
    for row in read(team.agent, item)["answers"]:
        mark(team.agent, item, row)
    assert texts(team.agent, item) == []
    edit(team.owner, cited, "<p>You must never say why.</p>")
    edit(team.owner, local, "<p>Blue, everywhere.</p>")
    assert texts(team.agent, item) == ["You must never say why.", "Blue, everywhere."]


def test_taking_a_local_mark_back_lists_it_again(team, item, say):
    say(team.owner, item, WORDS)
    (row,) = read(team.agent, item)["answers"]
    mark(team.agent, item, row)
    assert mark(team.agent, item, row, local=False).status_code == 204
    assert texts(team.agent, item) == [WORDS]


def test_naming_an_address_does_not_take_it_off(team, item, say):
    write(item.workspace, "charter")
    say(team.owner, item, "charter#R1 is wrong.")
    assert texts(team.agent, item) == ["charter#R1 is wrong."]


def test_what_others_do_to_it_does_not_take_it_off(team, item, say):
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    edited, deleted = say(team.owner, item, WORDS), say(team.owner, item, "Keep this.")
    edit(team.agent, edited, "<p>Never mind.</p>")
    assert team.agent.client.delete(comment_url(team.agent, deleted)).status_code == 204
    rows = read(team.agent, item)["answers"]
    assert {(row["comment"], row["changed"]) for row in rows} == {
        (str(edited.pk), "edited"),
        (str(deleted.pk), "deleted"),
    }
    assert "Keep this." in [row["text"] for row in rows]
    for row in rows:
        response = mark(team.agent, item, row)
        assert response.status_code == 200, response.content
    assert read(team.agent, item)["empty"] is True


def test_a_deleted_comment_stays_recorded(team, item, say):
    said = say(team.owner, item, WORDS)
    ok(team.agent.propose("charter", FACT, cause=caused(said)), "applied")
    said.refresh_from_db()
    said.delete()
    assert read(team.agent, item)["empty"] is True


def test_a_comment_with_no_words_is_listed_and_can_be_marked(team, item, say):
    say(team.owner, item, "", html='<image-component src="shot"></image-component>')
    (row,) = read(team.agent, item)["answers"]
    assert row["text"] == "" and mark(team.agent, item, row).status_code == 200
    assert read(team.agent, item)["empty"] is True


def test_a_wait_is_not_the_owner_speaking(team, item, path):
    """Its note, and the comment that posts it, are under the account whose change ended the wait."""
    step = path.step(team.owner, detail="on done: comment")
    write_step(item, step, {"status": "done", "note": "CI passed."}, team.owner.user.id, "wait:ci")
    posted = IssueComment.objects.get(issue=item)
    assert (posted.actor, posted.external_source) == (team.owner.user, "squadron:wait")
    assert read(team.agent, item)["empty"] is True
    purge(posted)
    assert read(team.agent, item)["empty"] is True


def test_no_edit_passes_it_off_as_anothers(team, item, say):
    """v1 lets any member set a comment's source, and the web app lets an admin set its actor too."""
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    said = say(team.owner, item, WORDS)
    forged = {"external_source": "squadron:wait", "actor": str(team.agent.user.id)}
    response = team.agent.client.patch(comment_url(team.agent, said), forged, format="json")
    assert response.status_code == 200, response.content
    said.refresh_from_db()
    assert said.external_source == "squadron:wait"
    assert (said.actor == team.agent.user) is (team.route == "session")
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["by"], row["changed"]) == (WORDS, str(team.owner.user.id), "edited")
    purge(said)
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["by"], row["changed"]) == (WORDS, str(team.owner.user.id), "purged")


def test_no_edit_changes_who_sent_it(team, item, say):
    """Both of the web app's routes to a comment, the second once it passes for the admin's own."""
    if team.route != "session":
        pytest.skip("v1 takes neither field")
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    said = say(team.owner, item, WORDS, access="EXTERNAL")
    sent = said.description_id
    forged = {"description": None, "actor": str(team.agent.user.id)}
    assert team.agent.client.patch(comment_url(team.agent, said), forged, format="json").status_code == 200
    board = DeployBoard.objects.create(
        project=item.project,
        workspace=item.workspace,
        entity_name="project",
        entity_identifier=item.project_id,
        is_comments_enabled=True,
    )
    url = f"/api/public/anchor/{board.anchor}/issues/{item.pk}/comments/{said.pk}/"
    response = team.agent.client.patch(url, forged, format="json")
    assert response.status_code == 200, response.content
    said.refresh_from_db()
    assert (said.actor, said.description_id) == (team.agent.user, sent)
    for changed in ("edited", "purged"):
        (row,) = read(team.agent, item)["answers"]
        assert (row["text"], row["by"], row["changed"]) == (WORDS, str(team.owner.user.id), changed)
        if changed == "edited":
            purge(said)


@pytest.fixture
def history(monkeypatch):
    """Write each comment's history at once, as the worker would."""
    monkeypatch.setattr(issue_activity, "delay", issue_activity.run)


def test_it_shows_what_the_owner_said_before_others_edited_it(team, item, say, history):
    said = say(team.owner, item, "Draft.")
    edit(team.owner, said, f"<p>{WORDS}</p>")
    url = comment_url(team.agent, said)
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    edit(team.agent, said, "<p>Never mind.</p>")
    edit(team.agent, said, "<p>Really.</p>")
    opened = team.owner.client.patch(comment_url(team.owner, said), {"access": "EXTERNAL"}, format="json")
    assert opened.status_code == 200
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["changed"]) == (WORDS, "edited")
    assert team.agent.client.patch(url, {"external_id": "1"}, format="json").status_code == 200
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["changed"]) == (WORDS, "edited")
    assert team.agent.client.delete(url).status_code == 204
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["changed"]) == (WORDS, "deleted")
    IssueActivity.objects.filter(issue_comment=said).update(issue_comment=None)  # or the purge can't erase it
    purge(said)
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["changed"]) == (WORDS, "purged")


def test_the_owners_next_edit_is_what_they_say(team, item, say, history):
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    said = say(team.owner, item, WORDS)
    edit(team.agent, said, "<p>Never mind.</p>")
    edit(team.owner, said, "<p>Say it briefly.</p>")
    assert texts(team.agent, item) == ["Say it briefly."]
    edit(team.agent, said, "<p>Never mind.</p>")
    assert texts(team.agent, item) == ["Say it briefly."]


def test_a_comment_forged_in_the_owners_name_is_not_listed(team, item, say):
    if team.route != "v1":
        pytest.skip("only v1 takes created_by")
    say(team.agent, item, WORDS, created_by=str(team.owner.user.id))
    assert read(team.agent, item)["empty"] is True


def test_an_unreadable_config_is_never_empty(team, item, say):
    say(team.owner, item, WORDS)
    team.path.unlink()
    found = read(team.agent, item)
    assert found["empty"] is False and "who the owner is" in found["problem"] and found["answers"] == []


# the purge


def purge(comment):
    """The nightly task, long after the delete."""
    long = timedelta(days=90)
    deleted = Coalesce("deleted_at", timezone.now()) - long
    IssueComment.all_objects.filter(pk=comment.pk).update(deleted_at=deleted, updated_at=F("updated_at") - long)
    hard_delete()
    assert not IssueComment.all_objects.filter(pk=comment.pk).exists()


def test_a_purged_comment_is_still_listed(team, item, say):
    said, agents = say(team.owner, item, WORDS), say(team.agent, item, "Mine.")
    assert team.agent.client.delete(comment_url(team.agent, agents)).status_code == 204
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    assert team.agent.client.delete(comment_url(team.agent, said)).status_code == 204
    IssueComment.all_objects.filter(pk=agents.pk).update(deleted_at=timezone.now() - timedelta(days=90))
    purge(said)
    found = read(team.agent, item)
    (row,) = found["answers"]
    assert (row["text"], row["changed"], row["comment"]) == (WORDS, "purged", str(said.pk))
    assert found["empty"] is False and KeptComment.objects.count() == 1
    refused(mark(team.agent, item, row, url="https://docs.test/"), "recorded by a revision")
    assert mark(team.agent, item, row).status_code == 200
    assert read(team.agent, item)["empty"] is True


@pytest.mark.parametrize("how, listed", [("applied", False), ("local", False), ("proposed", True), ("rejected", True)])
def test_the_purge_remembers_what_was_dealt_with(team, item, say, how, listed):
    said = say(team.owner, item, WORDS)
    if how == "local":
        mark(team.agent, item, read(team.agent, item)["answers"][0])
    else:
        Revision.objects.create(workspace=item.workspace, reason="r", status=how, cause_comment=said, quote=WORDS)
    purge(said)
    assert bool(texts(team.agent, item)) is listed
    assert bool(KeptComment.objects.get().text) is listed


def test_the_owner_deleting_it_takes_it_off_and_keeps_nothing(team, item, say):
    """Even after somebody else edited it: it's theirs to take back."""
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    said = say(team.owner, item, WORDS)
    edit(team.agent, said, f"<p>{WORDS} Or not.</p>")
    assert team.owner.client.delete(comment_url(team.owner, said)).status_code == 204
    assert read(team.agent, item)["empty"] is True
    purge(said)
    assert read(team.agent, item)["empty"] is True and not KeptComment.objects.exists()


def test_somebody_else_deleting_it_does_not_take_it_off(team, item, say):
    """Even after the owner edited it."""
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    said = say(team.owner, item, "Draft.")
    edit(team.owner, said, f"<p>{WORDS}</p>")
    assert team.agent.client.delete(comment_url(team.agent, said)).status_code == 204
    assert texts(team.agent, item) == [WORDS]
    purge(said)
    assert texts(team.agent, item) == [WORDS]


@pytest.mark.parametrize("how", ["no user", "in bulk"])
def test_a_delete_that_does_not_say_who_does_not_take_it_off(team, item, say, how):
    """The owner's own edit came last, which is not a delete of theirs."""
    said = say(team.owner, item, "Draft.")
    edit(team.owner, said, f"<p>{WORDS}</p>")
    if how == "no user":
        IssueComment.objects.get(pk=said.pk).delete()
    else:
        IssueComment.objects.filter(pk=said.pk).delete()
    assert texts(team.agent, item) == [WORDS]
    purge(said)
    assert texts(team.agent, item) == [WORDS]


def test_deleting_the_comment_a_note_posted_leaves_the_note(team, item, path):
    """The step still says it."""
    step = path.step(team.owner, detail="on done: comment")
    path.change(team.owner, step, status="done", note=WORDS)
    posted = IssueComment.objects.get(issue=item)
    assert team.owner.client.delete(comment_url(team.owner, posted)).status_code == 204
    for _ in range(2):
        (row,) = read(team.agent, item)["answers"]
        assert (row["text"], row["comment"], row["step"]) == (WORDS, None, str(step.pk))
        if IssueComment.all_objects.filter(pk=posted.pk).exists():
            purge(posted)


def test_a_purged_comment_leaves_out_what_it_quotes(team, item, say):
    said = say(team.owner, item, "", html="<blockquote><p>Drop the tests?</p></blockquote><p>No.</p>")
    assert texts(team.agent, item) == ["No."]
    purge(said)
    assert texts(team.agent, item) == ["No."]


def test_marking_a_purged_comment_drops_its_words(team, item, say):
    purge(say(team.owner, item, WORDS))
    (row,) = read(team.agent, item)["answers"]
    for _ in range(2):  # again is no mistake
        assert mark(team.agent, item, row).status_code == 200
        assert KeptComment.objects.get().text == "" and read(team.agent, item)["empty"] is True
    refused(mark(team.agent, item, row, done=False), "can't be taken back")
    assert read(team.agent, item)["empty"] is True


@pytest.mark.parametrize("before", [True, False])
def test_a_note_stays_dealt_with_when_its_comment_is_purged(team, item, path, before):
    step = path.step(team.owner, detail="on done: comment")
    path.change(team.owner, step, status="done", note=f"{WORDS}\n\nAnd <b>how</b>.")
    posted = IssueComment.objects.get(issue=item)
    if not before:
        purge(posted)
    (row,) = read(team.agent, item)["answers"]
    assert mark(team.agent, item, row).status_code == 200
    if before:
        purge(posted)
    assert KeptComment.objects.get().text == "" and read(team.agent, item)["empty"] is True


def test_a_purge_with_no_config_keeps_the_words(team, item, say):
    said = say(team.owner, item, WORDS)
    team.path.unlink()
    purge(said)
    team.configure()
    assert texts(team.agent, item) == [WORDS]


def test_erasing_an_item_keeps_nothing(team, item, say):
    say(team.owner, item, WORDS)
    IssueActivity.objects.filter(issue=item).delete()
    IssueActivity.all_objects.filter(issue=item).delete()
    Issue.all_objects.filter(pk=item.pk).delete()
    assert not Issue.all_objects.filter(pk=item.pk).exists() and not KeptComment.objects.exists()


# step notes


def test_an_owners_note_is_listed_until_a_revision_cites_it(team, item, path):
    step = path.step(team.owner)
    path.change(team.owner, step, note=WORDS)
    (row,) = read(team.agent, item)["answers"]
    assert (row["step"], row["comment"], row["text"], row["changed"]) == (str(step.pk), None, WORDS, None)
    ok(team.agent.propose("charter", FACT, cause={"step": str(step.pk), "quote": "always say why"}), "applied")
    assert read(team.agent, item)["empty"] is True


def test_a_replaced_note_stays_listed(team, item, path):
    step = path.step(team.owner)
    path.change(team.owner, step, note=WORDS)
    path.change(team.agent, step, note="Noted.")
    path.change(team.owner, step, note="And be brief about it.")
    rows = read(team.agent, item)["answers"]
    assert [(row["text"], row["changed"]) for row in rows] == [(WORDS, "replaced"), ("And be brief about it.", None)]
    # a revision speaks only of the note as it stood
    cause = {"step": str(step.pk), "quote": "be brief about it"}
    ok(team.agent.propose("charter", FACT, cause=cause), "applied")
    assert texts(team.agent, item) == [WORDS]
    assert mark(team.agent, item, rows[0]).status_code == 200
    assert read(team.agent, item)["empty"] is True


def test_citing_the_note_that_replaced_it_does_not_take_it_off(team, item, path):
    step = path.step(team.owner)
    path.change(team.owner, step, note=WORDS)
    path.change(team.agent, step, note="Everything ships by tag.")
    cause = {"step": str(step.pk), "quote": "ships by tag"}
    ok(team.agent.propose("charter", FACT, cause=cause), "applied")
    assert texts(team.agent, item) == [WORDS]


def test_a_note_outlives_its_step(team, item, path):
    step = path.step(team.owner)
    path.change(team.owner, step, note=WORDS)
    kind = "work-items" if team.route == "v1" else "issues"
    root = f"{team.agent.root}workspaces/{team.agent.slug}/projects/{item.project_id}/{kind}/{item.pk}"
    assert team.agent.client.delete(f"{root}/steps/{step.pk}/").status_code == 204
    (row,) = read(team.agent, item)["answers"]
    assert (row["text"], row["step"], row["changed"]) == (WORDS, None, "replaced")
    assert mark(team.agent, item, row).status_code == 200
    assert read(team.agent, item)["empty"] is True


def test_a_note_its_step_also_posts_is_listed_once(team, item, path):
    step = path.step(team.owner, detail="on done: comment")
    path.change(team.owner, step, status="done", note=f"{WORDS}\n\nAnd <b>how</b>.")
    (row,) = read(team.agent, item)["answers"]
    assert row["comment"] and row["note"] is None
    cause = {"step": str(step.pk), "quote": "always say why"}
    ok(team.agent.propose("charter", FACT, cause=cause), "applied")  # citing either is enough
    assert read(team.agent, item)["empty"] is True


def test_a_local_mark_on_a_step_counts(team, item, path):
    step = path.step(team.owner)
    path.change(team.owner, step, note=WORDS)
    assert call(team.agent, "post", "local-marks", {"step": str(step.pk)}).status_code == 200
    assert read(team.agent, item)["empty"] is True
    path.change(team.owner, step, note="Something else.")
    assert "Something else." in texts(team.agent, item)


# sources and public docs


@pytest.fixture
def feature(workspace, project, item):
    """One the item changes, with sources in three repos, and its parent, which the item doesn't name."""
    tree = Feature.objects.create(project=project, slug="reports", name="Reports")
    put(write(workspace, "feature", feature=tree), "Above.", "source", target="repo:sdk:above.py")
    made = Feature.objects.create(project=project, slug="export", name="Export", parent=tree)
    FeatureChange.objects.create(issue=item, feature=made)
    repo = Repo.objects.create(workspace=workspace, name="sdk", github="acme/SDK", default_branch="main")
    repo.projects.add(project)
    put_label(item, "repo:api")
    doc = write(workspace, "feature", feature=made)
    for target in ("repo:api:a.py", "repo:web:b.ts#Top", "https://github.com/acme/sdk/blob/main/c.py"):
        put(doc, target, "source", target=target)
    put(doc, "A page.", "source", target="https://docs.test/")
    put(doc, "Gone.", "source", target="repo:web:old.ts", status="retired")
    return made


def test_sources_in_other_repos_are_listed_until_marked(team, item, feature):
    rows = read(team.agent, item)["sources"]
    assert [(row["repo"], row["feature"]) for row in rows] == [
        ("web", "feature:EP/export"),
        ("sdk", "feature:EP/export"),
    ]
    refused(mark(team.agent, item, rows[0], url="see chat"), "web address")
    assert mark(team.agent, item, rows[0]).status_code == 200
    assert read(team.agent, item)["sources"] == rows[1:]
    data = mark(team.agent, item, rows[1], url="https://github.com/acme/sdk/issues/4").json()
    assert (data["source"], data["url"]) == (rows[1]["address"], "https://github.com/acme/sdk/issues/4")
    assert read(team.agent, item)["empty"] is True
    assert mark(team.agent, item, rows[0], done=False).status_code == 204
    assert read(team.agent, item)["sources"] == rows[:1]


@pytest.mark.parametrize("url", ["", "https://github.com/acme/docs/pull/7"])
def test_public_docs_need_a_pr_or_a_mark(team, item, feature, url):
    doc = Doc.objects.get(feature=feature)
    for body in ("Guide.", "Reference."):
        put(doc, body, "source", target="repo:docs:guide.md", public_docs=True)
    found = read(team.agent, item)
    (row,) = found["docs"]
    assert row["feature"] == "feature:EP/export" and [one["text"] for one in row["sources"]] == ["Guide.", "Reference."]
    assert not [one for one in found["sources"] if one["repo"] == "docs"]
    refused(mark(team.agent, item, row, url="https://docs.test/"), "GitHub pull request")
    assert mark(team.agent, item, row, url=url).status_code == 200
    assert read(team.agent, item)["docs"] == []
    (listed,) = call(team.agent, "get", "foldback-marks", {"item": key(item)}).json()
    assert (listed["feature"], listed["url"]) == ("feature:EP/export", url)


def test_a_mark_is_for_one_item(team, item, feature, project, states):
    other = make_issue(project, "Other", state=states["doing"])
    put_label(other, "repo:api")
    FeatureChange.objects.create(issue=other, feature=feature)
    for row in read(team.agent, item)["sources"]:
        mark(team.agent, item, row)
    assert read(team.agent, item)["empty"] is True and len(read(team.agent, other)["sources"]) == 2


# the design of an idea


@pytest.fixture
def idea(project, workspace, item):
    made = make_issue(project, "Idea", epic=True)
    relate(made, item, "implemented_by")
    write(workspace, "design", issue=made)
    return made


def set_state(issue, state):
    Issue.objects.filter(pk=issue.pk).update(state=state)


@pytest.mark.parametrize("epic", [False, True])
def test_only_the_last_open_implementer_lists_the_design(team, item, idea, project, states, epic):
    other = make_issue(project, "Other", state=states["doing"], epic=epic)
    relate(idea, other, "implemented_by")
    assert read(team.agent, item)["designs"] == read(team.agent, other)["designs"] == []
    set_state(other, states["done"])
    (row,) = read(team.agent, item)["designs"]
    assert (row["address"], row["idea"], row["status"]) == (f"{key(idea)}/design", key(idea), "drafting")
    assert read(team.agent, other)["designs"] == [] and read(team.agent, item)["empty"] is False
    set_state(item, states["done"])
    assert read(team.agent, item)["designs"] == []


def test_epics_count_on_the_list(team, item, idea, project, states):
    """The list hides epics, and an idea or another implementer that is one must still count."""
    if team.route != "v1":
        pytest.skip("the web app reads one at a time")
    url = f"/api/v1/workspaces/{team.workspace.slug}/projects/{project.id}/work-items/"

    def designs():
        (row,) = results(team.agent.client.get(url, {"fields": "id,foldback"}))
        return [design["idea"] for design in row["foldback"]["designs"]]

    assert designs() == [key(idea)]
    relate(idea, make_issue(project, "Other", state=states["doing"], epic=True), "implemented_by")
    assert designs() == []


def test_settling_the_design_takes_it_off(team, item, idea):
    doc = Doc.objects.get(kind="design", issue=idea)
    settle = {"op": "doc", "status": "settled"}
    Doc.objects.filter(pk=doc.pk).update(status="building")
    ok(team.agent.propose(str(doc.address), {"op": "doc", "budget": 9}))  # waits too, and settles nothing
    assert len(read(team.agent, item)["designs"]) == 1
    pk = ok(team.agent.propose(str(doc.address), settle))["id"]
    assert read(team.agent, item)["empty"] is True
    assert team.owner.decide(pk, "reject", note="Not yet.").status_code == 200
    assert len(read(team.agent, item)["designs"]) == 1
    team.owner.accept(ok(team.agent.propose(str(doc.address), settle))["id"])
    assert read(team.agent, item)["empty"] is True


# who reads what


def test_a_reader_sees_only_what_they_may_read_but_empty_covers_all(team, item, workspace, other_project):
    hidden = Feature.objects.create(project=other_project, slug="hidden", name="Hidden")
    FeatureChange.objects.create(issue=item, feature=hidden)
    doc = write(workspace, "feature", feature=hidden)
    put(doc, "Theirs.", "source", target="repo:web:a.ts")
    put(doc, "Public.", "source", target="repo:docs:a.md", public_docs=True)
    idea = make_issue(other_project, "Hidden idea")
    relate(idea, item, "implemented_by")
    write(workspace, "design", issue=idea)
    found = read(team.agent, item)
    assert [len(found[name]) for name in ("sources", "docs", "designs")] == [1, 1, 1]
    insider = Caller(workspace, member(workspace, "insider", [item.project]), team.route)
    less = read(insider, item)
    assert less["sources"] == less["docs"] == less["designs"] == [] and less["empty"] is False
    refused(mark(insider, item, found["sources"][0]), "has no such source")
    assert mark(team.agent, item, found["sources"][0]).status_code == 200
    assert call(insider, "get", "foldback-marks", {"item": key(item)}).json() == []


def test_a_mark_says_what_is_wrong(team, item, feature, say, other_project):
    send = lambda **body: call(team.agent, "post", "foldback-marks", {"item": key(item), **body})  # noqa: E731
    source = read(team.agent, item)["sources"][0]["address"]
    for bad in (
        {},
        {"source": source, "feature": "feature:EP/export"},
        {"source": 3},
        {"source": source, "done": "no"},
        {"source": source, "step": "x"},
        {"note": "x"},
        {"source": source, "more": 1},
        {"source": source, "url": "a\x00"},
    ):
        refused(send(**bad), "send ")
    refused(send(source="feature:EP/export#S9"), "has no such source")
    refused(send(note="x", step="y"), "has no such note")
    refused(call(team.agent, "post", "foldback-marks", {"item": "EP-999", "source": source}), "no item")
    ProjectMember.objects.filter(project=item.project, member=team.agent.user).update(role=5)
    type(item.project).objects.filter(pk=item.project_id).update(guest_view_all_features=True)
    assert read(team.agent, item)["sources"]  # a guest who sees everything still marks nothing
    refused(send(source=source), "no item")
    assert not FoldbackMark.objects.exists()


def test_the_twin_is_for_readers_of_the_item(team, item, workspace, other_project):
    outsider = Caller(workspace, member(workspace, "outsider", [other_project]), "session")
    for project in (item.project, other_project):
        url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/{item.id}/foldback/"
        assert outsider.client.get(url).status_code == 404


def test_a_page_takes_the_same_queries_whatever_its_size(team, item, feature, idea, project, workspace, states, say):
    if team.route != "v1":
        pytest.skip("the web app reads one at a time")
    url = f"/api/v1/workspaces/{workspace.slug}/projects/{project.id}/work-items/"

    def count():
        with CaptureQueriesContext(connection) as queries:
            rows = results(team.agent.client.get(url, {"fields": "id,foldback"}))
        assert all(row["foldback"]["answers"] for row in rows)
        return len(rows), len(queries)

    def fill(issue):
        said = say(team.owner, issue, WORDS)
        Revision.objects.create(workspace=workspace, reason="r", status="rejected", cause_comment=said)
        IssueActivity.objects.create(
            issue=issue,
            project=project,
            workspace=workspace,
            actor=team.owner.user,
            field="step",
            new_value='[{"id": "00000000-0000-4000-8000-000000000001", "note": "Hm."}]',
        )

    fill(item)
    count()  # warm what is cached
    few, first = count()
    for i in range(6):
        other = make_issue(project, f"Item {i}", state=states["doing"])
        fill(other)
        FeatureChange.objects.create(issue=other, feature=feature)
        more = make_issue(project, f"Idea {i}", epic=True)
        relate(more, other, "implemented_by")
        write(workspace, "design", issue=more)
    many, second = count()
    assert (few, many) == (1, 7) and first == second


# a step that waits for the list to be empty


@pytest.fixture
def commits(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def waiting(item):
    """Its step, put there without a word to the wait, as if it had looked and found something left."""
    step = WorkItemStep.objects.create(
        issue=item, project=item.project, workspace=item.workspace, title="Fold back", detail="wait: foldback"
    )

    def status():
        step.refresh_from_db()
        assert (step.status == "done") is foldback.is_empty(item.pk)
        return step.status

    return status


def test_it_is_done_at_once_when_nothing_is_left(team, item):
    kind = "work-items" if team.route == "v1" else "issues"
    url = f"{team.agent.root}workspaces/{team.agent.slug}/projects/{item.project_id}/{kind}/{item.pk}/steps/"
    body = {"title": "Fold back", "detail": "wait: foldback"}
    assert team.agent.client.post(url, body, format="json").status_code == 201
    step = WorkItemStep.objects.get()
    tell(item, timezone.now(), field="step")  # its row, which the activity task writes
    step.refresh_from_db()
    assert (step.status, step.note) == ("done", "nothing left to fold back")


def test_a_revision_citing_the_words_finishes_it(team, item, say, waiting, commits):
    said = say(team.owner, item, WORDS)
    with commits():
        say(team.agent, item, "Noted.")
    assert waiting() == "pending"
    with commits():
        ok(team.agent.propose("charter", FACT, cause=caused(said)), "applied")
    assert waiting() == "done"


def test_a_waiting_revision_finishes_it(team, item, say, waiting, commits):
    said = say(team.owner, item, WORDS)
    team.path.unlink()
    with commits():
        ok(team.agent.propose("charter", FACT, cause=caused(said)))
        team.configure()
    assert waiting() == "done"


def test_a_local_mark_finishes_it(team, item, say, waiting, commits):
    say(team.owner, item, WORDS)
    (row,) = read(team.agent, item)["answers"]
    with commits():
        mark(team.agent, item, row)
    assert waiting() == "done"


def test_the_last_source_mark_finishes_it(team, item, feature, waiting, commits):
    first, second = read(team.agent, item)["sources"]
    with commits():
        mark(team.agent, item, first)
    assert waiting() == "pending"
    with commits():
        mark(team.agent, item, second)
    assert waiting() == "done"


def test_a_label_finishes_it(team, item, feature, waiting, commits):
    for name in ("web", "sdk"):
        put_label(item, f"repo:{name}")
    with commits():
        tell(item, timezone.now(), field="labels")
    assert waiting() == "done"


def test_a_deleted_comment_finishes_it(team, item, say, waiting, commits):
    said = say(team.owner, item, WORDS)
    assert team.owner.client.delete(comment_url(team.owner, said)).status_code == 204
    with commits():
        tell(item, timezone.now(), field="comment", verb="deleted")
    assert waiting() == "done"


@pytest.mark.parametrize("how", ["proposed", "accepted"])
def test_settling_the_design_finishes_it(team, item, idea, waiting, commits, how):
    Doc.objects.filter(kind="design", issue=idea).update(status="building")
    address, settle = f"{key(idea)}/design", {"op": "doc", "status": "settled"}
    if how == "proposed":
        with commits():
            ok(team.agent.propose(address, settle))
    else:
        pk = ok(team.agent.propose(address, settle))["id"]
        with commits():
            team.owner.accept(pk)
    assert waiting() == "done"


@pytest.mark.parametrize("how", ["linked", "unlinked", "reopened"])
def test_another_implementer_finishes_it(team, item, idea, project, states, waiting, commits, how):
    """The row lands on the other item, which then holds the design."""
    other = make_issue(project, "Other", state=states["done" if how == "reopened" else "doing"])
    if how == "unlinked":
        IssueRelation.objects.filter(issue=idea, related_issue=item).delete()
    else:
        relate(idea, other, "implemented_by")
    with commits():
        if how == "reopened":
            move(other, states["doing"], timezone.now())
        elif how == "linked":
            tell(other, timezone.now(), field="implements", new_identifier=idea.pk)
        else:
            tell(idea, timezone.now(), verb="deleted", field="implemented_by", old_identifier=item.pk)
    assert waiting() == "done"


def test_one_failing_item_does_not_stop_the_others(team, item, project, states, waiting, commits):
    other = make_issue(project, "Other", state=states["doing"])
    WorkItemStep.objects.create(
        issue=other, project=project, workspace=project.workspace, title="Fold back", detail="wait: foldback"
    )
    looks = mock.Mock(side_effect=[RuntimeError("broken"), True])  # whichever comes first fails
    with mock.patch.object(foldback, "is_empty", looks), commits():
        tell(item, timezone.now(), field="comment")
    assert sorted(WorkItemStep.objects.values_list("status", flat=True)) == ["done", "pending"]


def test_a_look_costs_the_same_however_many_wait(team, item, project, states, waiting, say, commits):
    say(team.owner, item, WORDS)

    def count():
        with CaptureQueriesContext(connection) as queries, commits():
            tell(item, timezone.now(), field="comment")
        return len(queries)

    def wait(name, *before):
        other = make_issue(project, name, state=states["doing"])
        say(team.owner, other, WORDS)
        for title, detail in (*before, ("Fold back", "wait: foldback")):
            WorkItemStep.objects.create(
                issue=other, project=project, workspace=project.workspace, title=title, detail=detail
            )

    one = count()
    for number in range(5):
        wait(f"Waiting {number}")
        wait(f"Building {number}", ("Build", ""))
    assert count() == one and waiting() == "pending"


def test_a_later_step_is_not_looked_at(team, project, states, commits):
    other = make_issue(project, "Building", state=states["doing"])
    for title, detail in (("Build", ""), ("Fold back", "wait: foldback")):
        WorkItemStep.objects.create(
            issue=other, project=project, workspace=project.workspace, title=title, detail=detail
        )
    with mock.patch.object(foldback, "all_empty", wraps=foldback.all_empty) as looked, commits():
        tell(other, timezone.now(), field="comment")
    looked.assert_called_once_with(set())


@pytest.mark.parametrize("approved", [False, True])
def test_closing_an_item_created_started_keeps_its_words(team, project, states, say, commits, approved):
    """The wait looks before the row of the move is written."""
    made = make_issue(project, "Started", state=states["doing"])
    tell(made, timezone.now(), verb="created")
    if approved:
        specs.baseline(Doc.objects.get(kind="spec", issue=made), timezone.now(), Doc.Via.START)
    say(team.owner, made, WORDS)
    set_state(made, states["done"])
    assert texts(team.agent, made) == [WORDS]
    made.refresh_from_db()
    move(made, states["done"], timezone.now(), old=states["doing"])
    assert texts(team.agent, made) == [WORDS]


def test_an_approval_is_no_start(team, normal, say, path):
    """Nor does it end the owner's say: a baseline recorded before the first start lists no words from then on."""
    path.change(team.owner, path.step(team.owner, "Approve plan", detail="on done: baseline"), status="done")
    assert Doc.objects.get(kind="spec", issue=normal).baseline is not None
    say(team.owner, normal, WORDS)
    assert read(team.agent, normal)["since"] is None and texts(team.agent, normal) == []


def test_a_new_approval_keeps_the_words_listed(team, item, say, path):
    say(team.owner, item, WORDS)
    path.change(team.owner, path.step(team.owner, "Approve plan", detail="on done: baseline"), status="done")
    assert texts(team.agent, item) == [WORDS]
