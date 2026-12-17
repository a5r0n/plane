# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""`ends: merged pr=<n>` steps: their actor's, and finished by Plane when the PR lands."""

import json
import os
import uuid
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone
from rest_framework import status

from plane.db.models import IssueActivity, IssueAssignee, IssueComment, ProjectMember, User, WorkspaceMember
from plane.ext.knowledge import approvals, identities
from plane.ext.models import ActivityProvenance, WorkItemStep
from plane.ext.tests.test_github_webhook import (  # noqa: F401
    PR,
    URL,
    clean_redis,
    deliver,
    env,
    issue,
    linked,
    pr_event,
    pull,
    repository,
    scheduled,
)
from plane.ext.tests.test_waits import client, path, set_path, statuses, step_rows, steps_url, webhook  # noqa: F401
from plane.ext.waits import config, core

LINE = f"ends: merged pr={PR}"
MERGE = "m" * 40
NOTE = f"PR {URL} merged as {MERGE[:7]}"
DONE = [("merge", "done"), ("deploy", "pending")]
OPEN = [("merge", "pending"), ("deploy", "pending")]


def merge(number=PR, sha=MERGE, base="main", **extra):
    payload = pr_event("closed", merged=True, merge_commit_sha=sha, base={"ref": base}, **extra)
    payload["pull_request"]["number"] = number
    deliver("pull_request", payload)


def merge_path(*before, **merge_step):
    return [*before, {"title": "merge", "detail": f"Merge it.\n{LINE}", **merge_step}, {"title": "deploy"}]


def patch(client, item, title, **body):  # noqa: F811
    step = next(s for s in path(item) if s.title == title)
    return client.patch(steps_url(item, f"{step.id}/"), body, format="json")


@pytest.fixture
def item(env, linked, scheduled):  # noqa: F811
    """An item whose Links hold the PR, with the webhook on."""
    return linked


# the line


@pytest.mark.unit
@pytest.mark.parametrize(
    "detail, parsed",
    [
        (LINE, ("merged", {"pr": str(PR)})),
        (f"Merge it.\n  Ends: Merged pr={PR}\non done: assign=next", ("merged", {"pr": str(PR)})),
        ("Ends: Friday", None),
        ("It ends: merged pr=7", None),
        (f"wait: ci pr={PR}", None),
    ],
)
def test_parse(detail, parsed):
    assert core.parse(detail, "ends") == parsed
    core.validate(detail)


BAD = [
    ("ends: closed pr=7", "unknown ends type"),
    ("ends: friday", "unknown ends type"),
    ("ends: ci pr=7", "unknown ends type"),
    ("ends: children", "unknown ends type"),
    ("wait: merged pr=7", "unknown wait type"),
    ("ends: merged", "ends: merged needs pr"),
    ("ends: merged pr=#7", "doesn't match"),
    ("ends: merged pr", "not key=value"),
    ("ends: merged pr=7 base=dev", "takes no base"),
    ("ends: merged pr=7\nends: merged pr=8", "one ends line"),
    ("wait: ci pr=7\nends: merged pr=7", "not both"),
]


@pytest.mark.contract
@pytest.mark.django_db
@pytest.mark.parametrize("detail, error", BAD)
def test_a_bad_line_is_400(client, issue, detail, error):  # noqa: F811
    for response in (
        client.post(steps_url(issue), {"title": "x", "detail": detail}, format="json"),
        set_path(client, issue, [{"title": "x", "detail": detail}]),
    ):
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert error in json.dumps(response.json())
    assert not WorkItemStep.objects.exists()


@pytest.mark.contract
@pytest.mark.django_db
def test_an_unchanged_detail_is_never_refused(client, issue):  # noqa: F811
    prose = "ends: when the owner says so"  # written before the line meant anything
    WorkItemStep.objects.create(
        issue=issue, project=issue.project, workspace=issue.workspace, title="merge", detail=prose
    )
    assert patch(client, issue, "merge", detail=prose, note="n").status_code == status.HTTP_200_OK
    assert patch(client, issue, "merge", detail=prose + "!").status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.unit
def test_configured_ends_types(tmp_path, monkeypatch):
    extra = tmp_path / "types.json"
    tagged = {"line": "ends", "field": "deploy", "done": {"verb": "tagged"}}
    extra.write_text(json.dumps({"tagged": tagged, "merged": {"field": "f", "done": {"verb": "v"}}}))
    monkeypatch.setenv(config.ENV, str(extra))
    assert set(config.types("ends")) == {"merged", "tagged"}  # a wait of the same name leaves ours alone
    assert set(config.types()) == {"ci", "merged"}
    for mtime, bad in enumerate(({"line": "stop"}, {"failed": {"verb": "v"}}, {"same": "sha"}), start=1):
        extra.write_text(json.dumps({"tagged": {**tagged, **bad}}))
        os.utime(extra, ns=(0, mtime * 10**9))  # a new mtime, so the cached parse is dropped
        assert set(config.types("ends")) == {"merged"}


# the merge


@pytest.mark.contract
@pytest.mark.django_db
class TestMerged:
    def test_a_merge_finishes_the_current_step(self, client, item):  # noqa: F811
        set_path(client, item, merge_path())
        merge()
        assert statuses(item) == DONE
        assert path(item)[0].note == NOTE
        row = IssueActivity.objects.filter(issue=item, field="step").latest("created_at")
        provenance = ActivityProvenance.objects.get(activity=row)
        assert (provenance.channel, provenance.client_agent) == ("api", "wait:merged")

    def test_a_merge_that_came_first_counts_once_the_step_is_current(self, client, item):  # noqa: F811
        merge()
        set_path(client, item, merge_path({"title": "review"}))
        assert statuses(item) == [("review", "pending"), *OPEN]
        patch(client, item, "review", status="done")
        assert statuses(item) == [("review", "done"), *DONE]
        assert path(item)[1].note == NOTE

    def test_adding_the_line_after_the_merge_finishes_the_step(self, client, item):  # noqa: F811
        merge()
        set_path(client, item, [{"title": "merge"}, {"title": "deploy"}])
        response = patch(client, item, "merge", detail=LINE)
        assert (response.json()["status"], response.json()["note"]) == ("done", NOTE)

    def test_a_merge_before_the_link_counts(self, env, client, issue, scheduled):  # noqa: F811
        from plane.db.models import IssueLink
        from plane.ext.github import tasks
        from plane.ext.tests.test_github_webhook import REPO

        set_path(client, issue, merge_path())
        merge()
        assert statuses(issue) == OPEN
        IssueLink.objects.create(issue=issue, project=issue.project, workspace=issue.workspace, url=URL)
        tasks.github_retry(REPO.lower(), f"pr:{PR}")
        assert statuses(issue) == DONE

    # each is followed by the merge that does count, so a broken hook can't pass for a quiet one
    @pytest.mark.parametrize("event", ["approved", "closed", "other branch", "no branches", "other PR"])
    def test_anything_else_finishes_nothing(self, client, item, event):  # noqa: F811
        set_path(client, item, merge_path())
        if event == "approved":
            review = {"state": "approved", "user": {"login": "octo"}}
            payload = {"action": "submitted", "review": review, "pull_request": pull(), "repository": repository()}
            deliver("pull_request_review", payload)
        elif event == "closed":
            deliver("pull_request", pr_event("closed", merged=False))
        elif event == "other branch":
            merge(sha="d" * 40, base="stacked")
        elif event == "no branches":
            payload = pr_event("closed", merged=True, merge_commit_sha="d" * 40, base={})
            payload["repository"].pop("default_branch")
            deliver("pull_request", payload)
        else:
            from plane.db.models import IssueLink

            place = {"issue": item, "project": item.project, "workspace": item.workspace}
            IssueLink.objects.create(url=URL + "0", **place)
            merge(number=PR * 10, sha="d" * 40)
        assert IssueActivity.objects.filter(issue=item, field="github").count() == 1
        assert statuses(item) == OPEN
        merge()
        assert statuses(item) == DONE
        assert path(item)[0].note == NOTE

    def test_a_later_step_is_left_alone(self, client, item):  # noqa: F811
        set_path(client, item, merge_path({"title": "review"}))
        merge()
        assert statuses(item) == [("review", "pending"), *OPEN]
        patch(client, item, "review", status="skipped")
        assert statuses(item) == [("review", "skipped"), *DONE]

    @pytest.mark.parametrize("ended", ["done", "skipped", "failed"])
    def test_a_step_finished_by_hand_is_left_alone(self, client, item, ended):  # noqa: F811
        set_path(client, item, merge_path())
        patch(client, item, "merge", status=ended, note="by hand")
        before = step_rows(item)
        merge()
        assert (path(item)[0].status, path(item)[0].note) == (ended, "by hand")
        assert step_rows(item) == before
        patch(client, item, "merge", status="pending")  # opened again, it's the merge's to finish
        assert (path(item)[0].status, path(item)[0].note) == ("done", NOTE)

    def test_the_step_stays_its_actors(self, client, item, create_user):  # noqa: F811
        detail = f"{LINE}\nactions: Merged=done, Stop=failed+note"
        mine = {"actor": str(create_user.id), "detail": detail}
        for body in ({"action": "Merged"}, {"status": "done", "note": "merged it"}):
            [step, _] = set_path(client, item, merge_path(**mine)).json()
            assert step["actor"] == str(create_user.id)
            assert [a["label"] for a in step["actions"]] == ["Merged", "Stop"]
            assert patch(client, item, "merge", **body).status_code == status.HTTP_200_OK
            assert statuses(item) == DONE

    def test_on_done_effects_run(self, client, item):  # noqa: F811
        bot = User.objects.create(email="bot@plane.so", username=uuid.uuid4().hex, display_name="bot")
        WorkspaceMember.objects.create(workspace=item.workspace, member=bot, role=15)
        ProjectMember.objects.create(project=item.project, workspace=item.workspace, member=bot, role=15)
        steps = merge_path(detail=f"{LINE}\non done: assign=next comment")
        steps[1]["actor"] = str(bot.id)
        set_path(client, item, steps)
        with (
            mock.patch("plane.ext.effects.core.publish_activity"),
            mock.patch("plane.ext.effects.core.publish_webhook"),
        ):
            merge()
        assert statuses(item) == DONE
        assert list(IssueAssignee.objects.filter(issue=item).values_list("assignee_id", flat=True)) == [bot.id]
        [comment] = IssueComment.objects.filter(issue=item)
        assert NOTE in comment.comment_html
        assert comment.external_source == "squadron:wait"  # Plane's words, not the actor's

    def test_a_merge_never_counts_as_the_owners_approval(self, client, item, create_user, monkeypatch):  # noqa: F811
        monkeypatch.setattr(identities, "is_owner", lambda user_id: str(user_id) == str(create_user.id))
        since = timezone.now() - timedelta(minutes=1)
        merge()
        set_path(client, item, [{"title": "review"}, {"title": "Approve plan", "detail": LINE}])
        patch(client, item, "review", status="done")  # the owner's write, which lets the merge finish the next step
        row = IssueActivity.objects.filter(issue=item, field="step").latest("created_at")
        assert (statuses(item)[1], row.actor_id) == (("Approve plan", "done"), create_user.id)
        assert not approvals._approved(item.id, since)
        set_path(client, item, [{"title": "Approve plan"}])
        patch(client, item, "Approve plan", status="done")
        assert approvals._approved(item.id, since)
