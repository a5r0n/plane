# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Reading knowledge over v1 and the web app's routes, and who may read what."""

import pytest
from rest_framework.test import APIClient

from plane.db.models import APIToken, IssueComment, ProjectMember, User, Workspace, WorkspaceMember
from plane.ext.knowledge.models import Doc, Entry, EntryWatch, Feature, FeatureRepo, Group, GroupProject, Repo
from plane.ext.tests.conftest import make_issue

pytestmark = pytest.mark.django_db


@pytest.fixture(params=["v1", "session"])
def as_user(request, workspace):
    """A client for a user on each of the two routes; get("docs", address=...) reads."""

    class Client:
        def __init__(self, user):
            self.client = APIClient()
            if request.param == "v1":
                token = APIToken.objects.create(user=user, workspace=workspace, label="t")
                self.client.credentials(HTTP_X_API_KEY=token.token)
            else:
                self.client.force_authenticate(user=user)
            self.base = f"/api/{'v1/' if request.param == 'v1' else ''}workspaces/{workspace.slug}/knowledge/"

        def get(self, route, **query):
            return self.client.get(f"{self.base}{route}/", query)

        def found(self, **query):
            response = self.get("entries", **query)
            assert response.status_code == 200, response.content
            return {row["address"] for row in response.json()["results"]}

    return Client


def member(workspace, name, projects=(), role=15, workspace_role=15):
    user = User.objects.create(email=f"{name}@plane.so", username=name)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=workspace_role, is_active=True)
    for project in projects:
        ProjectMember.objects.create(project=project, member=user, role=role, is_active=True)
    return user


def entry(doc, body="needle", kind="rule", reason="Because.", **fields):
    return Entry.objects.create(
        doc=doc, kind=kind, body=body, reason=reason, section=Doc.SECTIONS[doc.kind][0], **fields
    )


@pytest.fixture
def base(workspace, project, other_project, normal, create_user):
    """One doc of every form. `shared` serves both projects; the rest hangs off `project` alone."""
    project.guest_view_all_features = False
    project.save()

    class Base:
        repos = Group.objects.create(workspace=workspace, name="sdks", kind="repo")
        projects = Group.objects.create(workspace=workspace, name="bots", kind="project")
        repo = Repo.objects.create(
            workspace=workspace, name="api", github="acme/api", default_branch="main", group=repos
        )
        shared = Repo.objects.create(workspace=workspace, name="shared", kind="system")
        orphan = Repo.objects.create(workspace=workspace, name="orphan", kind="system")
        feature = Feature.objects.create(project=project, slug="steps", name="Steps", status="live")

    Base.repo.projects.add(project)
    Base.shared.projects.add(project, other_project)
    GroupProject.objects.create(project=project, group=Base.projects)
    FeatureRepo.objects.create(feature=Base.feature, repo=Base.repo, folder="src/steps")
    docs = [
        ("charter", {}),
        ("product", {"project": project}),
        ("project_profile", {"project": project}),
        ("project_profile", {"group": Base.projects}),
        ("repo_profile", {"repo": Base.repo}),
        ("repo_profile", {"repo": Base.shared}),
        ("repo_profile", {"repo": Base.orphan}),
        ("repo_profile", {"group": Base.repos}),
        ("feature", {"feature": Base.feature}),
        ("design", {"issue": normal}),
        ("spec", {"issue": normal}),
        ("reference", {"slug": "glossary"}),
        ("reference", {"slug": "terms", "project": project}),
    ]
    Base.docs = {}
    for kind, fields in docs:
        doc = Doc.objects.create(workspace=workspace, kind=kind, summary="When", **fields)
        entry(doc)
        Base.docs[str(doc.address)] = doc
    return Base


WORKSPACE_WIDE = {"charter", "ref:glossary"}


def readable(client, docs):
    """The doc addresses a caller gets, checked to agree across all the reads."""
    got = set()
    for address in docs:
        response, one = client.get("docs", address=address), client.get("entries", address=f"{address}#R1")
        assert response.status_code == one.status_code
        if response.status_code == 200:
            got.add(address)
        else:
            assert response.status_code == 404 and response.json() == {"error": "Doc not found"}
            assert one.json() == {"error": "Entry not found"}
    assert client.found(search="needle") == {f"{address}#R1" for address in got}
    return got


def test_a_member_reads_every_doc_of_their_project(as_user, base, create_user):
    everything = set(base.docs) - {"repo:orphan/profile"}
    assert readable(as_user(create_user), base.docs) == everything


def test_another_projects_member_reads_only_what_reaches_it(as_user, base, workspace, other_project):
    outsider = member(workspace, "outsider", [other_project])
    assert readable(as_user(outsider), base.docs) == WORKSPACE_WIDE | {"repo:shared/profile"}


def test_a_workspace_admin_outside_the_project_reads_nothing_of_it(as_user, base, workspace):
    admin = member(workspace, "admin", workspace_role=20)
    assert readable(as_user(admin), base.docs) == WORKSPACE_WIDE


def test_leaving_the_project_ends_the_reads(as_user, base, create_user, project):
    ProjectMember.objects.filter(project=project, member=create_user).update(is_active=False)
    assert "feature:EP/steps" not in readable(as_user(create_user), base.docs)


def test_a_limited_guest_reads_only_their_own_items(as_user, base, workspace, project):
    guest = member(workspace, "guest", [project], role=5, workspace_role=5)
    mine = make_issue(project, "Mine")
    type(mine).objects.filter(pk=mine.pk).update(created_by=guest)
    doc = Doc.objects.create(workspace=workspace, kind="spec", issue=mine)
    entry(doc)
    docs = {**base.docs, str(doc.address): doc}
    assert readable(as_user(guest), docs) == WORKSPACE_WIDE | {str(doc.address)}
    project.guest_view_all_features = True
    project.save()
    assert readable(as_user(guest), docs) == set(docs) - {"repo:orphan/profile"}


def test_someone_outside_the_workspace_is_refused(as_user, base):
    stranger = User.objects.create(email="stranger@plane.so", username="stranger")
    client = as_user(stranger)
    assert client.get("docs", address="charter").status_code in (401, 403)
    assert client.get("entries", search="needle").status_code in (401, 403)


def test_no_login_is_refused(as_user, base, create_user):
    client = as_user(create_user)
    client.client = APIClient()
    assert client.get("docs", address="charter").status_code in (401, 403)


def test_a_deleted_items_docs_are_gone_and_an_archived_ones_stay(as_user, base, normal, create_user):
    client, address = as_user(create_user), f"EP-{normal.sequence_id}/spec"
    type(normal).objects.filter(pk=normal.pk).update(archived_at="2026-01-01")
    assert client.get("docs", address=address).status_code == 200
    type(normal).objects.filter(pk=normal.pk).update(deleted_at="2026-01-01T00:00:00Z")
    assert client.get("docs", address=address).status_code == 404


def test_another_workspaces_knowledge_stays_there(as_user, base, create_user):
    other = Workspace.objects.create(name="Else", slug="else", owner=create_user)
    WorkspaceMember.objects.create(workspace=other, member=create_user, role=20)
    client = as_user(create_user)
    client.base = client.base.replace(f"/{base.repo.workspace.slug}/", "/else/")
    assert readable(client, base.docs) == set()


# what a read holds


def test_a_doc_shows_its_anchor_and_active_entries_in_order(as_user, base, create_user):
    doc = base.docs["feature:EP/steps"]
    first = entry(doc, body="first", sort_order=1)
    entry(doc, body="old", status="superseded", superseded_by=first)
    data = as_user(create_user).get("docs", address="feature:EP/steps").json()
    assert (data["kind"], data["summary"], data["status"], data["baseline"]) == ("feature", "When", "active", None)
    assert "Failure modes" in data["sections"]
    assert [row["body"] for row in data["entries"]] == ["first", "needle"]
    anchor = data["anchor"]
    assert (anchor["type"], anchor["status"], anchor["parent"]) == ("feature", "live", None)
    assert anchor["repos"] == [{"repo": "api", "folder": "src/steps"}]


def test_repo_and_group_anchors(as_user, base, create_user):
    client = as_user(create_user)
    repo = client.get("docs", address="repo:api/profile").json()
    assert repo["budget"] == 40
    assert (repo["anchor"]["label"], repo["anchor"]["group"], repo["anchor"]["projects"]) == (
        "repo:api",
        "sdks",
        ["EP"],
    )
    assert (repo["anchor"]["kind"], repo["anchor"]["owner_merges"]) == ("code", False)
    assert client.get("docs", address="group:sdks/profile").json()["anchor"]["repos"] == ["api"]
    assert client.get("docs", address="group:bots/profile").json()["anchor"]["projects"] == ["EP"]


def test_what_a_reader_cant_open_is_not_named(as_user, base, workspace, project, other_project, normal, create_user):
    """A shared doc that points into a project the reader isn't in."""
    shared = base.docs["repo:shared/profile"]
    hidden = entry(base.docs["project:EP/profile"])
    comment = IssueComment.objects.create(
        issue=normal, project=project, workspace=workspace, actor=create_user, comment_html="<p>x</p>"
    )
    row = entry(shared, body="points", from_comment=comment, superseded_by=hidden)
    EntryWatch.objects.create(entry=row, repo=base.repo, path="src")
    base.shared.group = base.repos
    base.shared.save()

    def read(user):
        client = as_user(user)
        data = client.get("entries", address="repo:shared/profile#R2").json()
        anchor = client.get("docs", address="repo:shared/profile").json()["anchor"]
        group = client.get("docs", address="group:sdks/profile").json()["anchor"]["repos"]
        return data["superseded_by"], data["from"], data["watches"], anchor["projects"], group

    item = f"EP-{normal.sequence_id}"
    assert read(create_user) == (
        "project:EP/profile#R2",
        {"item": item, "comment": str(comment.pk), "step": None, "source": ""},
        ["repo:api:src"],
        ["EP", "OT"],
        ["api", "shared"],
    )
    nothing = {"item": None, "comment": None, "step": None, "source": ""}
    assert read(member(workspace, "outsider", [other_project])) == (None, nothing, [], ["OT"], ["shared"])


def test_a_superseded_entry_stays_readable_and_out_of_lists(as_user, base, create_user):
    doc = base.docs["charter"]
    new = entry(doc, body="needle, new")
    Entry.objects.filter(doc=doc, key="R1").update(status="superseded", superseded_by=new)
    client = as_user(create_user)
    old = client.get("entries", address="charter#R1").json()
    assert (old["body"], old["status"], old["superseded_by"]) == ("needle", "superseded", "charter#R2")
    found = client.found(search="needle")
    assert "charter#R2" in found and "charter#R1" not in found


def test_a_source_says_how_it_can_be_read(as_user, base, create_user):
    entry(base.docs["charter"], kind="source", reason="", target="https://docs.test", readable=True, required=True)
    data = as_user(create_user).get("entries", address="charter#S1").json()
    assert data["source"] == {
        "target": "https://docs.test",
        "readable": True,
        "required": True,
        "public_docs": False,
    }


def test_search_reads_bodies_and_reasons_and_takes_text_literally(as_user, base, create_user):
    doc = base.docs["charter"]
    entry(doc, body="Deploy at 100%", reason="Half is worse")
    client = as_user(create_user)
    assert client.found(search="DEPLOY AT") == client.found(search="half is") == {"charter#R2"}
    assert client.found(search="100%") == {"charter#R2"}
    assert client.found(search="%") == {"charter#R2"}


def test_search_pages(as_user, base, create_user):
    client = as_user(create_user)
    total, seen, cursor = len(base.docs) - 1, [], "5:0:0"
    while True:
        body = client.get("entries", search="needle", per_page=5, cursor=cursor).json()
        assert body["total_count"] == total
        seen += [row["address"] for row in body["results"]]
        if not body["next_page_results"]:
            break
        cursor = body["next_cursor"]
    assert len(seen) == len(set(seen)) == total


def test_watching_a_path(as_user, base, create_user):
    charter, client = base.docs["charter"], as_user(create_user)
    for number, (repo, path) in enumerate(
        [(base.repo, "src/steps/"), (base.repo, "src/steps/a.py"), (base.shared, "src/steps"), (base.orphan, "src")], 2
    ):
        row = entry(charter, body=path)
        assert row.key == f"R{number}"
        EntryWatch.objects.create(entry=row, repo=repo, path=path)

    def watching(*paths):
        return {address.split("#")[1] for address in client.found(watches=list(paths))}

    assert watching("repo:api:src/steps/a.py") == {"R2", "R3"}
    assert watching("repo:api:src/steps/b/c.py") == {"R2"}
    assert watching("repo:api:src/steps") == {"R2"}
    assert watching("repo:api:src/steps2/a.py") == watching("repo:api:src") == set()
    assert watching("repo:shared:src/steps/a.py", "repo:api:src/steps/b.py") == {"R2", "R4"}
    assert watching("repo:orphan:src/a.py") == watching("repo:nope:src/a.py") == set()
    Entry.objects.filter(doc=charter, key="R2").update(status="retired")
    assert watching("repo:api:src/steps/a.py") == {"R3"}


def test_watches_show_only_entries_the_caller_can_read(
    as_user, base, workspace, project, other_project, normal, create_user
):
    """Every doc watches one path of the repo both projects share."""
    for doc in base.docs.values():
        EntryWatch.objects.create(entry=doc.entries.get(key="R1"), repo=base.shared, path="src")
    guest = member(workspace, "guest", [project], role=5, workspace_role=5)

    def watching(user):
        return {address.split("#")[0] for address in as_user(user).found(watches="repo:shared:src/a.py")}

    assert watching(create_user) == set(base.docs) - {"repo:orphan/profile"}
    assert watching(member(workspace, "outsider", [other_project])) == WORKSPACE_WIDE | {"repo:shared/profile"}
    assert watching(guest) == watching(member(workspace, "admin", workspace_role=20)) == set()


def test_an_archived_projects_docs_stay_readable(as_user, base, project, create_user):
    type(project).objects.filter(pk=project.pk).update(archived_at="2026-01-01T00:00:00Z")
    assert as_user(create_user).get("docs", address="project:EP/profile").status_code == 200


@pytest.mark.parametrize(
    "route,query",
    [
        ("docs", {}),
        ("docs", {"address": "nope"}),
        ("docs", {"address": "charter#R1"}),
        ("docs", {"address": "repo:api:README.md"}),
        ("entries", {}),
        ("entries", {"address": "charter"}),
        ("entries", {"address": "charter#nope"}),
        ("entries", {"search": "a", "watches": "repo:api:a"}),
        ("entries", {"search": "a\x00"}),
        ("entries", {"watches": "src/a.py"}),
        ("entries", {"watches": "repo:api:a.md#Heading"}),
        ("entries", {"watches": "repo:api:../a"}),
    ],
)
def test_a_bad_question_says_what_is_wrong(as_user, base, create_user, route, query):
    response = as_user(create_user).get(route, **query)
    assert response.status_code == 400
    assert response.json()["error"]


def test_a_number_no_item_can_have_is_not_found(as_user, base, create_user):
    assert as_user(create_user).get("docs", address=f"EP-{'9' * 30}/spec").status_code == 404


def test_reads_only(as_user, base, create_user):
    client = as_user(create_user)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client.client, method)(f"{client.base}docs/", {}, format="json").status_code == 405


def test_the_number_of_queries_does_not_grow_with_entries(as_user, base, create_user, django_assert_max_num_queries):
    client = as_user(create_user)
    for number in range(30):
        row = entry(base.docs["charter"], body=f"many {number}")
        EntryWatch.objects.create(entry=row, repo=base.repo, path=f"src/{number}")
    with django_assert_max_num_queries(20):
        assert client.get("docs", address="charter").status_code == 200
