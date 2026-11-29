# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import uuid
from unittest import mock

import pytest
from django.urls import resolve
from rest_framework import status

from plane.db.models import IssueActivity, ProjectMember, State, User, WorkspaceMember
from plane.ext.effects import config
from plane.ext.models import StepTemplate, WorkItemStep
from plane.ext.templates import (
    SessionStepApplyTemplateEndpoint,
    SessionTemplateDetailEndpoint,
    SessionTemplateListCreateEndpoint,
    StepApplyTemplateEndpoint,
    TemplateDetailEndpoint,
    TemplateListCreateEndpoint,
)
from plane.ext.tests.conftest import make_issue, make_project
from plane.ext.tests.test_waits import ci

PLAIN = [{"title": "a"}]  # no state lines: other projects have no Done state
DETAIL = "Check it.\nactions: Approve=done, Request changes=failed+note\non done: state=Done"


def view_of(path):
    func = resolve(path).func
    return getattr(func, "__wrapped__", func).cls


@pytest.mark.unit
def test_routes_resolve():
    project = f"workspaces/acme/projects/{uuid.uuid4()}/"
    template = f"step-templates/{uuid.uuid4()}/"
    assert view_of(f"/api/v1/{project}step-templates/") is TemplateListCreateEndpoint
    assert view_of(f"/api/v1/{project}{template}") is TemplateDetailEndpoint
    assert view_of(f"/api/{project}step-templates/") is SessionTemplateListCreateEndpoint
    assert view_of(f"/api/{project}{template}") is SessionTemplateDetailEndpoint
    for items in ("work-items", "issues"):
        assert view_of(f"/api/v1/{project}{items}/{uuid.uuid4()}/steps/apply-template/") is StepApplyTemplateEndpoint
    assert view_of(f"/api/{project}issues/{uuid.uuid4()}/steps/apply-template/") is SessionStepApplyTemplateEndpoint


@pytest.mark.unit
@pytest.mark.parametrize(
    "roles", [{"owner": "x"}, {"pilot": 1}, ["pilot"], {"captain": "x"}], ids=["owner", "int", "list", "unknown"]
)
def test_config_refuses_bad_roles(tmp_path, roles):
    path = tmp_path / "effects.json"
    path.write_text(json.dumps({"roles": roles}))
    with pytest.raises(config.ConfigError, match="roles"):
        config._check(json.loads(path.read_text()), str(path))


@pytest.fixture
def project(db, workspace, create_user):
    project = make_project(workspace, create_user, "Templates", "TP")
    State.objects.create(name="Done", project=project, workspace=workspace, group="completed")
    return project


@pytest.fixture
def item(project):
    return make_issue(project, "Ship it")


@pytest.fixture
def webhook():
    with mock.patch("plane.ext.steps.webhook_activity.delay") as delay:
        yield delay


@pytest.fixture
def client(clients, webhook):
    return clients.api_key


@pytest.fixture
def wingman(workspace, project):
    user = User.objects.create(email="wingman@plane.so", username="wingman")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    ProjectMember.objects.create(project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def roles(tmp_path, monkeypatch):
    def write(**mapping):
        path = tmp_path / "effects.json"
        path.write_text(json.dumps({"roles": {key: str(value) for key, value in mapping.items()}}))
        monkeypatch.setenv(config.ENV, str(path))
        config._load.cache_clear()

    yield write
    config._load.cache_clear()


def templates_url(project, tail="", session=False):
    prefix = "/api/" if session else "/api/v1/"
    return f"{prefix}workspaces/{project.workspace.slug}/projects/{project.id}/step-templates/{tail}"


def apply_url(issue, session=False):
    prefix = "/api/" if session else "/api/v1/"
    items = "issues" if session else "work-items"
    project = f"{prefix}workspaces/{issue.workspace.slug}/projects/{issue.project_id}/"
    return f"{project}{items}/{issue.id}/steps/apply-template/"


def create(client, project, name="Ship", steps=None, **body):
    steps = (
        steps if steps is not None else [{"title": "build", "actor": "pilot"}, {"title": "approve", "detail": DETAIL}]
    )
    return client.post(templates_url(project), {"name": name, "steps": steps, **body}, format="json")


def apply(client, issue, template, **body):
    return client.post(apply_url(issue), {"template": str(template), **body}, format="json")


def path(issue):
    return list(WorkItemStep.objects.filter(issue=issue).order_by(*WorkItemStep.ORDER))


def errors(response):
    return json.dumps(response.json())


@pytest.mark.contract
@pytest.mark.django_db
class TestTemplateCrud:
    def test_create_list_read_patch_delete(self, client, project):
        response = create(client, project, description="the usual")
        assert response.status_code == status.HTTP_201_CREATED, response.json()
        template = response.json()
        assert template["steps"] == [
            {"title": "build", "detail": "", "actor": "pilot"},
            {"title": "approve", "detail": DETAIL, "actor": None},
        ]
        assert [t["name"] for t in client.get(templates_url(project)).json()] == ["Ship"]
        detail = templates_url(project, f"{template['id']}/")
        assert client.get(detail).json()["description"] == "the usual"
        patched = client.patch(detail, {"name": "Ship v2", "steps": [{"title": "only"}]}, format="json")
        assert patched.status_code == status.HTTP_200_OK
        assert (patched.json()["name"], len(patched.json()["steps"])) == ("Ship v2", 1)
        assert client.delete(detail).status_code == status.HTTP_204_NO_CONTENT
        assert client.get(detail).status_code == status.HTTP_404_NOT_FOUND
        assert not StepTemplate.all_objects.exists()  # gone, so the name is free again
        assert create(client, project, name="Ship v2").status_code == status.HTTP_201_CREATED

    def test_names_are_unique_per_project(self, client, project, other_project):
        assert create(client, project).status_code == status.HTTP_201_CREATED
        response = create(client, project)
        assert response.status_code == status.HTTP_400_BAD_REQUEST and "already exists" in errors(response)
        assert create(client, other_project, steps=PLAIN).status_code == status.HTTP_201_CREATED
        other = create(client, project, name="Other").json()
        renamed = client.patch(templates_url(project, f"{other['id']}/"), {"name": "Ship"}, format="json")
        assert renamed.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.parametrize(
        "steps, error",
        [
            ([], "at least one step"),
            ("build", "list of step objects"),
            ([{"detail": "no title"}], "title"),
            ([{"title": "x", "status": "done"}], "only title, detail and actor"),
            ([{"title": "x", "actor": "captain"}], "actor"),
            ([{"title": "x", "actor": str(uuid.uuid4())}], "active member"),
            ([{"title": "x", "detail": "wait: nope"}], "unknown wait type"),
            ([{"title": "x", "detail": "on done: state=Nowhere"}], "Nowhere"),
        ],
    )
    def test_steps_are_checked_on_write(self, client, project, steps, error):
        response = create(client, project, steps=steps)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert error in errors(response)
        assert not StepTemplate.objects.exists()

    def test_a_template_of_another_project_is_not_found(self, client, project, other_project):
        template = create(client, other_project, steps=PLAIN).json()
        assert client.get(templates_url(project, f"{template['id']}/")).status_code == status.HTTP_404_NOT_FOUND

    def test_the_session_twins_work(self, clients, project):
        session = clients.session
        response = session.post(
            templates_url(project, session=True), {"name": "S", "steps": [{"title": "a"}]}, format="json"
        )
        assert response.status_code == status.HTTP_201_CREATED
        assert [t["name"] for t in session.get(templates_url(project, session=True)).json()] == ["S"]

    def test_an_api_key_alone_is_not_a_session(self, clients, project):
        response = clients.api_key.get(templates_url(project, session=True))
        assert response.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)


@pytest.mark.contract
@pytest.mark.django_db
class TestApply:
    def test_copies_the_steps_with_roles_resolved(self, client, project, item, create_user, wingman, roles):
        roles(pilot=create_user.id, wingman=wingman.id)
        project.project_lead = create_user
        project.save()
        steps = [
            {"title": "build", "actor": "pilot"},
            {"title": "review", "actor": "wingman", "detail": DETAIL},
            {"title": "check", "actor": "owner"},
            {"title": "anyone"},
        ]
        template = create(client, project, steps=steps).json()
        response = apply(client, item, template["id"])
        assert response.status_code == status.HTTP_200_OK, response.json()
        assert [(s["title"], s["actor"], s["status"]) for s in response.json()] == [
            ("build", str(create_user.id), "pending"),
            ("review", str(wingman.id), "pending"),
            ("check", str(create_user.id), "pending"),
            ("anyone", None, "pending"),
        ]
        review = response.json()[1]
        assert review["detail"] == DETAIL
        assert [a["label"] for a in review["actions"]] == ["Approve", "Request changes"]

    def test_inserts_at_a_position_and_defaults_to_the_end(self, client, project, item):
        template = create(client, project, steps=[{"title": "t1"}, {"title": "t2"}]).json()
        apply(client, item, template["id"])
        apply(client, item, template["id"], position=1)
        assert [s.title for s in path(item)] == ["t1", "t1", "t2", "t2"]
        assert [s.sort_order for s in path(item)] == [1000.0, 2000.0, 3000.0, 4000.0]

    @pytest.mark.parametrize("position", [-1, 3, "1", True])
    def test_a_bad_position_writes_nothing(self, client, project, item, position):
        template = create(client, project, steps=[{"title": "t1"}, {"title": "t2"}]).json()
        apply(client, item, template["id"])
        response = apply(client, item, template["id"], position=position)
        assert response.status_code == status.HTTP_400_BAD_REQUEST and "position" in errors(response)
        assert len(path(item)) == 2

    def test_one_activity_row_shaped_like_set_path(self, client, project, item, webhook):
        template = create(client, project, name="Ship", steps=[{"title": "t1"}, {"title": "t2"}]).json()
        before = item.updated_at
        with mock.patch("django.db.transaction.on_commit", lambda fn: fn()):
            apply(client, item, template["id"])
        rows = IssueActivity.objects.filter(issue=item, field="step")
        assert rows.count() == 1
        row = rows.get()
        assert (row.verb, row.comment) == ("updated", "applied template 'Ship' (2 steps)")
        assert json.loads(row.old_value) == [] and [s["title"] for s in json.loads(row.new_value)] == ["t1", "t2"]
        item.refresh_from_db()
        assert item.updated_at > before
        assert webhook.call_args.kwargs["field"] == "step"

    def test_the_comment_quotes_the_name_as_written(self, client, project, item):
        template = create(client, project, name="Ana's \\path", steps=[{"title": "t1"}]).json()
        apply(client, item, template["id"])
        row = IssueActivity.objects.get(issue=item, field="step")
        assert row.comment == "applied template 'Ana's \\path' (1 steps)"

    def test_an_unset_role_refuses_and_writes_nothing(self, client, project, item):
        template = create(client, project, steps=[{"title": "a", "actor": "pilot"}, {"title": "b", "actor": "owner"}])
        response = apply(client, item, template.json()["id"])
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "owner (the project has no lead)" in errors(response) and "pilot (not set" in errors(response)
        assert not path(item) and not IssueActivity.objects.filter(issue=item, field="step").exists()

    def test_steps_are_checked_again_on_apply(self, client, project, item):
        template = create(client, project, steps=[{"title": "ok"}, {"title": "move", "detail": "on done: state=Done"}])
        State.objects.filter(project=project, name="Done").update(name="Shipped")
        response = apply(client, item, template.json()["id"])
        assert response.status_code == status.HTTP_400_BAD_REQUEST and '"1"' in errors(response)
        assert not path(item)

    def test_a_wait_decides_as_soon_as_it_is_current(self, client, project, item):
        ci(item, "passed")
        template = create(client, project, steps=[{"title": "ci", "detail": "wait: ci pr=33"}, {"title": "next"}])
        response = apply(client, item, template.json()["id"])
        assert [s["status"] for s in response.json()] == ["done", "pending"]

    def test_editing_a_copied_step_leaves_the_template_alone(self, client, project, item):
        template = create(client, project, steps=[{"title": "build", "detail": DETAIL}]).json()
        step = apply(client, item, template["id"]).json()[0]
        url = apply_url(item).replace("apply-template/", f"{step['id']}/")
        assert client.patch(url, {"title": "build it", "detail": "changed"}, format="json").status_code == 200
        assert StepTemplate.objects.get(pk=template["id"]).steps == template["steps"]

    def test_unknown_or_foreign_templates_are_refused(self, client, project, other_project, item):
        foreign = create(client, other_project, steps=PLAIN).json()
        assert apply(client, item, foreign["id"]).status_code == status.HTTP_404_NOT_FOUND
        assert apply(client, item, "nope").status_code == status.HTTP_400_BAD_REQUEST

    def test_the_session_twin_applies(self, clients, webhook, project, item):
        template = create(clients.api_key, project, steps=[{"title": "t1"}]).json()
        response = clients.session.post(apply_url(item, session=True), {"template": template["id"]}, format="json")
        assert response.status_code == status.HTTP_200_OK
        assert [s.title for s in path(item)] == ["t1"]
