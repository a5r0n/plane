# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What cites an entry, whose act confirms one, who takes that back, and the owner's words marked local."""

from unittest import mock

import pytest

from plane.bgtasks.issue_activities_task import issue_activity
from plane.db.models import ProjectMember
from plane.ext.knowledge import confirming
from plane.ext.knowledge.models import Citation, Doc, Entry, LevelsPolicy, LocalMark, Revision
from plane.ext.models import WorkItemStep
from plane.ext.steps import write_step
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import levels_policy
from plane.ext.tests.test_knowledge_levels import merge
from plane.ext.tests.test_knowledge_revisions import (  # noqa: F401  fixtures
    ADD,
    Caller,
    caused,
    charter,
    comment_url,
    member,
    no_tasks,
    noted,
    ok,
    path,
    refused,
    say,
    team,
)

pytestmark = pytest.mark.django_db
FACT = {"op": "add", "kind": "fact", "section": "Sources", "body": "It ships by tag."}


@pytest.fixture
def tasks(no_tasks, monkeypatch):  # noqa: F811
    """Comments run the real activity task, as a worker would; returns what ran."""
    ran = []

    def run(*args, **kwargs):
        ran.append(kwargs["type"])
        issue_activity.apply(kwargs={**kwargs, "notification": False})

    monkeypatch.setattr(issue_activity, "delay", run)
    return ran


def call(caller, method, route, data=None):
    url = f"{caller.root}workspaces/{caller.slug}/knowledge/{route}/"
    return getattr(caller.client, method)(url, data, **({"format": "json"} if method == "post" else {}))


def cited_by(caller, address):
    response = call(caller, "get", "cited-by", {"address": address})
    assert response.status_code == 200, response.content
    return response.json()["results"]


def confirm(caller, address, route="confirm"):
    return call(caller, "post", route, {"address": address})


def confirmed():
    return {entry.address for entry in Entry.objects.filter(confirmed=True)}


def edit(caller, comment, text):
    response = caller.client.patch(comment_url(caller, comment), {"comment_html": text}, format="json")
    assert response.status_code == 200, response.content


# citations


def test_a_plan_comment_cites_what_it_names(team, workspace, normal, say, tasks):  # noqa: F811
    charter(workspace, "One.", "Two.", "Three.")
    comment = say(team.agent, normal, "", html="<p>plan — keeps charter#R1</p><p>Next, (<code>charter#R2</code>).</p>")
    assert tasks == ["comment.activity.created"]
    (row,) = cited_by(team.agent, "charter#R1")
    assert (row["entry"], row["item"]) == ("charter#R1", f"EP-{normal.sequence_id}")
    assert (row["comment"], row["step"]) == (str(comment.pk), None)
    assert {row["entry"] for row in cited_by(team.agent, "charter")} == {"charter#R1", "charter#R2"}
    assert cited_by(team.agent, "charter#R3") == []
    dates = dict(Entry.objects.values_list("key", "last_cited_at"))
    assert dates["R1"] and dates["R2"] and dates["R3"] is None
    assert confirmed() == set()


def test_an_edited_comment_cites_what_it_now_names(team, workspace, normal, say, tasks):  # noqa: F811
    charter(workspace, "One.", "Two.")
    comment = say(team.agent, normal, "plan — keeps charter#R1.")
    first = Entry.objects.get(key="R1").last_cited_at
    edit(team.agent, comment, "<p>plan — keeps charter#R1 and charter#R2.</p>")
    assert len(cited_by(team.agent, "charter#R1")) == len(cited_by(team.agent, "charter#R2")) == 1
    assert Entry.objects.get(key="R1").last_cited_at == first
    edit(team.agent, comment, "<p>plan — keeps charter#R2.</p>")
    assert cited_by(team.agent, "charter#R1") == [] and len(cited_by(team.agent, "charter#R2")) == 1


def test_a_deleted_comment_cites_nothing(team, workspace, normal, say, tasks):  # noqa: F811
    charter(workspace, "One.")
    comment = say(team.agent, normal, "As charter#R1 says.")
    assert len(cited_by(team.agent, "charter#R1")) == 1
    assert team.agent.client.delete(comment_url(team.agent, comment)).status_code == 204
    assert cited_by(team.agent, "charter#R1") == []


def test_a_step_note_cites_until_it_is_replaced(team, workspace, path, normal):  # noqa: F811
    charter(workspace, "One.", "Two.")
    step = path.step(team.agent)
    path.change(team.agent, step, note="ok — charter#R1")
    (row,) = cited_by(team.agent, "charter#R1")
    assert (row["comment"], row["step"]) == (None, str(step.pk))
    path.change(team.agent, step, title="Renamed")
    assert len(cited_by(team.agent, "charter#R1")) == 1
    step.refresh_from_db()
    write_step(normal, step, {"status": "done", "note": "ok — charter#R2"}, team.agent.user.id, "wait:ci")
    assert cited_by(team.agent, "charter#R1") == [] and len(cited_by(team.agent, "charter#R2")) == 1


def test_only_what_both_sides_can_read_is_cited(team, workspace, normal, other_project, say, tasks):  # noqa: F811
    charter(workspace, "One.")
    doc = Doc.objects.create(workspace=workspace, kind="project_profile", project=other_project)
    Entry.objects.create(doc=doc, kind="fact", section="Labels and states", body="Five.")
    outsider = Caller(workspace, member(workspace, "outsider", [other_project]), team.route)
    ProjectMember.objects.filter(project=other_project, member=team.pilot.user).delete()
    say(team.pilot, normal, "See project:OT/profile#F1 and charter#R1.")
    assert cited_by(team.agent, "project:OT/profile#F1") == []  # its writer can't read it
    assert len(cited_by(team.agent, "charter#R1")) == 1
    assert cited_by(outsider, "charter#R1") == []  # they can't read the item
    assert call(team.pilot, "get", "cited-by", {"address": "project:OT/profile"}).status_code == 404


def test_cited_by_says_what_is_wrong(team, workspace):  # noqa: F811
    charter(workspace, "One.")
    refused(call(team.agent, "get", "cited-by"), "address is required")
    refused(call(team.agent, "get", "cited-by", {"address": "repo:api:a.py"}), "is a file")
    refused(call(team.agent, "get", "cited-by", {"address": "charter#R9"}), "Nothing found", 404)


def test_a_failing_hook_breaks_no_write(team, workspace, path):  # noqa: F811
    charter(workspace, "One.")
    step = path.step(team.owner, detail="charter#R1")
    with (
        mock.patch("plane.ext.knowledge.citations.find", side_effect=RuntimeError),
        mock.patch.object(confirming, "listed", side_effect=RuntimeError),
    ):
        path.change(team.owner, step, status="done", note="charter#R1")
    step.refresh_from_db()
    assert step.status == "done" and not Citation.objects.exists() and confirmed() == set()


# what confirms


def test_the_owners_accept_confirms_what_the_revision_touches(team, workspace):  # noqa: F811
    charter(workspace, "One.", "Two.", "Three.")
    swap = {"op": "supersede", "keys": ["R1"], "body": "Uno."}
    ops = [swap, {"op": "edit", "key": "R2", "reason": "Better."}, ADD]
    pk = ok(team.agent.propose("charter", *ops))["id"]
    assert confirmed() == set()
    team.owner.accept(pk)
    assert confirmed() == {"charter#R2", "charter#R4", "charter#R5"}  # not R1, which is gone, nor R3
    assert Entry.objects.get(key="R2").last_confirmed_at


def test_the_owners_own_revision_confirms(team):  # noqa: F811
    ok(team.owner.propose("charter", ADD), "applied")
    assert confirmed() == {"charter#R1"}


def test_the_owners_quoted_comment_confirms_what_it_wrote(team, workspace, normal, say):  # noqa: F811
    charter(workspace, "One.", "Two.")
    words = caused(say(team.owner, normal, "You must always say why."))
    swap = {"op": "supersede", "keys": ["R2"], "body": "Say why."}
    ok(team.agent.propose("charter", ADD, {"op": "edit", "key": "R1", "reason": "New."}, swap, cause=words), "applied")
    assert confirmed() == {"charter#R3", "charter#R4"}


def test_the_owners_quoted_step_note_confirms(team, path):  # noqa: F811
    step = path.step(team.owner)
    path.change(team.owner, step, status="done", note="Yes, always say why.")
    ok(team.agent.propose("charter", ADD, cause=noted(step)), "applied")
    assert confirmed() == {"charter#R1"}


def test_the_owners_approve_confirms_every_entry_listed(team, workspace, path):  # noqa: F811
    charter(workspace, "One.", "Two.", "Three.", "Four.", "Five.")
    Entry.objects.filter(key="R5").update(status="retired")
    detail = "Confirm these; charter#R4 isn't one.\n- charter#R1: One.\n2. `charter#R2`, charter#R3\n* charter#R5"
    step = path.step(team.owner, detail=detail + "\nactions: Approve=done, No=failed+note")
    path.change(team.owner, step, action="No", note="Not yet.")
    assert confirmed() == set()
    path.change(team.owner, step, status="pending")
    assert confirmed() == set()
    path.change(team.owner, step, action="Approve")
    assert confirmed() == {"charter#R1", "charter#R2", "charter#R3"}


def test_the_confirm_button_is_the_owners(team, workspace):  # noqa: F811
    entry, other = charter(workspace, "One.", "Two.")
    admin = Caller(workspace, member(workspace, "admin", role=20, workspace_role=20), team.route)
    for caller in (team.agent, team.pilot, team.wingman, team.tower, admin):
        refused(confirm(caller, "charter#R1"), "only an owner account", 403)
    assert confirmed() == set()
    response = confirm(team.owner, "charter#R1")
    assert response.status_code == 200 and response.json()["confirmed"] and response.json()["last_confirmed_at"]
    assert confirmed() == {"charter#R1"}
    Entry.objects.filter(pk=other.pk).update(status="retired")
    refused(confirm(team.owner, "charter#R2"), "is retired")
    refused(confirm(team.owner, "charter#R9"), "Entry not found", 404)
    for bad in ("charter", "", None, 7, "nowhere#R1"):
        assert confirm(team.owner, bad).status_code == 400


# what doesn't


def test_naming_an_address_in_a_comment_confirms_nothing(team, workspace, normal, say, path, tasks):  # noqa: F811
    charter(workspace, "One.")
    say(team.agent, normal, "charter#R1 is the owner's decision.")
    say(team.owner, normal, "charter#R1 is wrong.")
    if team.route == "v1":
        say(team.agent, normal, "charter#R1 is fine.", created_by=str(team.owner.user.id))
    path.change(team.owner, path.step(team.owner), note="charter#R1 is wrong.")
    assert len(cited_by(team.agent, "charter#R1")) == (4 if team.route == "v1" else 3)
    assert confirmed() == set()


def test_words_that_are_not_the_owners_confirm_nothing(team, normal, say):  # noqa: F811
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    edited = say(team.owner, normal, "You must never say it.")
    edit(team.agent, edited, "<p>You must always say why.</p>")
    causes = [edited, say(team.agent, normal, "You must always say why.")]
    if team.route == "v1":
        causes.append(say(team.agent, normal, "You must always say why.", created_by=str(team.owner.user.id)))
    for comment in causes:
        ok(team.agent.propose("charter", FACT, cause=caused(comment)), "applied")  # at level 0, so not as their word
    assert Entry.objects.count() == len(causes) and confirmed() == set()


def test_what_applies_without_the_owner_confirms_nothing(team, workspace, project, normal, path):  # noqa: F811
    LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy(team.wingman.user.id))
    address = "project:EP/profile"
    Doc.objects.create(workspace=workspace, kind="project_profile", project=project)
    fact = {**FACT, "section": "Labels and states"}
    ok(team.agent.propose(address, fact), "applied")
    reviewed = ok(team.agent.propose(address, fact, item=f"EP-{normal.sequence_id}"))["id"]
    team.wingman.accept(reviewed)
    ok(team.agent.propose(address, fact, item=f"EP-{normal.sequence_id}"))
    path.step(team.pilot)
    merge(normal)
    assert Entry.objects.count() == 3 and confirmed() == set()


def test_a_step_someone_else_finishes_confirms_nothing(team, workspace, normal, path):  # noqa: F811
    charter(workspace, "One.")
    for caller in (team.agent, team.wingman, team.tower):
        path.change(caller, path.step(team.owner, detail="charter#R1"), status="done")
    waited = path.step(team.owner, detail="charter#R1")
    write_step(normal, waited, {"status": "done"}, team.owner.user.id, "wait:children")
    path.change(team.owner, path.step(team.owner, detail="charter#R1"), status="skipped")
    path.change(team.owner, path.step(team.owner, detail="charter#R1"), title="Asked")
    assert confirmed() == set()


def test_nothing_is_confirmed_while_the_config_cannot_be_read(team, workspace, normal, say, path):  # noqa: F811
    charter(workspace, "One.")
    comment = say(team.owner, normal, "You must always say why.")
    team.path.unlink()
    path.change(team.owner, path.step(team.owner, detail="charter#R1"), status="done")
    ok(team.agent.propose("charter", ADD, cause=caused(comment)))
    for route in ("confirm", "unconfirm"):
        refused(confirm(team.owner, "charter#R1", route), "nothing can be confirmed", 503)
    refused(call(team.agent, "post", "local-marks", {"comment": str(comment.pk)}), "who the owner is", 503)
    assert confirmed() == set() and not LocalMark.objects.exists()


# what takes it back


def test_only_tower_unconfirms(team, workspace):  # noqa: F811
    charter(workspace, "One.", confirmed=True)
    admin = Caller(workspace, member(workspace, "admin", role=20, workspace_role=20), team.route)
    for caller in (team.agent, team.pilot, team.wingman, team.owner, admin):
        refused(confirm(caller, "charter#R1", "unconfirm"), "only Tower", 403)
        assert confirmed() == {"charter#R1"}
    response = confirm(team.tower, "charter#R1", "unconfirm")
    assert response.status_code == 200 and response.json()["confirmed"] is False
    assert confirmed() == set()


def test_with_no_tower_named_nobody_unconfirms(team, workspace):  # noqa: F811
    charter(workspace, "One.", confirmed=True)
    team.configure(tower=None)
    refused(confirm(team.tower, "charter#R1", "unconfirm"), "only Tower", 403)


@pytest.mark.parametrize("kind, change", [("text", {"body": "Mine."}), ("source", {"target": "https://b.example"})])
def test_confirmed_words_change_by_supersede_only(team, workspace, kind, change):  # noqa: F811
    doc = Doc.objects.create(workspace=workspace, kind="charter")
    target = "https://a.example" if kind == "source" else ""
    entry = Entry.objects.create(doc=doc, kind=kind, section="Sources", body="Theirs.", target=target, confirmed=True)
    for caller in (team.agent, team.owner):
        refused(caller.propose("charter", {"op": "edit", "key": entry.key, **change}), "is confirmed, so supersede it")
    swap = {"op": "supersede", "keys": [entry.key], "body": "Mine.", **change}
    LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy(team.wingman.user.id, confirmed=1))
    team.wingman.accept(ok(team.agent.propose("charter", swap))["id"])
    entry.refresh_from_db()
    assert (entry.status, entry.confirmed) == ("superseded", True)
    assert Entry.objects.get(status="active").confirmed is False


SAID = [{"reason": "Mine."}, {"section": "Done"}, {"from_source": "Mine."}, {"overrides": "charter#R1"}]


@pytest.mark.parametrize("change", SAID, ids=lambda change: next(iter(change)))
def test_what_a_confirmed_entry_says_changes_by_the_owner_only(team, workspace, normal, say, change):  # noqa: F811
    """Where nothing is agreed yet, under a policy that lets a reviewer decide, and on the owner's quoted words."""
    charter(workspace, "One.")
    LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy(team.wingman.user.id, confirmed=1, rule=1))
    spec = Doc.objects.create(workspace=workspace, kind="spec", issue=normal)
    fields = {"doc": spec, "kind": "must_hold", "section": "Must hold", "body": "It holds.", "reason": "Why."}
    sure, other = (Entry.objects.create(**fields, confirmed=confirmed) for confirmed in (True, False))
    address, edit = f"EP-{normal.sequence_id}/spec", {"op": "edit", "key": sure.key, **change}
    if "overrides" not in change:
        ok(team.agent.propose(address, {**edit, "key": other.key}), "applied")  # an unconfirmed one is still free
    ok(team.agent.propose(address, {"op": "edit", "key": sure.key, "watches": []}), "applied")
    words = caused(say(team.owner, normal, "You must always say why."))
    for more in ({}, {"cause": words}):
        waits = ok(team.agent.propose(address, edit, **more))
        assert (waits["level"], waits["waits_on"]) == (2, "owner")
        assert team.wingman.decide(waits["id"], "accept").status_code == 403
        Revision.objects.filter(pk=waits["id"]).update(level=1)  # as if it had been proposed before the confirming
        assert team.wingman.decide(waits["id"], "accept").status_code == 403
    before = Entry.objects.get(pk=sure.pk)
    assert (before.reason, before.section, before.from_source) == ("Why.", "Must hold", "")
    assert before.confirmed and before.overrides is None
    team.owner.accept(waits["id"])
    after = Entry.objects.get(pk=sure.pk)
    assert after.confirmed and after.last_confirmed_at


@pytest.mark.parametrize("change", [{"reason": "Mine."}, {"floor": False}], ids=["reason", "floor"])
def test_a_quote_changes_no_confirmed_charter_rule(team, workspace, normal, say, change):  # noqa: F811
    (rule,) = charter(workspace, "One.", confirmed=True, floor=True)
    words = caused(say(team.owner, normal, "You must always say why."))
    ok(team.agent.propose("charter", {"op": "edit", "key": "R1", **change}, cause=words))
    after = Entry.objects.get(pk=rule.pk)
    assert (after.reason, after.floor, after.confirmed) == (rule.reason, True, True)


def test_a_revision_keeps_a_confirmation_made_meanwhile(team, workspace):  # noqa: F811
    """A revision writes the whole entry it read; the confirmation isn't its to write."""
    (entry,) = charter(workspace, "One.")
    from plane.ext.knowledge import operations

    real = operations.Edit._fill

    def slow(self, row, data):
        Entry.objects.filter(pk=entry.pk).update(confirmed=True, last_cited_at=entry.created_at)
        real(self, row, data)

    change = {"op": "edit", "key": "R1", "watches": []}
    with mock.patch.object(operations.Edit, "_fill", slow), mock.patch.object(confirming, "touched"):
        ok(team.owner.propose("charter", change), "applied")
    entry.refresh_from_db()
    assert entry.confirmed and entry.last_cited_at


# local marks


def marks(caller, issue):
    response = call(caller, "get", "local-marks", {"item": f"EP-{issue.sequence_id}"})
    assert response.status_code == 200, response.content
    return response.json()


def test_an_agent_marks_the_owners_words_local(team, normal, say, path):  # noqa: F811
    comment, step = say(team.owner, normal, "Blue, for this one."), path.step(team.owner)
    path.change(team.owner, step, note="Only here.")
    for place in ({"comment": str(comment.pk)}, {"step": str(step.pk)}):
        for _ in range(2):  # again changes nothing
            assert call(team.pilot, "post", "local-marks", place).status_code == 200
    found = marks(team.agent, normal)
    assert [(row["comment"], row["step"]) for row in found] == [(str(comment.pk), None), (None, str(step.pk))]
    assert {row["marked_by"] for row in found} == {str(team.pilot.user.id)}
    back = {"comment": str(comment.pk), "local": False}
    assert call(team.pilot, "post", "local-marks", back).status_code == 204
    assert [row["step"] for row in marks(team.agent, normal)] == [str(step.pk)]


def test_a_mark_ends_when_the_words_change(team, normal, say, path):  # noqa: F811
    comment, step = say(team.owner, normal, "Blue, for this one."), path.step(team.owner)
    path.change(team.owner, step, note="Only here.")
    for place in ({"comment": str(comment.pk)}, {"step": str(step.pk)}):
        assert call(team.pilot, "post", "local-marks", place).status_code == 200
    edit(team.owner, comment, "<p>Blue, everywhere.</p>")
    path.change(team.owner, step, note="Everywhere.")
    assert marks(team.agent, normal) == []


def test_only_the_owners_words_are_marked(team, project, normal, say):  # noqa: F811
    said = say(team.agent, normal, "The owner said blue.")
    refused(call(team.pilot, "post", "local-marks", {"comment": str(said.pk)}), "only the owner's own words")
    if team.route == "v1":
        forged = say(team.agent, normal, "Blue, for this one.", created_by=str(team.owner.user.id))
        refused(call(team.pilot, "post", "local-marks", {"comment": str(forged.pk)}), "only the owner's own words")
    real = say(team.owner, normal, "Blue, for this one.")
    ProjectMember.objects.filter(project=project, member=team.agent.user).update(role=5)
    refused(call(team.agent, "post", "local-marks", {"comment": str(real.pk)}), "that you can read")
    for bad in ({}, {"comment": "x"}, {"comment": str(real.pk), "local": "no"}, {"comment": str(real.pk), "quote": ""}):
        assert call(team.pilot, "post", "local-marks", bad).status_code == 400
    assert not LocalMark.objects.exists() and marks(team.pilot, make_issue(project, "Other")) == []
    assert WorkItemStep.objects.count() == 0
