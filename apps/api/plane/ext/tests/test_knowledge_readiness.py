# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""`fields=readiness`: what holds an item, what only warns, and who is told."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from plane.db.models import State
from plane.ext.knowledge.models import Doc, Entry, Feature, FeatureChange, Repo, Revision
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import results
from plane.ext.tests.test_knowledge_context import (
    client_of,
    key,
    link,
    mixed,
    propose,
    put_label,
    relate,
    say,
    write,
)
from plane.ext.tests.test_knowledge_reads import member

pytestmark = pytest.mark.django_db

__all__ = ["client_of", "mixed"]  # fixtures


def state_of(project, group):
    return State.objects.create(name=f"In {group}", project=project, workspace=project.workspace, group=group)


@pytest.fixture
def ready(workspace, project):
    """An item nothing holds, and never dispatched."""
    repo = Repo.objects.create(workspace=workspace, name="api", github="acme/api", default_branch="main")
    repo.projects.add(project)
    item = make_issue(project, "Ready", state=state_of(project, "unstarted"))
    put_label(item, "repo:api")
    spec = Doc.objects.create(workspace=workspace, kind="spec", issue=item)
    say(spec, "Why.", "goal", "Goal")
    say(spec, "When.", "done", "Done")
    say(spec, "Always.", "must_hold", "Must hold")
    feature = Feature.objects.create(project=project, slug="steps", name="Steps")
    FeatureChange.objects.create(issue=item, feature=feature)
    return item


@pytest.fixture
def check(clients, v1):
    def read(item, client=None):
        response = (client or clients.api_key).get(v1(f"work-items/{item.id}/"), {"fields": "readiness"})
        assert response.status_code == 200, response.content
        return response.json()["readiness"]

    return read


def codes(readiness):
    assert readiness["ok"] is not bool(readiness["reasons"])
    assert all(set(row) == {"code", "text", "address"} for row in readiness["reasons"] + readiness["warnings"])
    return [(row["code"], row["address"]) for row in readiness["reasons"]]


def spec_of(item):
    return Doc.objects.get(kind="spec", issue=item)


def test_a_ready_item_never_dispatched_is_ready(check, ready):
    assert spec_of(ready).baseline is None
    assert check(ready) == {"ok": True, "reasons": [], "warnings": []}


# each reason, on an item that nothing else holds


@pytest.mark.parametrize("kind, code", [("goal", "no_goal"), ("done", "no_done")])
def test_a_spec_needs_a_goal_and_a_done(check, ready, kind, code):
    entries = Entry.objects.filter(doc=spec_of(ready), kind=kind)
    entries.update(status="retired")
    assert codes(check(ready)) == [(code, None)]
    say(spec_of(ready), "Too long for a statement.", "text", kind.title())  # as the import stores it
    assert check(ready)["ok"]


def test_a_must_hold_needs_a_reason(check, ready):
    spec = spec_of(ready)
    long = say(spec, "A long one that says why.", "text", "Must hold", reason="Because.")
    bare = say(spec, "One that doesn't.", "text", "Must hold")
    found = check(ready)
    assert codes(found) == [("must_hold_no_reason", bare.address)]
    assert long.address not in str(found)


@pytest.mark.parametrize("labels", [[], ["repo:typo"], ["repo:elsewhere"], ["repo:typo", "repo:elsewhere"], ["bug"]])
def test_an_item_needs_a_label_with_a_repo_record(check, ready, workspace, other_project, labels):
    elsewhere = Repo.objects.create(workspace=workspace, name="elsewhere", kind="system")
    elsewhere.projects.add(other_project)  # so it doesn't serve this item's
    ready.label_issue.all().delete()
    for name in labels:
        put_label(ready, name)
    found = check(ready)
    assert codes(found) == [("no_repo", None)]
    assert all(name in found["reasons"][0]["text"] for name in labels if name != "bug")
    put_label(ready, "repo:api")
    assert check(ready)["ok"]


def test_a_system_repo_counts(check, ready, workspace, project):
    cluster = Repo.objects.create(workspace=workspace, name="cluster", kind="system")
    cluster.projects.add(project)
    ready.label_issue.all().delete()
    put_label(ready, "repo:cluster")
    assert check(ready)["ok"]


def test_a_required_source_agents_cannot_open_holds_it(check, ready, workspace):
    charter = write(workspace, "charter")
    say(charter, "Nice to have.", "source", target="https://closed.test/")
    say(charter, "Open.", "source", target="https://open.test/", required=True, readable=True)
    assert check(ready)["ok"]
    needed = say(charter, "Needed.", "source", target="https://needed.test/", required=True)
    assert codes(check(ready)) == [("unreadable_source", needed.address)]


def test_a_link_agents_cannot_open_holds_it_and_says_what_clears_it(check, ready, workspace):
    link(ready, "https://claude.ai/code/session_01AbC", "Session")
    link(ready, "https://github.com/acme/api/pull/4")
    assert check(ready)["ok"]
    url = "https://docs.test/page"
    link(ready, url)
    link(ready, url, "Again")
    found = check(ready)
    assert codes(found) == [("unreadable_source", url)]
    text = found["reasons"][0]["text"]
    assert url in text and all(way in text for way in ("remove the link", "put what it says in Plane", "charter"))
    say(write(workspace, "charter"), "Our docs.", "source", target="https://docs.test/", readable=True)
    assert check(ready)["ok"]


@pytest.mark.parametrize("kind", ["question", "text"])
@pytest.mark.parametrize("on", ["item", "parent", "idea"])
def test_an_open_question_in_a_governing_design_holds_it(check, ready, project, workspace, on, kind):
    other = make_issue(project, "Other")
    if on == "parent":
        type(ready).objects.filter(pk=ready.pk).update(parent=other)
    elif on == "idea":
        relate(other, ready, "implemented_by")
    design = write(workspace, "design", issue=ready if on == "item" else other)
    assert check(ready)["ok"]
    asked = say(design, "Which one?", kind, "Open questions")
    assert codes(check(ready)) == [("open_question", asked.address)]
    Entry.objects.filter(pk=asked.pk).update(status="superseded")
    assert check(ready)["ok"]


def test_a_question_elsewhere_does_not_hold_it(check, ready, workspace):
    say(spec_of(ready), "Which one?", "question", "Behaviour")
    say(write(workspace, "charter"), "Which one?", "question")
    assert check(ready)["ok"]


def test_only_a_started_item_can_lack_its_baseline(check, ready, project):
    waiting = ready.state
    started = state_of(project, "started")
    type(ready).objects.filter(pk=ready.pk).update(state=started)
    assert codes(check(ready)) == [("not_baselined", None)]
    type(ready).objects.filter(pk=ready.pk).update(state=waiting)  # sent back: its next start records one
    assert check(ready)["ok"]
    type(ready).objects.filter(pk=ready.pk).update(state=started)
    revision = Revision.objects.create(workspace=ready.workspace, doc=spec_of(ready), status="applied", reason="r")
    Doc.objects.filter(pk=spec_of(ready).pk).update(baseline=revision)
    assert check(ready)["ok"]


def test_naming_no_feature_only_warns(check, ready):
    FeatureChange.objects.all().delete()
    found = check(ready)
    assert found["ok"] and [(row["code"], row["address"]) for row in found["warnings"]] == [("no_changes", None)]


def test_several_reasons_at_once_never_share_code_and_address(check, project, workspace):
    """A caller tells an item's reasons apart by these two."""
    item = make_issue(project, "Nothing done", state=state_of(project, "started"))
    for name in ("repo:one", "repo:two"):
        put_label(item, name)
    for url in ("https://a.test/", "https://b.test/", "https://a.test/"):
        link(item, url)
    spec = Doc.objects.create(workspace=workspace, kind="spec", issue=item)
    design = Doc.objects.create(workspace=workspace, kind="design", issue=item)
    for body in ("One.", "Two."):
        say(spec, body, "text", "Must hold")
        say(design, body, "question", "Open questions")
        say(design, body, "source", target="https://same.test/", required=True)
    found = codes(check(item))
    assert len(found) == len(set(found))
    assert sorted(code for code, _ in found) == sorted(
        ["no_goal", "no_done", "no_repo", "not_baselined"]
        + ["must_hold_no_reason", "open_question"] * 2
        + ["unreadable_source"] * 4
    )


# the routes


def test_every_item_read_takes_the_field(clients, ready, v1, url, workspace):
    by_key = f"/api/v1/workspaces/{workspace.slug}/work-items/{key(ready)}/"
    whole = {"ok": True, "reasons": [], "warnings": []}
    for path in (v1(f"work-items/{ready.id}/"), v1("work-items/"), by_key):

        def read(fields=None, path=path):
            data = clients.api_key.get(path, {"fields": fields} if fields else {}).json()
            return data["results"][0] if "results" in data else data

        assert "readiness" not in read() and "readiness" not in read("name")
        assert read("name,readiness") == {"name": "Ready", "readiness": whole}
        both = read("spec,readiness,custom_fields")
        assert both["readiness"] == whole and both["spec"]["address"] == f"{key(ready)}/spec"
        assert "custom_fields" in both
    twin = clients.session.get(url(f"issues/{ready.id}/readiness/"))
    assert twin.status_code == 200 and twin.json() == whole


def test_an_epic_has_it_too(check, epic):
    assert ("no_goal", None) in codes(check(epic))


def test_an_epic_parents_design_counts_on_the_list(clients, ready, epic, workspace, v1):
    """The list hides epics, and the walk must still see them."""
    type(ready).objects.filter(pk=ready.pk).update(parent=epic)
    asked = say(write(workspace, "design", issue=epic), "Which?", "question", "Open questions")
    (row,) = results(clients.api_key.get(v1("work-items/"), {"fields": "id,readiness"}))
    assert row["id"] == str(ready.id) and codes(row["readiness"]) == [("open_question", asked.address)]


def test_a_page_takes_the_same_queries_whatever_its_size(clients, project, workspace, ready, v1):
    def count():
        with CaptureQueriesContext(connection) as queries:
            rows = results(clients.api_key.get(v1("work-items/"), {"fields": "id,readiness"}))
        return len(rows), len(queries)

    def add(number):
        for i in range(number):
            parent = make_issue(project, f"Parent {i}", epic=True)
            idea = make_issue(project, f"Idea {i}", epic=True)
            item = make_issue(project, f"Item {i}", parent=parent)
            relate(idea, item, "implemented_by")
            put_label(item, "repo:api")
            link(item, f"https://{i}.test/")
            say(write(workspace, "design", issue=idea), "Which?", "question", "Open questions")
            feature = Feature.objects.create(project=project, slug=f"f-{parent.sequence_id}", name="F")
            write(workspace, "feature", feature=feature)
            FeatureChange.objects.create(issue=item, feature=feature)
            Doc.objects.create(workspace=workspace, kind="spec", issue=item)

    add(1)
    count()  # warm what is cached
    few, first = count()
    add(8)
    many, second = count()
    assert (few, many) == (2, 10) and first == second


# who is told


def test_no_reason_names_what_the_caller_cannot_read(client_of, workspace, project, other_project, mixed):
    def read(user):
        path = f"/api/v1/workspaces/{workspace.slug}/work-items/{key(mixed.item)}/"
        response = client_of(user).get(path, {"fields": "readiness"})
        assert response.status_code == 200, response.content
        return response.json()["readiness"]

    inside = codes(read(member(workspace, "both", [project, other_project])))
    assert {"open_question", "unreadable_source"} <= {code for code, _ in inside}
    outside = read(member(workspace, "one", [other_project]))
    assert codes(outside) == [("no_goal", None), ("no_done", None), ("no_repo", None)]
    text = str(outside).replace("repo:hidden-repo", "")  # the item's own label, which they see on it
    assert not [word for word in ("hidden", "EP", key(mixed.idea)) if word in text]


def test_a_limited_guest_is_told_only_of_their_own(client_of, clients, workspace, project, ready, check):
    project.guest_view_all_features = False
    project.save()
    guest = member(workspace, "guest", [project], role=5)
    parent = make_issue(project, "Another's")
    type(ready).objects.filter(pk=ready.pk).update(created_by=guest, parent=parent)
    say(write(workspace, "design", issue=parent), "Another's question", "question", "Open questions")
    assert not check(ready)["ok"]
    path = f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/"
    web = client_of(guest)
    web.force_authenticate(user=guest)
    response = web.get(f"{path}{ready.id}/readiness/")
    assert response.status_code == 200 and response.json()["ok"], response.content
    assert web.get(f"{path}{parent.id}/readiness/").status_code == 404


def test_someone_outside_the_project_gets_404_from_the_twin(client_of, workspace, project, other_project, ready):
    path = f"/api/workspaces/{workspace.slug}/projects/{other_project.id}/issues/{ready.id}/readiness/"
    both = member(workspace, "both", [project, other_project])
    web = client_of(both)
    web.force_authenticate(user=both)
    assert web.get(path.replace(str(other_project.id), str(project.id))).status_code == 200
    assert web.get(path).status_code == 404  # not through a project it isn't in
    for name, projects in (("none", []), ("other", [other_project])):
        user = member(workspace, name, projects, workspace_role=20)
        web = client_of(user)
        web.force_authenticate(user=user)
        for at in (project, other_project):
            path = f"/api/workspaces/{workspace.slug}/projects/{at.id}/issues/{ready.id}/readiness/"
            assert web.get(path).status_code == 404


def test_a_proposal_does_not_make_it_ready(check, ready):
    """What waits for an accept isn't agreed, whichever way it points."""
    propose(spec_of(ready), operations=[{"op": "retire", "key": "G1"}])
    assert check(ready)["ok"]
