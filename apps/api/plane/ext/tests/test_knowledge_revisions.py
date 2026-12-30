# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Changing knowledge: proposing, deciding and listing revisions, and whose word applies them."""

import json
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from plane.db.models import APIToken, IssueActivity, IssueComment, Project, ProjectMember, State, User, WorkspaceMember
from plane.ext.knowledge import identities
from plane.ext.knowledge.models import (
    Doc,
    Entry,
    EntryWatch,
    Feature,
    FeatureChange,
    FeatureRepo,
    Group,
    Repo,
    Revision,
)
from plane.ext.models import WorkItemStep
from plane.ext.steps import write_step
from plane.ext.tests.conftest import make_issue, make_project
from plane.ext.tests.helpers import run_in_threads

pytestmark = pytest.mark.django_db

ADD = {"op": "add", "kind": "rule", "section": "Rules", "body": "Say why.", "reason": "It helps."}


def member(workspace, name, projects=(), role=15, workspace_role=15):
    user = User.objects.create(email=f"{name}@plane.so", username=name, display_name=name)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=workspace_role, is_active=True)
    for project in projects:
        ProjectMember.objects.create(project=project, member=user, role=role, is_active=True)
    return user


class Caller:
    """One user over one of the two routes."""

    def __init__(self, workspace, user, route):
        self.user, self.client, self.slug = user, APIClient(), workspace.slug
        self.root = "/api/v1/" if route == "v1" else "/api/"
        if route == "v1":
            token = APIToken.objects.create(user=user, workspace=workspace, label="t")
            self.client.credentials(HTTP_X_API_KEY=token.token)
        else:
            self.client.force_authenticate(user=user)
        self.base = f"{self.root}workspaces/{workspace.slug}/knowledge/revisions/"

    def propose(self, address, *operations, reason="Because.", **more):
        body = {"address": address, "reason": reason, "operations": list(operations), **more}
        return self.client.post(self.base, body, format="json")

    def decide(self, pk, decision="accept", **more):
        return self.client.post(f"{self.base}{pk}/decide/", {"decision": decision, **more}, format="json")

    def accept(self, pk):
        response = self.decide(pk)
        assert response.status_code == 200, response.content
        return response.json()

    def get(self, pk):
        return self.client.get(f"{self.base}{pk}/")

    def list(self, **query):
        response = self.client.get(self.base, query)
        assert response.status_code == 200, response.content
        return [row["id"] for row in response.json()["results"]]


@pytest.fixture(params=["v1", "session"])
def team(request, workspace, project, other_project, tmp_path, monkeypatch):
    """The owner, Tower and the two agents the config names, and an agent it doesn't, in both projects."""
    projects = [project, other_project]
    people = {
        name: Caller(workspace, member(workspace, name, projects), request.param)
        for name in ("owner", "tower", "pilot", "wingman", "agent")
    }
    path = tmp_path / "effects.json"

    def configure(data=None, **keys):
        text = data if data is not None else json.dumps({**config, **keys})
        path.unlink(missing_ok=True)
        path.write_text(text)
        monkeypatch.setenv("SQUADRON_STEP_EFFECTS", str(path))
        from plane.ext.effects import config as effects

        effects._load.cache_clear()

    config = {
        "owners": [str(people["owner"].user.id)],
        "tower": str(people["tower"].user.id),
        "roles": {name: str(people[name].user.id) for name in ("pilot", "wingman")},
    }
    configure()
    return SimpleNamespace(
        **people, route=request.param, configure=configure, path=path, env=monkeypatch, workspace=workspace
    )


@pytest.fixture
def say():
    """Post a comment through the web app's route or v1, as any client would."""

    def post(caller, issue, text, html=None, **extra):
        kind = "work-items" if "/v1/" in caller.root else "issues"
        url = f"{caller.root}workspaces/{caller.slug}/projects/{issue.project_id}/{kind}/{issue.pk}/comments/"
        body = {"comment_html": html or f"<p>{text}</p>", **extra}
        response = caller.client.post(url, body, format="json")
        assert response.status_code == 201, response.content
        return IssueComment.objects.get(pk=response.json()["id"])

    return post


@pytest.fixture(autouse=True)
def no_tasks(monkeypatch):
    monkeypatch.setattr("celery.app.task.Task.delay", lambda *a, **k: None)


def ok(response, status="proposed"):
    assert response.status_code == 201, response.content
    assert response.json()["status"] == status, response.json()
    return response.json()


def refused(response, text, code=400):
    assert response.status_code == code and text in response.json()["error"], response.content


def charter(workspace, *bodies, **fields):
    doc, _ = Doc.objects.get_or_create(workspace=workspace, kind="charter")
    return [
        Entry.objects.create(doc=doc, kind="rule", section="Rules", body=body, reason="Why.", **fields)
        for body in bodies
    ]


def rows():
    return list(IssueActivity.objects.filter(field="knowledge").order_by("project__identifier"))


# propose, accept, reject


def test_a_proposal_waits_on_the_owner_and_changes_nothing(team):
    data = ok(team.agent.propose("charter", ADD))
    assert data["waits_on"] == "owner" and data["level"] is None
    assert data["proposed_by"] == str(team.agent.user.id)
    assert not Doc.objects.exists() and not Entry.objects.exists() and not rows()


def test_accept_applies_it(team):
    data = team.owner.accept(ok(team.agent.propose("charter", ADD))["id"])
    entry = Entry.objects.get()
    assert (data["status"], data["waits_on"], data["decided_by"]) == ("applied", None, str(team.owner.user.id))
    assert data["operations"][0]["touches"] == ["R1"]
    assert (entry.address, entry.body, entry.confirmed) == ("charter#R1", "Say why.", True)
    assert entry.created_by_id == team.agent.user.id


def test_reject_needs_a_note_and_changes_nothing(team):
    pk = ok(team.agent.propose("charter", ADD))["id"]
    refused(team.owner.decide(pk, "reject"), "needs a note")
    data = team.owner.decide(pk, "reject", note="Not now.").json()
    assert (data["status"], data["note"], data["decided_by"]) == ("rejected", "Not now.", str(team.owner.user.id))
    assert not Entry.objects.exists() and not rows()


def test_a_decided_revision_stays_decided(team):
    pk = ok(team.agent.propose("charter", ADD))["id"]
    team.owner.accept(pk)
    refused(team.owner.decide(pk), "already applied", 409)
    refused(team.owner.decide(pk, "reject", note="No."), "already applied", 409)
    assert Entry.objects.count() == 1


def test_a_stale_proposal_is_not_applied(team, workspace):
    rule, other = charter(workspace, "One.", "Two.")
    pk = ok(team.agent.propose("charter", {"op": "supersede", "keys": ["R1"], "body": "Uno."}))["id"]
    gone = ok(team.agent.propose("charter", {"op": "retire", "key": "R2"}))["id"]
    rule.reason = "Another reason."
    rule.save()
    other.status = "retired"
    other.save()
    refused(team.owner.decide(pk), "propose it again", 409)
    refused(team.owner.decide(gone), "R2 is retired", 409)
    assert team.agent.get(pk).json()["status"] == "proposed"
    assert Entry.objects.filter(status="active").get() == rule


@pytest.mark.parametrize(
    "body, text",
    [
        ({"reason": " "}, "needs a reason"),
        ({"operations": []}, "at least one"),
        ({"operations": [{"op": "drop"}]}, "op is one of"),
        ({"operations": [{"op": ["add"]}]}, "op is one of"),
        ({"operations": [{**ADD, "confirmed": True}]}, "takes no confirmed"),
        ({"operations": [{"op": "add", "kind": "rule"}]}, "needs section, body"),
        ({"operations": [{**ADD, "body": 3}]}, "body must be text"),
        ({"operations": [{**ADD, "body": "x" * 401}]}, "at most 400"),
        ({"operations": [{**ADD, "reason": ""}]}, "needs a reason"),
        ({"operations": [{**ADD, "section": "Goal"}]}, "no section"),
        ({"operations": [{"op": "doc", "budget": -1}]}, "budget"),
        ({"operations": [{"op": "edit", "key": "R1"}]}, "changes nothing"),
        ({"operations": [{"op": "retire", "key": "R9"}]}, "no entry charter#R9"),
        ({"operations": [{"op": "repo", "kind": "system"}]}, "goes with a repo address"),
        ({"address": "charter#R1"}, "name its doc"),
        ({"address": "repo:api:src"}, "is a file"),
        ({"address": "nope"}, "not a knowledge address"),
        ({"address": "EP-99/spec"}, "no such item"),
        ({"level": 0}, "takes no level"),
        ({"operations": [{**ADD, "body": "a\x00b"}]}, "null character"),
    ],
)
def test_a_proposal_that_cannot_apply_is_refused(team, body, text):
    sent = {"address": "charter", "reason": "Because.", "operations": [ADD], **body}
    refused(team.agent.client.post(team.agent.base, sent, format="json"), text)
    assert not Revision.objects.exists() and not Doc.objects.exists()


# what a revision can create and change


def test_a_revision_creates_a_repo_with_its_first_entry(team, project, other_project):
    op = {"op": "repo", "kind": "code", "github": "acme/api", "default_branch": "main", "add_projects": ["EP", "OT"]}
    fact = {"op": "add", "kind": "fact", "section": "Deploy", "body": "Ships by tag."}
    pk = ok(team.agent.propose("repo:api/profile", op, fact))["id"]
    assert not Repo.objects.exists()
    team.owner.accept(pk)
    repo = Repo.objects.get()
    assert (repo.github, set(repo.projects.all())) == ("acme/api", {project, other_project})
    assert Entry.objects.get().address == "repo:api/profile#F1"


def profile(caller):
    url = f"{caller.root}workspaces/{caller.slug}/knowledge/docs/"
    return caller.client.get(url, {"address": "repo:api/profile"})


NEW_REPO = {"op": "repo", "kind": "code", "github": "acme/api", "default_branch": "main", "add_projects": ["EP"]}


def test_a_repo_with_no_entries_still_has_its_profile(team):
    op = {**NEW_REPO, "owner_merges": True}
    dropped, kept = (ok(team.agent.propose("repo:api/profile", op))["id"] for _ in range(2))
    assert not Repo.objects.exists() and not Doc.objects.exists()
    assert team.owner.decide(dropped, "reject", note="Not yet.").status_code == 200
    assert not Repo.objects.exists() and not Doc.objects.exists()
    team.owner.accept(kept)
    response = profile(team.agent)
    assert response.status_code == 200, response.content
    data = response.json()
    assert (data["anchor"]["name"], data["anchor"]["owner_merges"], data["entries"]) == ("api", True, [])


def test_a_repo_edit_creates_the_profile_it_lacks(team, workspace, project):
    Repo.objects.create(workspace=workspace, name="api", kind="system").projects.add(project)
    assert profile(team.agent).status_code == 404
    team.owner.accept(ok(team.agent.propose("repo:api/profile", {"op": "repo", "owner_merges": True}))["id"])
    assert profile(team.agent).json()["anchor"]["owner_merges"] is True


@pytest.mark.parametrize(
    "more, summary, keys",
    [
        ({"op": "doc", "summary": "Read first."}, "Read first.", []),
        ({"op": "add", "kind": "fact", "section": "Deploy", "body": "Ships by tag."}, "", ["F1"]),
    ],
)
def test_a_repo_with_more_in_its_revision_gets_one_profile(team, more, summary, keys):
    data = team.owner.accept(ok(team.agent.propose("repo:api/profile", NEW_REPO, more))["id"])
    # the profile isn't there before the operation that makes it, so there is nothing it changed
    assert [op["before"] for op in data["operations"]] == [None, None]
    assert Doc.objects.count() == 1
    data = profile(team.agent).json()
    assert (data["summary"], [entry["key"] for entry in data["entries"]]) == (summary, keys)


def test_a_repo_serves_a_project(team):
    refused(team.agent.propose("repo:api/profile", {"op": "repo", "kind": "system"}), "at least one project")
    refused(team.agent.propose("repo:api/profile", {**ADD, "section": "Deploy"}), "create it first")


def test_a_repo_edit_keeps_the_projects_the_agent_cannot_see(team, workspace, project, create_user):
    hidden = make_project(workspace, create_user, "Hidden", "HI")
    repo = Repo.objects.create(workspace=workspace, name="api", kind="system")
    repo.projects.add(project, hidden)
    op = {"op": "repo", "add_projects": ["OT"], "remove_projects": ["EP"]}
    data = ok(team.agent.propose("repo:api/profile", op))
    assert data["operations"][0]["before"]["projects"] == ["EP"]
    assert "HI" not in json.dumps(data)
    refused(team.agent.propose("repo:api/profile", {"op": "repo", "add_projects": ["HI"]}), "no project 'HI'")
    team.owner.accept(data["id"])
    assert set(repo.projects.values_list("identifier", flat=True)) == {"HI", "OT"}


def test_a_revision_creates_a_feature_with_its_doc(team, workspace, project):
    repo = Repo.objects.create(workspace=workspace, name="api", kind="system")
    repo.projects.add(project)
    Feature.objects.create(project=project, slug="paths", name="Paths")
    op = {"op": "feature", "name": "Steps", "parent": "paths", "add_repos": [{"repo": "api", "folder": "src/steps/"}]}
    entry = {"op": "add", "kind": "fact", "section": "What it does", "body": "Orders the work."}
    team.owner.accept(ok(team.agent.propose("feature:EP/steps", op, entry))["id"])
    feature = Feature.objects.get(slug="steps")
    assert (feature.parent.slug, FeatureRepo.objects.get(feature=feature).folder) == ("paths", "src/steps")
    assert Entry.objects.get().address == "feature:EP/steps#F1"


def test_a_revision_links_the_features_an_item_changes(team, project, normal):
    for slug in ("steps", "paths"):
        Feature.objects.create(project=project, slug=slug, name=slug)
    FeatureChange.objects.create(issue=normal, feature=Feature.objects.get(slug="paths"))
    address = f"EP-{normal.sequence_id}/spec"
    op = {"op": "changes", "add": ["feature:EP/steps"], "remove": ["feature:EP/paths"]}
    data = ok(team.agent.propose(address, op), "applied")
    assert FeatureChange.objects.get().feature.slug == "steps"
    assert data["operations"][0]["before"] == {"changes": ["feature:EP/paths"]}
    assert Doc.objects.get().kind == "spec" and not Entry.objects.exists()
    assert team.agent.list(address=address) == [data["id"]]


def test_a_revision_creates_an_anchored_reference(team, project):
    op = {"op": "doc", "summary": "Words we use.", "anchor": {"project": "EP"}}
    entry = {"op": "add", "kind": "text", "section": "Content", "body": "x" * 900}
    ok(team.agent.propose("ref:terms", op, entry), "applied")
    doc = Doc.objects.get()
    assert (doc.project, doc.summary, doc.status) == (project, "Words we use.", "active")
    refused(team.agent.propose("ref:terms", {"op": "doc", "anchor": {"project": "OT"}}), "only a new reference")


def test_superseding_keeps_what_is_not_said(team, workspace, project, create_user):
    hidden = make_project(workspace, create_user, "Hidden", "HI")
    secret, api = (Repo.objects.create(workspace=workspace, name=name, kind="system") for name in ("secret", "api"))
    secret.projects.add(hidden)
    api.projects.add(project)
    first, second = charter(workspace, "One.", "Two.", floor=True)
    for repo in (secret, api):
        EntryWatch.objects.create(entry=first, repo=repo, path="src")
    data = ok(team.agent.propose("charter", {"op": "supersede", "keys": ["R1", "R2"], "body": "Both."}))
    assert data["operations"][0]["before"]["R1"]["watches"] == ["repo:api:src"]
    team.owner.accept(data["id"])
    merged = Entry.objects.get(body="Both.")
    assert (merged.address, merged.reason, merged.floor) == ("charter#R3", "Why.", True)
    assert set(merged.watches.values_list("repo__name", flat=True)) == {"secret", "api"}
    for old in (first, second):
        old.refresh_from_db()
        assert (old.status, old.superseded_by) == ("superseded", merged)
    edit = {"op": "edit", "key": "R3", "watches": ["repo:api:docs"]}
    team.owner.accept(ok(team.agent.propose("charter", edit))["id"])
    assert set(merged.watches.values_list("repo__name", "path")) == {("secret", "src"), ("api", "docs")}


def test_a_statement_changes_only_by_superseding(team, workspace):
    charter(workspace, "One.")
    refused(team.agent.propose("charter", {"op": "edit", "key": "R1", "body": "Uno."}), "supersede it")
    team.owner.accept(ok(team.agent.propose("charter", {"op": "edit", "key": "R1", "reason": "Better."}))["id"])
    assert Entry.objects.get().reason == "Better."


def test_an_entry_that_overrides_a_later_floor_can_be_retired(team, workspace, project):
    (rule,) = charter(workspace, "One.")
    doc = Doc.objects.create(workspace=workspace, kind="project_profile", project=project)
    Entry.objects.create(doc=doc, kind="rule", section="Board rules", body="Not one.", reason="Why.", overrides=rule)
    rule.floor = True
    rule.save()
    team.owner.accept(ok(team.agent.propose("project:EP/profile", {"op": "retire", "key": "R1"}))["id"])
    assert Entry.objects.get(doc=doc).status == "retired"


@pytest.mark.django_db(transaction=True)
def test_two_accepts_at_once_apply_once(team):
    pk = ok(team.agent.propose("charter", ADD))["id"]
    assert sorted(run_in_threads(2, lambda: team.owner.decide(pk).status_code)) == [200, 409]
    assert Entry.objects.count() == 1


# who may propose, decide and read


def test_only_the_owner_decides(team, workspace, project, other_project):
    pk = ok(team.agent.propose("charter", ADD))["id"]
    lead = member(workspace, "lead", [project, other_project], role=20, workspace_role=20)
    Project.objects.filter(pk=project.pk).update(project_lead=lead)
    for caller in (team.agent, team.pilot, team.wingman, team.tower, Caller(workspace, lead, team.route)):
        for decision in ("accept", "reject"):
            refused(caller.decide(pk, decision, note="Mine."), "only an owner", 403)
    assert Revision.objects.get().status == "proposed"


def test_a_guest_or_an_outsider_cannot_propose(team, workspace, project):
    Project.objects.filter(pk=project.pk).update(guest_view_all_features=True)  # so a guest reads its docs
    guest = Caller(workspace, member(workspace, "guest", [project], role=5), team.route)
    outsider = Caller(workspace, member(workspace, "outsider", workspace_role=20), team.route)
    for caller in (guest, outsider):
        refused(caller.propose("charter", ADD), "only a member of a project")
    in_other = Caller(workspace, member(workspace, "mixed", [project], role=5), team.route)
    ProjectMember.objects.create(
        project=Project.objects.get(identifier="OT"), member=in_other.user, role=15, is_active=True
    )
    refused(in_other.propose("project:EP/profile", {**ADD, "section": "Board rules"}), "no such project")


def test_a_revision_is_read_by_those_who_read_its_target(team, workspace, project, other_project, normal):
    Project.objects.filter(pk=project.pk).update(guest_view_all_features=False)
    repo = {"op": "repo", "kind": "system", "add_projects": ["EP"]}
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    normal.state = State.objects.create(name="Doing", project=project, workspace=workspace, group="started")
    normal.save()  # its spec is no longer free to change
    made = {
        "charter": ok(team.agent.propose("charter", ADD))["id"],
        "repo": ok(team.agent.propose("repo:api/profile", repo))["id"],
        "spec": ok(team.agent.propose(f"EP-{normal.sequence_id}/spec", goal))["id"],
        "feature": ok(team.agent.propose("feature:EP/steps", {"op": "feature", "name": "Steps"}))["id"],
    }
    readers = {
        member(workspace, "other", [other_project]): {"charter"},
        member(workspace, "insider", [project]): set(made),
        member(workspace, "guest", [project], role=5): {"charter"},
    }

    def check():
        for user, seen in readers.items():
            caller = Caller(workspace, user, team.route)
            assert set(caller.list()) == {made[name] for name in seen}
            for name, pk in made.items():
                assert caller.get(pk).status_code == (200 if name in seen else 404)
                assert caller.decide(pk).status_code in ((403,) if name in seen else (403, 404))

    check()
    for pk in made.values():
        team.owner.accept(pk)
    check()


def test_names_the_reader_cannot_open_are_left_out(team, workspace, project, other_project, normal, say):
    comment = say(team.agent, normal, "The secret plan needs a rule.")
    secret = Repo.objects.create(workspace=workspace, name="secret", kind="system")
    secret.projects.add(project)
    op = {**ADD, "watches": ["repo:secret:src"]}
    cause = {"comment": str(comment.pk), "quote": "secret plan needs"}
    pk = ok(team.agent.propose("charter", op, cause=cause))["id"]
    assert team.owner.get(pk).json()["cause"]["quote"] == "secret plan needs"
    outsider = Caller(workspace, member(workspace, "other", [other_project]), team.route)
    data = outsider.get(pk).json()
    assert data["cause"] is None and data["operations"][0]["watches"] == []
    assert "secret" not in json.dumps(data)


# challenges


def test_a_challenge_names_its_rule_and_its_alternative(team, workspace):
    (rule, gone) = charter(workspace, "One.", "Two.")
    gone.status = "retired"
    gone.save()
    op = {"op": "supersede", "keys": ["R1"], "body": "Uno."}
    full = {"rule": "charter#R1", "why": "It blocks.", "alternative": "Uno.", "improves": "Speed."}
    for name in full:
        refused(team.agent.propose("charter", op, challenge={**full, name: " "}), name)
        refused(team.agent.propose("charter", op, challenge={k: v for k, v in full.items() if k != name}), name)
    for address in ("charter", "charter#R2", "charter#R9"):
        refused(team.agent.propose("charter", op, challenge={**full, "rule": address}), "not an active rule")
    data = ok(team.agent.propose("charter", op, challenge=full))
    plain = ok(team.agent.propose("charter", ADD))
    assert data["challenge"] == full
    assert team.agent.list(challenge="true") == [data["id"]]
    assert team.agent.list(challenge="false") == [plain["id"]]
    assert team.owner.accept(data["id"])["challenge"]["rule"] == "charter#R1"


# the lists


def test_history_by_address(team):
    first = team.owner.accept(ok(team.agent.propose("charter", ADD))["id"])["id"]
    second = team.owner.accept(ok(team.agent.propose("charter", ADD))["id"])["id"]
    change = ok(team.agent.propose("charter", {"op": "supersede", "keys": ["R1"], "body": "New."}))["id"]
    ok(team.agent.propose("project:EP/profile", {**ADD, "section": "Board rules"}))
    assert team.agent.list(address="charter") == [change, second, first]
    assert team.agent.list(address="charter#R1") == [change, first]
    assert team.agent.list(address="charter#R2") == [second]
    team.owner.accept(change)
    assert team.agent.list(address="charter#R3") == [change]
    for address in ("charter#R9", "project:EP/product"):
        assert team.agent.client.get(team.agent.base, {"address": address}).status_code == 404


def test_the_list_by_time_window_holds_what_was_proposed_or_decided_in_it(team):
    old, accepted, new = (ok(team.agent.propose("charter", ADD))["id"] for _ in range(3))
    now = timezone.now()
    Revision.objects.filter(pk__in=[old, accepted]).update(created_at=now - timedelta(days=30))
    team.owner.accept(accepted)
    week = (now - timedelta(days=7)).isoformat()
    assert set(team.agent.list(since=week)) == {accepted, new}
    assert set(team.agent.list(until=week)) == {old, accepted}
    assert team.agent.list(since=week, status="applied") == [accepted]
    assert team.agent.list(since=(now + timedelta(days=1)).isoformat()) == []


@pytest.mark.parametrize(
    "query", [{"since": "soon"}, {"status": "open"}, {"challenge": "yes"}, {"address": "x"}, {"address": "a\x00"}]
)
def test_a_bad_filter_is_refused(team, query):
    assert team.agent.client.get(team.agent.base, query).status_code == 400


# whose word applies


def caused(comment, quote="always say why"):
    return {"comment": str(comment.pk), "quote": quote}


def test_the_owners_comment_applies_at_once(team, normal, say):
    comment = say(team.owner, normal, "", html="<p>From now on, <b>always</b> say\n why &amp; how.</p>")
    data = ok(team.agent.propose("charter", ADD, cause=caused(comment, "Always say why & how")), "applied")
    entry = Entry.objects.get()
    assert data["decided_by"] == str(team.owner.user.id) and data["proposed_by"] == str(team.agent.user.id)
    assert data["cause"]["item"] == f"EP-{normal.sequence_id}"
    assert (entry.from_comment, entry.from_issue) == (comment, normal)


def test_the_owners_own_proposal_applies_at_once(team):
    data = ok(team.owner.propose("charter", ADD), "applied")
    assert data["decided_by"] == str(team.owner.user.id) and Entry.objects.count() == 1


def test_an_agents_comment_waits(team, normal, say):
    for caller in (team.agent, team.pilot, team.wingman, team.tower):
        comment = say(caller, normal, "We should always say why here.")
        ok(team.agent.propose("charter", ADD, cause=caused(comment)))
    assert not Entry.objects.exists()


def test_an_agent_cannot_name_a_comment_its_change_did_not_come_from(
    team, workspace, project, other_project, normal, create_user, say
):
    hidden = make_project(workspace, create_user, "Hidden", "HI")
    ProjectMember.objects.create(project=hidden, member=team.owner.user, role=15, is_active=True)
    words = "You must always say why."
    elsewhere = say(team.owner, make_issue(other_project, "Elsewhere"), words)
    unseen = say(team.owner, make_issue(hidden, "Unseen"), words)
    sibling = say(team.owner, make_issue(project, "Sibling"), words)
    here = say(team.owner, normal, words)
    board = {**ADD, "section": "Board rules"}
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    spec = f"EP-{normal.sequence_id}/spec"
    refused(team.agent.propose("project:EP/profile", board, cause=caused(elsewhere)), "doesn't govern OT-")
    refused(team.agent.propose(spec, goal, cause=caused(sibling)), "doesn't govern EP-")
    refused(team.agent.propose("charter", ADD, cause=caused(unseen)), "that you can read")
    refused(team.agent.propose("charter", ADD, cause=caused(here, "never say why")), "doesn't hold those words")
    refused(team.agent.propose("charter", ADD, cause=caused(here, "why")), "at least 3 words")
    refused(team.agent.propose("charter", ADD, cause={"comment": str(here.pk)}), "needs a quote")
    refused(team.agent.propose("charter", ADD, cause=caused(SimpleNamespace(pk=uuid.uuid4()))), "that you can read")
    # widening the doc's reach in the same revision doesn't make it govern the item
    repo = Repo.objects.create(workspace=workspace, name="api", kind="system")
    repo.projects.add(project)
    widen = {"op": "repo", "add_projects": ["OT"]}
    refused(team.agent.propose("repo:api/profile", widen, cause=caused(elsewhere)), "doesn't govern OT-")
    assert not Entry.objects.exists() and not Revision.objects.exists()


def test_a_spec_takes_its_words_from_its_item_and_those_above(team, project, normal, say):
    child = make_issue(project, "Child", parent=normal)
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    above, below = say(team.owner, normal, "always say why"), say(team.owner, child, "always say why")
    ok(team.agent.propose(f"EP-{child.sequence_id}/spec", goal, cause=caused(above)), "applied")
    refused(team.agent.propose(f"EP-{normal.sequence_id}/spec", goal, cause=caused(below)), "doesn't govern")


def test_what_the_owner_only_quoted_is_not_their_word(team, normal, say):
    html = "<blockquote><blockquote><p>x</p></blockquote><p>Never say why.</p></blockquote><p>No, do say why.</p>"
    comment = say(team.owner, normal, "", html=html)
    refused(team.agent.propose("charter", ADD, cause=caused(comment, "Never say why")), "doesn't hold those words")
    ok(team.agent.propose("charter", ADD, cause=caused(comment, "No, do say why.")), "applied")


def comment_url(caller, comment, session=False):
    root = "/api/" if session else caller.root
    kind = "work-items" if "/v1/" in root else "issues"
    place = f"projects/{comment.project_id}/{kind}/{comment.issue_id}/comments/{comment.pk}/"
    return f"{root}workspaces/{caller.slug}/{place}"


def test_a_comment_posted_in_the_owners_name_waits(team, normal, say):
    forged = say(team.agent, normal, "You must always say why.", created_by=str(team.owner.user.id))
    ok(team.agent.propose("charter", ADD, cause=caused(forged)))


def test_a_comment_given_to_the_owner_or_edited_by_an_agent_waits(team, workspace, project, normal, say):
    # a project admin may edit any comment in the web app; v1 lets any member
    ProjectMember.objects.filter(member=team.agent.user).update(role=20)
    session = APIClient()
    session.force_authenticate(user=team.agent.user)
    given = say(team.agent, normal, "You must always say why.")
    response = session.patch(comment_url(team.agent, given, True), {"actor": str(team.owner.user.id)}, format="json")
    assert response.status_code == 200
    edited = say(team.owner, normal, "You must never say it.")
    body = {"comment_html": "<p>You must always say why.</p>"}
    assert team.agent.client.patch(comment_url(team.agent, edited), body, format="json").status_code == 200
    for comment in (given, edited):
        ok(team.agent.propose("charter", ADD, cause=caused(comment)))
    assert not Entry.objects.exists()


# step notes


@pytest.fixture
def path(team, normal):
    """Steps on `normal`, changed over v1 or the web app's route as any client would."""

    def step(actor, title="Ask", **fields):
        return WorkItemStep.objects.create(
            issue=normal, project=normal.project, workspace=normal.workspace, title=title, actor=actor.user, **fields
        )

    def change(caller, step, **fields):
        kind = "work-items" if "/v1/" in caller.root else "issues"
        url = f"{caller.root}workspaces/{caller.slug}/projects/{normal.project_id}/{kind}/{normal.pk}/steps/{step.pk}/"
        response = caller.client.patch(url, fields, format="json")
        assert response.status_code == 200, response.content

    return SimpleNamespace(step=step, change=change)


def noted(step):
    return {"step": str(step.pk), "quote": "always say why"}


def test_the_owners_step_note_applies_at_once(team, path):
    step = path.step(team.owner)
    path.change(team.owner, step, status="done", note="Yes, always say why.")
    ok(team.agent.propose("charter", ADD, cause=noted(step)), "applied")
    assert Entry.objects.get().from_step == step


def test_an_agents_note_on_a_step_the_owner_finished_waits(team, path):
    step = path.step(team.agent)
    path.change(team.agent, step, note="We always say why.")
    path.change(team.owner, step, title="Asked")
    step.refresh_from_db()
    assert step.updated_by_id == team.owner.user.id
    ok(team.agent.propose("charter", ADD, cause=noted(step)))
    assert not Entry.objects.exists()


def test_a_note_with_no_record_of_its_writer_waits(team, path):
    step = path.step(team.owner, note="We always say why.")
    ok(team.agent.propose("charter", ADD, cause=noted(step)))


def test_the_words_a_wait_wrote_wait(team, path, normal):
    """A wait writes its note, and the comment that posts it, under the account whose change ended the wait."""
    step = path.step(team.owner, detail="on done: comment")
    data = {"status": "done", "note": "We always say why."}
    write_step(normal, step, data, team.owner.user.id, "wait:children")
    comment = IssueComment.objects.get(issue=normal)
    assert comment.actor == team.owner.user and "always say why" in comment.comment_html
    for cause in (noted(step), caused(comment)):
        ok(team.agent.propose("charter", ADD, cause=cause))
    assert not Entry.objects.exists()


def test_the_comment_an_owners_button_posts_is_their_word(team, path, normal):
    step = path.step(team.owner, detail="on done: comment")
    path.change(team.owner, step, status="done", note="Yes, always say why.")
    ok(team.agent.propose("charter", ADD, cause=caused(IssueComment.objects.get(issue=normal))), "applied")


# identities


BROKEN = {
    "missing": None,
    "not json": "{",
    "not an object": "[]",
    "no owners": json.dumps({"tower": None}),
    "empty owners": json.dumps({"owners": []}),
    "owners not a list": json.dumps({"owners": "x"}),
    "a bad id": json.dumps({"owners": ["me"]}),
    "a number": json.dumps({"owners": [7]}),
}


def nobody_is_trusted(team, comment):
    waiting = ok(team.agent.propose("charter", ADD, cause=caused(comment)))["id"]
    ok(team.owner.propose("charter", ADD))
    for decision in ("accept", "reject"):
        refused(team.owner.decide(waiting, decision, note="Mine."), "nothing can be decided", 503)
    assert not Entry.objects.exists()


@pytest.mark.parametrize("name", BROKEN)
def test_nothing_applies_when_the_config_cannot_be_read(team, normal, say, name):
    comment = say(team.owner, normal, "You must always say why.")
    if BROKEN[name] is None:
        team.path.unlink()
    else:
        team.configure(BROKEN[name])
    nobody_is_trusted(team, comment)


def test_nothing_applies_when_no_config_is_set(team, normal, say):
    comment = say(team.owner, normal, "You must always say why.")
    team.env.delenv("SQUADRON_STEP_EFFECTS")
    nobody_is_trusted(team, comment)


@pytest.mark.parametrize("name", ["tower", "pilot", "wingman"])
def test_nothing_applies_when_an_owner_is_also_an_agent(team, normal, say, name):
    comment = say(team.owner, normal, "You must always say why.")
    team.configure(owners=[str(team.owner.user.id), str(getattr(team, name).user.id)])
    nobody_is_trusted(team, comment)


def test_the_config_names_tower(team):
    assert identities.tower() == str(team.tower.user.id)
    team.configure(tower=None)
    assert identities.tower() is None and identities.is_owner(team.owner.user.id)


# the feed


def feed(team, user, **query):
    client = Caller(team.workspace, user, "v1").client
    since = (timezone.now() - timedelta(minutes=5)).isoformat()
    url = f"/api/v1/workspaces/{team.workspace.slug}/activities/"
    response = client.get(url, {"since": since, "field": "knowledge", **query})
    assert response.status_code == 200, response.content
    return response.json()["results"]


def test_a_charter_change_shows_in_each_projects_feed(team, workspace, project, other_project):
    pk = ok(team.agent.propose("charter", ADD))["id"]
    assert not rows()
    team.owner.accept(pk)
    assert [(row.project, row.issue_id, row.actor_id) for row in rows()] == [
        (project, None, team.owner.user.id),
        (other_project, None, team.owner.user.id),
    ]
    for each in (project, other_project):
        (row,) = feed(team, member(workspace, f"in-{each.identifier}", [each]))
        assert str(row["project"]) == str(each.pk) and row["issue_identifier"] is None
        assert row["new_identifier"] == pk
        value = json.loads(row["new_value"])
        assert value == {"revision": pk, "address": "charter", "entries": ["charter#R1"]}
        assert row["provenance"]["channel"] == ("api" if team.route == "v1" else "app")


def test_a_specs_row_is_on_its_item(team, normal):
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    ok(team.owner.propose(f"EP-{normal.sequence_id}/spec", goal), "applied")
    (row,) = rows()
    assert (row.issue_id, row.project_id) == (normal.pk, normal.project_id)


def test_a_repos_row_goes_to_the_projects_it_serves(team, workspace, project, other_project, create_user):
    make_project(workspace, create_user, "Third", "TH")
    op = {"op": "repo", "kind": "system", "add_projects": ["EP", "OT"]}
    ok(team.owner.propose("repo:api/profile", op), "applied")
    assert [row.project for row in rows()] == [project, other_project]
    IssueActivity.objects.filter(field="knowledge").delete()
    group = Group.objects.create(workspace=workspace, name="sdks", kind="repo")
    Repo.objects.update(group=group)
    ok(team.owner.propose("group:sdks/profile", {**ADD, "section": "Deploy"}), "applied")
    assert [row.project for row in rows()] == [project, other_project]


def test_an_archived_project_gets_no_row(team, other_project):
    Project.objects.filter(pk=other_project.pk).update(archived_at=timezone.now())
    ok(team.owner.propose("charter", ADD), "applied")
    assert [row.project.identifier for row in rows()] == ["EP"]


# leaving some lines out


def test_an_accept_can_leave_lines_out_and_they_go_back_with_a_note(team):  # noqa: F811
    keep, drop = {**ADD, "body": "Say why."}, {**ADD, "body": "Say it twice."}
    pk = ok(team.agent.propose("charter", keep, drop, {**ADD, "body": "Say how."}))["id"]
    response = team.owner.decide(pk, leave_out=[1], note="Not twice.")
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["status"] == "applied" and [op["body"] for op in data["operations"]] == ["Say why.", "Say how."]
    bodies = set(Entry.objects.filter(doc__kind="charter").values_list("body", flat=True))
    assert bodies == {"Say why.", "Say how."}
    back = Revision.objects.exclude(pk=pk).get()
    assert (back.status, back.note, back.created_by_id, back.decided_by_id) == (
        "rejected",
        "Not twice.",
        team.agent.user.id,
        team.owner.user.id,
    )
    assert [op["body"] for op in back.operations] == ["Say it twice."] and back.reason == "Because."
    assert str(back.pk) in team.agent.list(status="rejected")


@pytest.mark.parametrize(
    "more, text",
    [
        ({"leave_out": [1]}, "needs a note"),
        ({"leave_out": [1], "note": "  "}, "needs a note"),
        ({"leave_out": [5], "note": "No."}, "doesn't have"),
        ({"leave_out": [0, 1], "note": "No."}, "reject it instead"),
        ({"leave_out": [1, 1], "note": "No."}, "twice"),
        ({"leave_out": "1", "note": "No."}, "list of operation indexes"),
        ({"leave_out": [True], "note": "No."}, "list of operation indexes"),
    ],
)
def test_a_bad_leave_out_changes_nothing(team, more, text):  # noqa: F811
    pk = ok(team.agent.propose("charter", ADD, {**ADD, "body": "Say how."}))["id"]
    refused(team.owner.decide(pk, **more), text)
    assert Revision.objects.get().status == "proposed" and not Entry.objects.exists()


def test_lines_that_cant_apply_alone_leave_it_whole(team, workspace):  # noqa: F811
    (old,) = charter(workspace, "Old rule.")
    swap = {"op": "supersede", "keys": [old.key], "body": "New rule."}
    pk = ok(team.agent.propose("charter", swap, ADD))["id"]
    old.reason = "Changed since."
    old.save()
    response = team.owner.decide(pk, leave_out=[1], note="Only the swap.")
    assert response.status_code == 409, response.content
    row = Revision.objects.get()
    assert (row.status, len(row.operations)) == ("proposed", 2)
