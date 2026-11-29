# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The web app's item history carries each row's provenance, never its token."""

import pytest

from plane.db.models import IssueActivity, IssueComment
from plane.ext.models import ActivityProvenance
from plane.ext.tests.conftest import make_issue, make_project


@pytest.fixture
def project(db, workspace, create_user):
    return make_project(workspace, create_user, "History", "HI")


def activity(issue, user, **provenance):
    row = IssueActivity.objects.create(
        issue=issue,
        project=issue.project,
        workspace=issue.workspace,
        actor=user,
        verb="updated",
        field="step",
        comment="finished Build",
    )
    if provenance:
        ActivityProvenance.objects.create(activity=row, **provenance)
    return row


def history(client, issue, kind="issues", activity_type="issue-property"):
    url = f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/{kind}/{issue.id}/history/"
    response = client.get(url, {"activity_type": activity_type})
    assert response.status_code == 200, response.content
    return response.json()


def row_of(rows, activity_row):
    return next(r for r in rows if r["id"] == str(activity_row.id))


@pytest.mark.django_db
def test_history_carries_provenance_without_the_token(clients, project, create_user, api_token):
    item = make_issue(project, "Traced")
    row = activity(item, create_user, channel="api", api_token=api_token, client_session="S", client_agent="pilot")
    found = row_of(history(clients.session, item), row)
    assert found["provenance"] == {"channel": "api", "session": "S", "agent": "pilot"}


@pytest.mark.django_db
def test_a_row_without_provenance_reads_null(clients, project, create_user):
    item = make_issue(project, "Plain")
    row = activity(item, create_user)
    assert row_of(history(clients.session, item), row)["provenance"] is None


@pytest.mark.django_db
def test_empty_session_and_agent_read_null(clients, project, create_user):
    item = make_issue(project, "Web")
    row = activity(item, create_user, channel="app")
    assert row_of(history(clients.session, item), row)["provenance"] == {
        "channel": "app",
        "session": None,
        "agent": None,
    }


@pytest.mark.django_db
def test_an_epics_history_carries_provenance(clients, project, create_user):
    epic = make_issue(project, "Epic", epic=True)
    row = activity(epic, create_user, channel="app", client_agent="button:Approve")
    rows = history(clients.session, epic, kind="epics", activity_type="epic-property")
    assert row_of(rows, row)["provenance"]["agent"] == "button:Approve"


@pytest.mark.django_db
def test_comment_rows_are_untouched(clients, project, create_user):
    item = make_issue(project, "Talk")
    IssueComment.objects.create(
        issue=item, project=project, workspace=item.workspace, actor=create_user, comment_html="<p>hi</p>"
    )
    rows = history(clients.session, item, activity_type="issue-comment")
    comments = [r for r in rows if "comment_html" in r]
    assert comments and all("provenance" not in r for r in comments)
