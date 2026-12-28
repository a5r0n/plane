# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What the web app's knowledge pages read: a project's index, one page per address, and the inbox."""

import pytest
from rest_framework.test import APIClient

from plane.ext.knowledge.models import Doc, Feature, FeatureChange, LevelsPolicy, Revision
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import levels_policy
from plane.ext.tests.test_knowledge_levels import FACT, world  # noqa: F401
from plane.ext.tests.test_knowledge_reads import base, entry, member  # noqa: F401
from plane.ext.tests.test_knowledge_revisions import ADD, no_tasks, ok, path, team  # noqa: F401

pytestmark = pytest.mark.django_db


class Browser:
    def __init__(self, workspace, user):
        self.client, self.slug = APIClient(), workspace.slug
        self.client.force_authenticate(user=user)

    def get(self, route, **query):
        return self.client.get(f"/api/workspaces/{self.slug}/knowledge/{route}/", query)

    def read(self, route, **query):
        response = self.get(route, **query)
        assert response.status_code == 200, response.content
        return response.json()


@pytest.fixture
def browse(workspace):
    return lambda user: Browser(workspace, user)


# one page per address


def test_every_form_of_address_opens_its_entry(browse, base, create_user):  # noqa: F811
    reader = browse(create_user)
    addresses = set(base.docs) - {"repo:orphan/profile"}
    assert {"group:sdks/profile", "group:bots/profile"} < addresses
    for address in addresses:
        page = reader.read("page", address=f"{address}#R1")
        assert (page["doc"]["address"], page["entry"]["address"]) == (address, f"{address}#R1")
        assert reader.read("page", address=address)["entry"] is None


def test_a_page_goes_only_to_who_reads_the_doc(browse, base, workspace, other_project):  # noqa: F811
    outsider = browse(member(workspace, "outsider", [other_project]))
    for address in base.docs:
        expected = 200 if address in {"charter", "ref:glossary", "repo:shared/profile"} else 404
        assert outsider.get("page", address=f"{address}#R1").status_code == expected, address


def test_a_replaced_or_retired_entry_still_opens(browse, base, create_user):  # noqa: F811
    doc = base.docs["charter"]
    new = entry(doc, body="new")
    old = entry(doc, body="old", status="superseded", superseded_by=new)
    gone = entry(doc, body="gone", status="retired")
    reader = browse(create_user)
    page = reader.read("page", address=old.address)
    assert (page["entry"]["status"], page["entry"]["superseded_by"]) == ("superseded", new.address)
    assert old.address not in {row["address"] for row in page["doc"]["entries"]}
    assert reader.read("page", address=gone.address)["entry"]["status"] == "retired"


def test_an_entry_that_never_was_opens_its_doc(browse, base, create_user):  # noqa: F811
    page = browse(create_user).read("page", address="charter#R99")
    assert page["doc"]["address"] == "charter" and page["entry"] is None


def test_levels_and_files(browse, base, workspace, create_user):  # noqa: F811
    reader = browse(create_user)
    assert reader.get("page", address="levels").status_code == 404
    LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy())
    assert reader.read("page", address="levels")["levels"]["policy"]["knowledge"]
    file = reader.read("page", address="repo:api:docs/a b.md#setup")["file"]
    assert file["url"] == "https://github.com/acme/api/blob/main/docs/a%20b.md#setup"
    assert reader.read("page", address="repo:api:docs/")["file"]["url"].startswith("https://github.com/acme/api/tree/")
    assert reader.read("page", address="repo:shared:a.txt")["file"]["url"] is None  # a system has no GitHub repo
    assert reader.get("page", address="repo:orphan:a.txt").status_code == 404


@pytest.mark.parametrize("query", [{}, {"address": ""}, {"address": "nope"}, {"address": "charter#R1\x00"}])
def test_what_is_not_an_address_is_refused(browse, create_user, query):
    assert browse(create_user).get("page", **query).status_code == 400


def test_a_feature_page_lists_the_open_items_changing_it(
    browse,
    base,  # noqa: F811
    project,
    normal,
    done_state,
    workspace,
    other_project,
):
    epic = make_issue(project, "Big", epic=True)
    closed = make_issue(project, "Shipped", state=done_state)
    hidden = make_issue(other_project, "Theirs")
    make_issue(project, "Unrelated")
    for issue in (normal, epic, closed, hidden):
        FeatureChange.objects.create(issue=issue, feature=base.feature)
    reader = browse(member(workspace, "reader", [project]))
    page = reader.read("page", address="feature:EP/steps")
    assert [row["name"] for row in page["items"]] == ["Big", normal.name]
    assert page["items"][1]["item"] == f"EP-{normal.sequence_id}"
    assert reader.read("page", address="charter")["items"] is None


def test_a_feature_with_no_doc_yet_has_a_page(browse, team, project, normal, workspace, other_project):  # noqa: F811
    feature = {"op": "feature", "name": "Billing", "status": "planned"}
    team.owner.accept(ok(team.agent.propose("feature:EP/billing", feature))["id"])
    assert not Doc.objects.filter(kind="feature", feature__slug="billing").exists()
    FeatureChange.objects.create(issue=normal, feature=Feature.objects.get(slug="billing"))
    reader = browse(team.agent.user)
    listed = reader.read("index", project=str(project.id))["features"]
    assert "feature:EP/billing" in {row["address"] for row in listed}
    for address in ("feature:EP/billing", "feature:EP/billing#R1"):
        page = reader.read("page", address=address)
        assert (page["doc"]["address"], page["doc"]["title"]) == ("feature:EP/billing", "Billing")
        assert page["doc"]["entries"] == [] and page["entry"] is None
        assert [row["name"] for row in page["items"]] == [normal.name]
    assert reader.get("page", address="feature:EP/nope").status_code == 404
    outsider = browse(member(workspace, "outsider", [other_project]))
    assert outsider.get("page", address="feature:EP/billing").status_code == 404


# a project's index


def test_the_index_holds_what_governs_the_project(browse, base, project, create_user):  # noqa: F811
    Feature.objects.create(project=project, slug="paths", name="Paths", parent=base.feature)
    Feature.objects.create(project=project, slug="old", name="Old", status="removed")
    index = browse(create_user).read("index", project=str(project.id))
    assert index["product"]["address"] == "project:EP/product"
    assert [(row["address"], row["parent"]) for row in index["features"]] == [
        ("feature:EP/paths", "steps"),
        ("feature:EP/steps", None),
    ]
    listed = [row["address"] for row in index["docs"]]
    assert listed[0] == "charter"
    specs = {address for address in base.docs if address.endswith("/spec")}
    assert set(listed) == set(base.docs) - specs - {"repo:orphan/profile", "project:EP/product", "feature:EP/steps"}
    kinds = [row["kind"] for row in index["docs"]]
    order = ["charter", "project_profile", "repo_profile", "design", "reference"]
    assert kinds == sorted(kinds, key=order.index)


def test_the_index_leaves_out_what_ended_and_what_serves_others(
    browse,
    base,  # noqa: F811
    workspace,
    create_user,
    project,
    other_project,
):
    Doc.objects.filter(kind="design").update(status="settled")
    Doc.objects.filter(kind="reference", slug="glossary").update(status="retired")
    reader = browse(create_user)
    listed = {row["address"] for row in reader.read("index", project=str(project.id))["docs"]}
    assert not any(address.endswith("/design") for address in listed) and "ref:glossary" not in listed
    other = reader.read("index", project=str(other_project.id))
    assert other["product"] is None and other["features"] == []
    assert {row["address"] for row in other["docs"]} == {"charter", "repo:shared/profile"}


def test_the_index_is_for_the_projects_members(browse, base, workspace, project, other_project):  # noqa: F811
    outsider = browse(member(workspace, "outsider", [other_project]))
    assert outsider.get("index", project=str(project.id)).status_code == 404
    assert outsider.get("index", project="nope").status_code == 400
    assert outsider.get("index").status_code == 400


@pytest.mark.parametrize("route", ["index", "page", "inbox"])
def test_no_login_is_refused(browse, create_user, route):
    reader = browse(create_user)
    reader.client = APIClient()
    assert reader.get(route, address="charter").status_code in (401, 403)


# the inbox


def waiting(page):
    return {who: [card["id"] for card in page[who]["results"]] for who in ("owner", "review")}


def test_the_inbox_holds_what_waits_and_who_may_decide(browse, team, world, workspace):  # noqa: F811
    first = ok(team.agent.propose("charter", ADD))["id"]
    second = ok(team.agent.propose("charter", {**ADD, "body": "Say how."}))["id"]
    review = ok(team.agent.propose("feature:EP/steps", {**FACT, "section": "What it does"}, item=world.item))
    assert review["waits_on"] == "review"
    expected = {"owner": [second, first], "review": [review["id"]]}
    may = {"owner": (True, True), "wingman": (False, True), "agent": (False, False)}
    for name, (owners, reviews) in may.items():
        page = browse(getattr(team, name).user).read("inbox")
        assert waiting(page) == expected
        assert {card["can_decide"] for card in page["owner"]["results"]} == {owners}
        assert {card["can_decide"] for card in page["review"]["results"]} == {reviews}
    team.owner.accept(first)
    page = browse(team.owner.user).read("inbox")
    assert waiting(page) == {"owner": [second], "review": [review["id"]]} and page["owner"]["total"] == 1


def test_a_reviewer_is_not_offered_its_own(browse, team, world):  # noqa: F811
    ok(team.wingman.propose("feature:EP/steps", {**FACT, "section": "What it does"}, item=world.item))
    (card,) = browse(team.wingman.user).read("inbox")["review"]["results"]
    assert card["can_decide"] is False


def test_nobody_is_offered_a_decision_without_the_identity_config(browse, team, world):  # noqa: F811
    ok(team.agent.propose("feature:EP/steps", {**FACT, "section": "What it does"}, item=world.item))
    team.configure("{")
    for caller in (team.owner, team.wingman):
        (card,) = browse(caller.user).read("inbox")["review"]["results"]
        assert card["can_decide"] is False


def test_the_inbox_leaves_out_what_the_reader_cannot_open(browse, team, workspace, other_project):  # noqa: F811
    ok(team.agent.propose("project:EP/profile", {**ADD, "section": "Board rules"}))
    outsider = browse(member(workspace, "outsider", [other_project]))
    assert waiting(outsider.read("inbox")) == {"owner": [], "review": []}


def test_only_the_owner_may_confirm_and_sees_the_count(browse, team, project):  # noqa: F811
    ok(team.agent.propose("charter", ADD))
    for name, owner in (("owner", True), ("agent", False)):
        index = browse(getattr(team, name).user).read("index", project=str(project.id))
        groups = {"status": 0, "retire": 0, "read": 1}
        assert (index["owner"], index["waiting"]) == (owner, {"owner": 1, "review": 0, "groups": groups})


def test_the_pushs_address_is_the_web_apps_inbox():
    """The web app's test reads the same constant from its side."""
    from plane.ext.knowledge.notify import INBOX

    assert INBOX == "/{slug}/knowledge/inbox/"


def test_the_inbox_groups_proposals_by_how_much_reading_they_take(browse, team, world, project):  # noqa: F811
    old = world.entry("project_profile", "fact", confirmed=True)
    status = ok(team.agent.propose("feature:EP/steps", {"op": "feature", "status": "live"}))["id"]
    retire = ok(team.agent.propose("project:EP/profile", {"op": "retire", "key": old.key}))["id"]
    read = ok(team.agent.propose("charter", ADD))["id"]
    rule = {**ADD, "section": "Board rules"}
    both = ok(team.agent.propose("project:EP/profile", {"op": "retire", "key": old.key}, rule))
    page = browse(team.owner.user).read("inbox")
    groups = {card["id"]: card["group"] for card in page["owner"]["results"]}
    assert groups == {status: "status", retire: "retire", read: "read", both["id"]: "read"}
    expected = {"status": 1, "retire": 1, "read": 2}
    assert page["owner"]["groups"] == expected
    assert browse(team.owner.user).read("index", project=str(project.id))["waiting"]["groups"] == expected


def test_the_counts_cover_more_than_the_inbox_shows(browse, team, world, project, workspace):  # noqa: F811
    entry = world.entry("charter", "rule", section="Rules")
    retire = {"op": "retire", "key": entry.key, "result": {"before": {entry.key: {"body": "One."}}, "touches": []}}
    Revision.objects.bulk_create(
        Revision(workspace=workspace, address="charter", reason="Old.", operations=[retire], level=2,
                 workspace_wide=True)
        for _ in range(105)
    )  # fmt: skip
    page = browse(team.owner.user).read("inbox")
    assert (page["owner"]["total"], len(page["owner"]["results"])) == (105, 100)
    assert page["owner"]["groups"] == {"status": 0, "retire": 105, "read": 0}
    index = browse(team.owner.user).read("index", project=str(project.id))
    assert index["waiting"]["groups"] == page["owner"]["groups"] and index["waiting"]["owner"] == 105
