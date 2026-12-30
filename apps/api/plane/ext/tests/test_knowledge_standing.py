# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What becomes of a waiting proposal before anybody decides it: withdrawn, replaced, out of date, or one of two that
change the same thing."""

import uuid

import pytest

from plane.ext.knowledge.models import Doc, Entry, Revision
from plane.ext.tests.helpers import levels_policy
from plane.ext.tests.test_knowledge_browse import browse, waiting  # noqa: F401
from plane.ext.tests.test_knowledge_foldback import WORDS, caused, states, texts  # noqa: F401
from plane.ext.tests.test_knowledge_foldback import item as fold_item  # noqa: F401
from plane.ext.tests.test_knowledge_levels import FACT, PROFILE, merge, world  # noqa: F401
from plane.ext.tests.test_knowledge_revisions import ADD, no_tasks, ok, path, refused, say, team  # noqa: F401

pytestmark = pytest.mark.django_db

RETIRE = {"op": "retire", "key": "R1"}


def reword(body, key="R1"):
    return {"op": "supersede", "keys": [key], "body": body}


@pytest.fixture
def inbox(browse, team):  # noqa: F811
    """The owner's cards by id, in order; `inbox.page()` is all of it."""

    def cards(who="owner"):
        return {card["id"]: card for card in cards.page()[who]["results"]}

    cards.page = lambda: browse(team.owner.user).read("inbox")
    return cards


@pytest.fixture
def rule(world):  # noqa: F811
    return world.entry("charter", section="Rules")


def status(pk):
    return Revision.objects.get(pk=pk).status


# withdraw


def test_the_proposer_withdraws_what_still_waits(team, inbox, browse, project):  # noqa: F811
    pk = ok(team.agent.propose("charter", ADD))["id"]
    data = team.agent.decide(pk, "withdraw", note="A test.").json()
    me = str(team.agent.user.id)
    assert (data["status"], data["waits_on"], data["note"], data["decided_by"]) == ("withdrawn", None, "A test.", me)
    assert data["decided_at"]
    page = inbox.page()
    assert waiting(page) == {"owner": [], "review": []} and page["owner"]["total"] == 0
    assert browse(team.owner.user).read("index", project=str(project.id))["waiting"]["owner"] == 0
    assert team.owner.list(address="charter") == [pk] == team.owner.list(status="withdrawn")
    assert not Entry.objects.exists()


def test_a_withdrawal_needs_no_note(team):  # noqa: F811
    pk = ok(team.agent.propose("charter", ADD))["id"]
    refused(team.agent.decide(pk, "withdraw", note=3), "a note is text")
    assert team.agent.decide(pk, "withdraw").json()["note"] == ""


@pytest.mark.parametrize("who", ["pilot", "wingman", "owner"])
def test_nobody_else_withdraws_it(team, world, who):  # noqa: F811
    for pk in (
        ok(team.agent.propose("charter", ADD))["id"],
        ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"],  # which the reviewer may decide
    ):
        refused(getattr(team, who).decide(pk, "withdraw", note="Mine."), "only the account that proposed", 403)
        assert status(pk) == "proposed"


@pytest.mark.parametrize("ended", ["applied", "rejected", "withdrawn", "replaced"])
def test_what_no_longer_waits_is_not_withdrawn(team, ended):  # noqa: F811
    pk = ok(team.agent.propose("charter", ADD))["id"]
    if ended == "applied":
        team.owner.accept(pk)
    elif ended == "rejected":
        team.owner.decide(pk, "reject", note="No.")
    elif ended == "withdrawn":
        team.agent.decide(pk, "withdraw")
    else:
        ok(team.agent.propose("charter", ADD, replaces=pk))
    refused(team.agent.decide(pk, "withdraw"), f"already {ended}", 409)
    assert status(pk) == ended


@pytest.mark.parametrize("end", ["withdraw", "replace"])
def test_the_owners_words_are_listed_again(team, fold_item, say, end):  # noqa: F811
    said = say(team.owner, fold_item, WORDS)
    team.path.unlink()  # so it waits, though it quotes the owner
    pk = ok(team.agent.propose("charter", ADD, cause=caused(said)))["id"]
    team.configure()
    assert texts(team.agent, fold_item) == []
    if end == "withdraw":
        assert team.agent.decide(pk, "withdraw").status_code == 200
    else:
        ok(team.agent.propose("charter", ADD, replaces=pk))
    assert texts(team.agent, fold_item) == [WORDS]


# replace


def test_only_the_latest_version_waits(team, inbox, browse, project):  # noqa: F811
    first = ok(team.agent.propose("charter", ADD))["id"]
    second = ok(team.pilot.propose("charter", {**ADD, "body": "Say how."}, replaces=first))["id"]
    third = ok(team.agent.propose("charter", {**ADD, "body": "Say both."}, replaces=second))
    assert third["replaces"] == second
    page = inbox.page()
    assert waiting(page)["owner"] == [third["id"]] and page["owner"]["total"] == 1
    assert browse(team.owner.user).read("index", project=str(project.id))["waiting"]["owner"] == 1
    assert team.owner.list(address="charter") == [third["id"], second, first]
    old = team.owner.get(first).json()
    assert (old["status"], old["waits_on"], old["replaced_by"]) == ("replaced", None, second)
    assert old["decided_by"] == str(team.pilot.user.id) and old["decided_at"]
    for pk in (first, second):
        refused(team.owner.decide(pk), "already replaced", 409)
    team.owner.accept(third["id"])
    assert [status(pk) for pk in (first, second, third["id"])] == ["replaced", "replaced", "applied"]
    assert Entry.objects.get().body == "Say both."


@pytest.mark.parametrize("end", ["reject", "withdraw"])
def test_the_one_before_waits_again(team, inbox, end):  # noqa: F811
    first = ok(team.agent.propose("charter", ADD))["id"]
    second = ok(team.pilot.propose("charter", ADD, replaces=first))["id"]
    third = ok(team.pilot.propose("charter", ADD, replaces=second))["id"]
    for pk, back in ((third, second), (second, first)):
        caller = team.owner if end == "reject" else team.pilot
        assert caller.decide(pk, end, note="No.").status_code == 200
        assert list(inbox()) == [back]
        data = team.owner.get(back).json()
        assert (data["decided_by"], data["decided_at"], data["replaced_by"]) == (None, None, None)
    # and it can be replaced anew
    fourth = ok(team.pilot.propose("charter", ADD, replaces=first))["id"]
    assert team.owner.get(first).json()["replaced_by"] == fourth
    team.owner.decide(fourth, "reject", note="No.")
    team.owner.accept(first)


def test_lines_left_out_of_the_new_one_leave_the_old_one_replaced(team):  # noqa: F811
    old = ok(team.agent.propose("charter", ADD))["id"]
    new = ok(team.agent.propose("charter", ADD, {**ADD, "body": "Say how."}, replaces=old))["id"]
    assert team.owner.decide(new, leave_out=[1], note="Once.").json()["status"] == "applied"
    assert status(old) == "replaced"
    assert team.owner.get(old).json()["replaced_by"] == new


def test_what_applies_at_once_replaces_too(team):  # noqa: F811
    old = ok(team.agent.propose("charter", ADD))["id"]
    ok(team.owner.propose("charter", ADD, replaces=old), "applied")
    assert status(old) == "replaced"


def test_what_cannot_be_replaced(team, world, workspace, other_project):  # noqa: F811
    old = ok(team.agent.propose("charter", ADD))["id"]
    propose = team.pilot.propose
    refused(propose(PROFILE, {**ADD, "section": "Board rules"}, replaces=old), "changes charter, not")
    refused(propose("charter", {**ADD, "reason": ""}, replaces=old), "needs a reason")
    for bad in (str(uuid.uuid4()), "first", 3):
        refused(propose("charter", ADD, replaces=bad), "that you can read")
    assert status(old) == "proposed" and Revision.objects.count() == 1
    new = ok(propose("charter", ADD, replaces=old))["id"]
    refused(propose("charter", ADD, replaces=old), f"the latest one is {new}", 409)
    team.owner.accept(new)
    refused(propose("charter", ADD, replaces=new), "that one is applied", 409)


def test_what_the_agent_cannot_read_is_not_replaced(team, workspace, project, other_project):  # noqa: F811
    from plane.ext.tests.test_knowledge_revisions import Caller, member

    old = ok(team.agent.propose("project:EP/profile", {**ADD, "section": "Board rules"}))["id"]
    outsider = Caller(workspace, member(workspace, "outsider", [other_project]), team.route)
    refused(outsider.propose("charter", ADD, replaces=old), "that you can read")
    assert status(old) == "proposed"


def test_a_later_version_waits_on_who_decides_the_first(team, world, inbox):  # noqa: F811
    note = {**FACT, "from_source": "x"}
    ok(team.pilot.propose(PROFILE, note), "applied")  # on its own
    first = ok(team.agent.propose(PROFILE, {**ADD, "section": "Board rules"}))["id"]
    second = ok(team.pilot.propose(PROFILE, note, item=world.item, replaces=first))
    third = ok(team.pilot.propose(PROFILE, note, replaces=second["id"]))
    assert [(one["level"], one["waits_on"]) for one in (second, third)] == [(2, "owner")] * 2
    assert list(inbox()) == [third["id"]]
    assert team.wingman.decide(third["id"]).status_code == 403
    team.owner.accept(third["id"])


def test_a_later_version_goes_to_the_same_review(team, world, inbox):  # noqa: F811
    world.entry("project_profile", "fact", confirmed=False)
    old = ok(team.agent.propose(PROFILE, {**reword("Five.", "F1"), "from_source": "x"}, item=world.item))
    new = ok(team.pilot.propose(PROFILE, {**FACT, "from_source": "x"}, replaces=old["id"]))
    assert (new["level"], new["waits_on"], new["item"]) == (1, "review", world.item)
    assert set(old["rules"]) <= set(new["rules"])
    assert list(inbox("review")) == [new["id"]]


# out of date

FEATURE = "feature:EP/steps"
STALE = {
    "edit": ("charter", {"op": "edit", "key": "R1", "reason": "Better."}, reword("Uno.")),
    "supersede": ("charter", reword("Eins."), reword("Uno.")),
    "retire": ("charter", RETIRE, {"op": "edit", "key": "R1", "reason": "Other."}),
    "doc": ("charter", {"op": "doc", "budget": 8}, {"op": "doc", "summary": "Rules."}),
    "feature": (FEATURE, {"op": "feature", "status": "live"}, {"op": "feature", "name": "Steps too"}),
    "repo": ("repo:api/profile", {"op": "repo", "default_branch": "main"}, {"op": "repo", "owner_merges": True}),
}


@pytest.mark.parametrize("name", [*STALE, "changes", "levels"])
def test_what_changed_since_is_marked_exactly_when_an_accept_is_refused(team, world, rule, inbox, name):  # noqa: F811
    if name == "changes":
        spec = f"{world.item}/spec"
        ok(team.owner.propose(spec, {"op": "changes", "add": [FEATURE]}), "applied")
        case = spec, {"op": "changes", "remove": [FEATURE]}, {"op": "changes", "add": ["feature:EP/paths"]}
    elif name == "levels":
        policy, other = (levels_policy(team.wingman.user.id) for _ in range(2))
        other["l0"]["max_lines"] = 7
        policy["l0"]["max_lines"] = 8
        case = "levels", {"op": "levels", "policy": policy}, {"op": "levels", "policy": other}
    else:
        case = STALE[name]
    address, change, meanwhile = case
    old = ok(team.agent.propose(address, change))["id"]
    fresh = ok(team.agent.propose("charter", ADD))["id"]
    assert {pk: card["out_of_date"] for pk, card in inbox().items()} == {old: False, fresh: False}
    ok(team.owner.propose(address, meanwhile), "applied")
    assert {pk: card["out_of_date"] for pk, card in inbox().items()} == {old: True, fresh: False}
    assert inbox()[old]["can_decide"] is True  # it can still be rejected
    assert team.owner.decide(old).status_code == 409
    team.owner.accept(fresh)
    assert team.owner.decide(old, "reject", note="Too late.").status_code == 200


def test_what_a_proposal_changes_twice_is_not_out_of_date(team, rule, inbox):  # noqa: F811
    first = {"op": "edit", "key": "R1", "reason": "Better."}
    pk = ok(team.agent.propose("charter", first, RETIRE, {"op": "doc", "summary": "A."}))["id"]
    made = ok(team.agent.propose("repo:new/profile", {"op": "repo", "kind": "system", "add_projects": ["EP"]}))["id"]
    assert {card["out_of_date"] for card in inbox().values()} == {False}
    team.owner.accept(pk)
    team.owner.accept(made)


def test_a_watch_that_moved_is_a_change(team, rule, inbox):  # noqa: F811
    pk = ok(team.agent.propose("charter", RETIRE))["id"]
    ok(team.owner.propose("charter", {"op": "edit", "key": "R1", "watches": ["repo:api:src"]}), "applied")
    assert inbox()[pk]["out_of_date"] is True


# two that change the same thing


def test_both_say_so_and_the_newer_is_decided_first(team, world, rule, inbox):  # noqa: F811
    world.entry("charter", section="Rules")
    older = ok(team.agent.propose("charter", reword("Uno."), reason="Shorter."))["id"]
    newer = ok(team.pilot.propose("charter", RETIRE, ADD, reason="Not needed."))["id"]
    apart = ok(team.pilot.propose("charter", {"op": "retire", "key": "R2"}, ADD))["id"]
    cards = inbox()
    assert cards[apart]["overlaps"] == []
    on = ["charter#R1"]
    assert cards[older]["overlaps"] == [{"id": newer, "newer": True, "on": on, "reason": "Not needed."}]
    assert cards[newer]["overlaps"] == [{"id": older, "newer": False, "on": on, "reason": "Shorter."}]
    refused(team.owner.decide(older), f"{newer}, changes the same thing", 409)
    assert status(older) == "proposed"
    assert team.owner.decide(newer, "reject", note="Keep it.").status_code == 200
    assert inbox()[older]["overlaps"] == []
    team.owner.accept(older)


def test_accepting_the_newer_leaves_the_older_out_of_date(team, rule, inbox):  # noqa: F811
    older = ok(team.agent.propose("charter", reword("Uno.")))["id"]
    newer = ok(team.pilot.propose("charter", reword("Eins.")))["id"]
    team.owner.accept(newer)
    card = inbox()[older]
    assert (card["out_of_date"], card["overlaps"]) == (True, [])


def test_two_that_move_one_features_status(team, world, inbox):  # noqa: F811
    older = ok(team.agent.propose(FEATURE, {"op": "feature", "status": "live"}))["id"]
    ok(team.agent.propose(FEATURE, {"op": "feature", "status": "beta"}))
    assert inbox()[older]["overlaps"][0]["on"] == [FEATURE]
    refused(team.owner.decide(older), "changes the same thing", 409)


def test_one_waits_on_the_owner_and_one_on_a_review(team, world, inbox):  # noqa: F811
    world.entry("project_profile", "fact", confirmed=False)
    change = {**reword("Five.", "F1"), "from_source": "x"}
    older = ok(team.agent.propose(PROFILE, change, item=world.item))["id"]
    newer = ok(team.agent.propose(PROFILE, {"op": "retire", "key": "F1"}))["id"]
    (card,) = inbox("review").values()
    assert (card["id"], card["overlaps"][0]["id"]) == (older, newer)
    refused(team.wingman.decide(older), "changes the same thing", 409)


def test_a_merge_does_not_apply_the_older_either(team, world, path):  # noqa: F811
    path.step(team.pilot)
    world.entry("project_profile", "fact", confirmed=False)
    change = {**reword("Five.", "F1"), "from_source": "x"}
    older = ok(team.agent.propose(PROFILE, change, item=world.item))["id"]
    newer = ok(team.agent.propose(PROFILE, {"op": "retire", "key": "F1"}))["id"]
    merge(world.issue)
    assert (status(older), status(newer)) == ("proposed", "proposed")
    team.owner.decide(newer, "reject", note="Keep it.")
    merge(world.issue)
    assert status(older) == "applied"


def test_the_spec_panel_marks_its_proposals(team, world, browse):  # noqa: F811
    spec = Doc.objects.get(kind="spec")
    Entry.objects.create(doc=spec, kind="must_hold", section="Must hold", body="One.", reason="Why.")
    address = f"{world.item}/spec"
    older = ok(team.agent.propose(address, {"op": "retire", "key": "M1"}))["id"]
    newer = ok(team.agent.propose(address, reword("Two.", "M1")))["id"]
    client = browse(team.owner.user).client
    url = f"/api/workspaces/{team.workspace.slug}/projects/{world.issue.project_id}/issues/{world.issue.pk}/spec-panel/"
    cards = {card["id"]: card for card in client.get(url).json()["proposals"]}
    assert [cards[pk]["overlaps"][0]["newer"] for pk in (older, newer)] == [True, False]
    team.owner.accept(newer)
    (card,) = client.get(url).json()["proposals"]
    assert (card["id"], card["out_of_date"]) == (older, True)


def test_more_cards_cost_no_more_queries(team, world, inbox, django_assert_max_num_queries):  # noqa: F811
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def fill(count):
        for _ in range(count):
            key = world.entry("charter", section="Rules").key
            ok(team.agent.propose("charter", {"op": "retire", "key": key}))

    fill(2)
    with CaptureQueriesContext(connection) as few:
        inbox()
    count = len(few)  # now, as the next request clears them
    fill(8)
    with django_assert_max_num_queries(count):
        inbox()
