# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import os
import time
from unittest import mock

import pytest
from django.utils import timezone
from rest_framework import status

from plane.db.models import IssueActivity, IssueAssignee, IssueRelation, State
from plane.ext.github import tasks
from plane.ext.models import ActivityProvenance, WorkItemStep
from plane.ext.provenance import record_provenance
from plane.ext.tests.conftest import make_issue, make_project
from plane.ext.waits import config, core

PR = 33
URL = f"https://github.com/acme/app/pull/{PR}"
OLD, NEW = "a" * 40, "b" * 40


@pytest.fixture
def project(db, workspace, create_user):
    return make_project(workspace, create_user, "Waits", "WT")


@pytest.fixture
def item(project, create_user):
    issue = make_issue(project, "Ship it", state=State.objects.get(project=project, name="Todo"))
    IssueAssignee.objects.create(issue=issue, assignee=create_user, project=project, workspace=project.workspace)
    return issue


@pytest.fixture
def webhook():
    with mock.patch("plane.ext.steps.webhook_activity.delay") as delay:
        yield delay


@pytest.fixture
def client(clients, webhook):
    return clients.api_key


def steps_url(issue, tail=""):
    return f"/api/v1/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/work-items/{issue.id}/steps/{tail}"


def set_path(client, issue, steps):
    return client.post(steps_url(issue, "set-path/"), {"steps": steps}, format="json")


def path(issue):
    return list(WorkItemStep.objects.filter(issue=issue).order_by(*WorkItemStep.ORDER))


def statuses(issue):
    return [(s.title, s.status) for s in path(issue)]


def github(issue, verb, **value):
    """A github row as the webhook task writes it."""
    tasks._write(str(issue.project_id), str(issue.id), verb, value, f"{verb} row", None)


def ci(issue, verdict, sha=NEW, failed=()):
    github(issue, "ci", pr=URL, head_sha=sha, verdict=verdict, failed=list(failed))


def pushed(issue, sha=NEW):
    github(issue, "pushed", pr=URL, head_sha=sha, before=OLD)


CI_PATH = [{"title": "build"}, {"title": "ci", "detail": f"Wait for CI.\nwait: ci pr={PR}"}, {"title": "review"}]


# parsing and validation


@pytest.mark.unit
@pytest.mark.parametrize(
    "detail, parsed",
    [
        ("", None),
        ("kind: wait-children", None),
        ("wait: ci pr=33", ("ci", {"pr": "33"})),
        ("Some text\n  wait: ci pr=33 \nmore", ("ci", {"pr": "33"})),
        ("Wait: the owner approves", None),
        ("Wait: CI pr=33", ("ci", {"pr": "33"})),
        ("WAIT: children", ("children", {})),
        ("Wait: the owner approves\nwait: ci pr=33", ("ci", {"pr": "33"})),
        ("wait:\nci pr=33", None),
        ("wait: children", ("children", {})),
    ],
)
def test_parse(detail, parsed):
    assert core.parse(detail) == parsed


@pytest.mark.unit
def test_parse_refuses_a_bare_token():
    with pytest.raises(core.WaitError):
        core.parse("wait: ci 33")


@pytest.mark.unit
@pytest.mark.parametrize(
    "detail, error",
    [
        ("wait: build pr=1", "unknown wait type"),
        ("wait: ci", "needs pr"),
        ("wait: ci pr=1 sha=2", "takes no sha"),
        ("wait: children x=1", "takes no x"),
        ("wait: ci pr", "not key=value"),
        ("wait: ci pr=#33", "doesn't match"),
        ("Wait: ci", "needs pr"),
        ("wait: ci pr=33 head=main", "doesn't match"),
        ("wait: ci pr=https://github.com/acme/app/pull/33", "doesn't match"),
    ],
)
def test_validate_refuses(detail, error):
    with pytest.raises(core.WaitError, match=error):
        core.validate(detail)


@pytest.mark.unit
def test_configured_types_come_from_the_env_file(tmp_path, monkeypatch):
    extra = tmp_path / "types.json"
    extra.write_text(
        json.dumps({"deploy": {"params": ["tag"], "field": "deploy", "done": {"verb": "done", "new_value": "{tag}"}}})
    )
    monkeypatch.setenv(config.ENV, str(extra))
    assert set(config.types()) == {"ci", "deploy"}
    core.validate("wait: deploy tag=v1")
    extra.write_text("{not json")
    os.utime(extra, ns=(0, 10**9))  # a new mtime, so the cached parse is dropped
    assert set(config.types()) == {"ci"}  # a bad override is logged and left out


@pytest.mark.unit
def test_type_names_are_lowercased_and_bad_note_templates_refused(tmp_path, monkeypatch):
    extra = tmp_path / "types.json"
    spec = {"field": "deploy", "done": {"verb": "done", "note": "at {x}"}}
    extra.write_text(json.dumps({"Deploy": spec}))
    monkeypatch.setenv(config.ENV, str(extra))
    core.validate("wait: deploy")
    spec["done"]["note"] = "at {x.y}"
    extra.write_text(json.dumps({"Deploy": spec}))
    os.utime(extra, ns=(0, 2 * 10**9))
    assert "deploy" not in config.types()


@pytest.mark.unit
def test_a_configured_type_under_a_plugin_name_never_breaks_validation(tmp_path, monkeypatch):
    extra = tmp_path / "types.json"
    spec = {"params": ["x"], "match": {"x": "[0-9]+"}, "field": "f", "done": {"verb": "done"}}
    extra.write_text(json.dumps({"children": spec}))
    monkeypatch.setenv(config.ENV, str(extra))
    core.validate("wait: children")


@pytest.mark.unit
def test_matching_escapes_glob_characters_in_params():
    spec = config.types()["ci"]
    row = IssueActivity(field="github", verb="ci", new_value=json.dumps({"pr": URL, "verdict": "passed"}))
    assert core.classify(spec, row, {"pr": str(PR)}) == core.DONE
    assert core.classify(spec, row, {"pr": "*"}) is None
    assert core.classify(spec, row, {"pr": "3"}) is None


@pytest.mark.contract
@pytest.mark.django_db
class TestStepWrites:
    def test_unknown_type_or_missing_param_is_400(self, client, item):
        for detail, error in (("wait: nope", "unknown wait type"), ("wait: ci", "needs pr")):
            response = client.post(steps_url(item), {"title": "x", "detail": detail}, format="json")
            assert response.status_code == status.HTTP_400_BAD_REQUEST
            assert error in json.dumps(response.json())
        response = set_path(client, item, [{"title": "x", "detail": "wait: ci pr=1 extra=2"}])
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "takes no extra" in json.dumps(response.json())
        assert not WorkItemStep.objects.exists()

    def test_a_valid_wait_is_taken(self, client, item):
        response = client.post(steps_url(item), {"title": "x", "detail": "wait: ci pr=1"}, format="json")
        assert response.status_code == status.HTTP_201_CREATED

    def test_an_unchanged_detail_is_never_refused(self, client, item):
        prose = "wait: the owner approves"  # written before waits were checked
        step = WorkItemStep.objects.create(
            issue=item, project=item.project, workspace=item.workspace, title="x", detail=prose
        )
        response = client.patch(steps_url(item, f"{step.id}/"), {"detail": prose, "note": "n"}, format="json")
        assert response.status_code == status.HTTP_200_OK
        entries = [{"id": str(step.id), "title": "x", "detail": prose}, {"title": "y"}]
        assert set_path(client, item, entries).status_code == status.HTTP_200_OK
        response = client.patch(steps_url(item, f"{step.id}/"), {"detail": prose + "!"}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_the_response_shows_a_wait_finished_at_once(self, client, item):
        ci(item, "passed")
        response = client.post(steps_url(item), {"title": "ci", "detail": f"wait: ci pr={PR}"}, format="json")
        assert response.json()["status"] == "done"
        response = set_path(client, item, [{"title": "again", "detail": f"wait: ci pr={PR}"}])
        assert [s["status"] for s in response.json()] == ["done"]


# the ci type


@pytest.mark.contract
@pytest.mark.django_db
class TestCi:
    def test_passed_finishes_the_current_wait(self, client, item, create_user):
        set_path(client, item, CI_PATH)
        client.patch(steps_url(item, f"{path(item)[0].id}/"), {"status": "done"}, format="json")
        ci(item, "passed")
        assert statuses(item) == [("build", "done"), ("ci", "done"), ("review", "pending")]
        assert path(item)[1].note == f"CI passed at {NEW[:7]}"

    def test_finishing_writes_the_normal_step_row_and_leaves_the_item_alone(self, client, item, create_user, webhook):
        set_path(client, item, CI_PATH[1:])
        state, before = item.state_id, item.updated_at
        webhook.reset_mock()
        with mock.patch("django.db.transaction.on_commit", lambda fn: fn()):
            ci(item, "passed")
        row = IssueActivity.objects.filter(issue=item, field="step").latest("created_at")
        assert row.verb == "updated" and row.comment == "updated step 'ci': status, note"
        assert json.loads(row.new_value)["status"] == "done"
        provenance = ActivityProvenance.objects.get(activity=row)
        assert (provenance.channel, provenance.client_agent) == ("api", "wait:ci")
        item.refresh_from_db()
        assert item.state_id == state and item.updated_at > before
        assert list(item.assignees.all()) == [create_user]
        assert webhook.call_args.kwargs["field"] == "step"

    def test_failed_carries_the_failing_checks(self, client, item):
        set_path(client, item, CI_PATH[1:])
        ci(item, "failed", failed=["test", "lint"])
        [step, _] = path(item)
        assert (step.status, step.note) == ("failed", "CI failed: test, lint")

    def test_failed_names_a_check_red_in_several_runs_once(self, client, item):
        set_path(client, item, CI_PATH[1:])
        ci(item, "failed", failed=["build", "build", "lint"])
        [step, _] = path(item)
        assert step.note == "CI failed: build, lint"

    def test_didnt_run_and_other_prs_leave_it_pending(self, client, item):
        set_path(client, item, CI_PATH[1:])
        ci(item, "didn't run")
        github(item, "ci", pr=URL.replace(str(PR), "34"), head_sha=NEW, verdict="passed", failed=[])
        assert path(item)[0].status == "pending"

    def test_a_push_resets_a_failed_wait_and_the_new_verdict_decides(self, client, item):
        set_path(client, item, CI_PATH[1:])
        ci(item, "failed", sha=OLD, failed=["test"])
        assert path(item)[0].status == "failed"
        pushed(item, sha=NEW)
        assert (path(item)[0].status, path(item)[0].note) == ("pending", "")
        ci(item, "passed", sha=OLD)  # a late verdict for the head that was pushed over
        assert path(item)[0].status == "pending"
        ci(item, "passed", sha=NEW)
        assert path(item)[0].status == "done"

    def test_already_green_when_the_wait_becomes_current(self, client, item):
        ci(item, "passed")
        set_path(client, item, CI_PATH)
        assert statuses(item)[1] == ("ci", "pending")  # build is current
        client.patch(steps_url(item, f"{path(item)[0].id}/"), {"status": "done"}, format="json")
        assert statuses(item) == [("build", "done"), ("ci", "done"), ("review", "pending")]

    def test_green_before_a_later_push_does_not_count(self, client, item):
        ci(item, "passed", sha=OLD)
        pushed(item, sha=NEW)
        set_path(client, item, CI_PATH[1:])
        assert path(item)[0].status == "pending"

    def test_only_the_current_step_is_finished(self, client, item):
        set_path(client, item, CI_PATH)  # build is current; ci waits behind it
        ci(item, "passed")
        ci(item, "failed", failed=["x"])
        assert statuses(item) == [("build", "pending"), ("ci", "pending"), ("review", "pending")]

    def test_a_late_verdict_for_a_pushed_over_head_keeps_a_manual_failure(self, client, item):
        set_path(client, item, CI_PATH[1:])
        pushed(item, sha=NEW)
        step = path(item)[0]
        client.patch(steps_url(item, f"{step.id}/"), {"status": "failed", "note": "review found a bug"}, format="json")
        ci(item, "passed", sha=OLD)
        step.refresh_from_db()
        assert (step.status, step.note) == ("failed", "review found a bug")
        ci(item, "failed", sha=NEW, failed=["test"])  # this head's own verdict decides
        step.refresh_from_db()
        assert (step.status, step.note) == ("failed", "CI failed: test")

    def test_a_github_finish_sends_the_webhook_as_the_steps_writer(self, client, item, create_user, webhook):
        set_path(client, item, CI_PATH[1:])
        webhook.reset_mock()
        with mock.patch("django.db.transaction.on_commit", lambda fn: fn()):
            ci(item, "failed", sha=OLD, failed=["x"])  # github rows carry no actor
            pushed(item, sha=NEW)
            ci(item, "passed", sha=NEW)
        actors = [c.kwargs["actor_id"] for c in webhook.call_args_list if c.kwargs.get("field") == "step"]
        assert actors == [str(create_user.id)] * 3
        assert path(item)[0].created_by_id == create_user.id

    def test_a_manual_failure_stays_until_a_new_event(self, client, item):
        ci(item, "passed")
        set_path(client, item, [{"title": "ci", "detail": f"wait: ci pr={PR}", "status": "failed", "note": "no"}])
        assert (path(item)[0].status, path(item)[0].note) == ("failed", "no")

    def test_consecutive_waits_finish_in_one_go(self, client, item):
        ci(item, "passed")
        set_path(
            client, item, [{"title": "a", "detail": f"wait: ci pr={PR}"}, {"title": "b", "detail": f"wait: ci pr={PR}"}]
        )
        assert statuses(item) == [("a", "done"), ("b", "done")]

    def test_a_failure_in_the_core_never_breaks_the_activity_write(self, client, item):
        set_path(client, item, CI_PATH[1:])
        with mock.patch.object(core, "_work", side_effect=RuntimeError("boom")):
            ci(item, "passed")
        assert IssueActivity.objects.filter(issue=item, field="github", verb="ci").count() == 1
        assert path(item)[0].status == "pending"


HEAD = [
    {"title": "ci", "detail": f"wait: ci pr={PR}"},
    {"title": "deliver", "detail": "Hand it over."},
    {"title": "review"},
]
NEWER = "c" * 40


def patch(client, issue, title, **body):
    step = next(s for s in path(issue) if s.title == title)
    return client.patch(steps_url(issue, f"{step.id}/"), body, format="json")


def step_rows(issue):
    return IssueActivity.objects.filter(issue=issue, field="step").count()


@pytest.mark.contract
@pytest.mark.django_db
class TestHead:
    """A `ci` wait counts only for the PR's current head."""

    @pytest.fixture
    def passed(self, client, item):
        """The wait passed on OLD; deliver is current."""
        set_path(client, item, HEAD)
        ci(item, "passed", sha=OLD)
        assert statuses(item)[:2] == [("ci", "done"), ("deliver", "pending")]
        return item

    def test_the_passed_head_is_stored_read_and_never_written_by_a_caller(self, client, passed):
        [step, *_] = client.get(steps_url(passed)).json()
        assert step["result"] == {"head": OLD}
        assert patch(client, passed, "ci", result={"head": NEW}).json()["result"] == {"head": OLD}
        response = client.post(steps_url(passed), {"title": "x", "result": {"head": NEW}}, format="json")
        assert response.json()["result"] is None

    def test_a_push_reopens_a_done_wait_and_only_the_new_heads_verdict_finishes_it(self, client, passed):
        pushed(passed, sha=NEW)
        step = path(passed)[0]
        assert (step.status, step.note, step.result) == ("pending", "", None)
        ci(passed, "passed", sha=OLD)
        assert path(passed)[0].status == "pending"
        ci(passed, "passed", sha=NEW)
        step = path(passed)[0]
        assert (step.status, step.result) == ("done", {"head": NEW})

    def test_a_push_after_delivery_changes_nothing(self, client, passed):
        assert patch(client, passed, "deliver", status="done", note=f"head: {OLD}").status_code == 200
        before = step_rows(passed)
        pushed(passed, sha=NEW)
        ci(passed, "passed", sha=NEW)
        assert statuses(passed) == [("ci", "done"), ("deliver", "done"), ("review", "pending")]
        assert path(passed)[0].result == {"head": OLD} and step_rows(passed) == before

    def test_a_wait_skipped_after_it_passed_stays_skipped(self, client, passed):
        assert patch(client, passed, "ci", status="skipped").json()["result"] is None
        pushed(passed, sha=NEW)
        ci(passed, "passed", sha=NEW)
        assert path(passed)[0].status == "skipped"
        assert patch(client, passed, "deliver", status="done", note=f"head: {NEW}").status_code == 200
        patch(client, passed, "deliver", status="pending")
        assert statuses(passed)[:2] == [("ci", "skipped"), ("deliver", "pending")]

    def test_late_and_repeated_events_change_nothing(self, client, item):
        set_path(client, item, HEAD)
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD)
        ci(item, "passed", sha=NEW)
        before = step_rows(item)
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD)
        ci(item, "passed", sha=NEW)
        github(item, "pushed", pr=URL, head_sha=OLD, before="d" * 40)  # the push before, arriving last
        ci(item, "passed", sha=OLD)
        assert path(item)[0].result == {"head": NEW} and step_rows(item) == before

    def test_a_repeated_push_keeps_a_failed_wait(self, client, item):
        set_path(client, item, HEAD)
        pushed(item, sha=NEW)
        ci(item, "failed", sha=NEW, failed=["test"])
        before = step_rows(item)
        pushed(item, sha=NEW)
        assert path(item)[0].status == "failed" and step_rows(item) == before

    def test_a_repeated_push_keeps_a_failure_that_landed_before_it(self, client, item):
        set_path(client, item, HEAD)
        ci(item, "failed", sha=NEW, failed=["test"])
        pushed(item, sha=NEW)
        assert path(item)[0].status == "failed"
        before = step_rows(item)
        pushed(item, sha=NEW)
        assert path(item)[0].status == "failed" and step_rows(item) == before

    def test_a_repeated_push_keeps_a_wait_failed_by_hand(self, client, item):
        set_path(client, item, HEAD)
        pushed(item, sha=NEW)
        patch(client, item, "ci", status="failed", note="stopped")
        pushed(item, sha=NEW)
        assert (path(item)[0].status, path(item)[0].note) == ("failed", "stopped")

    def test_a_named_head_whose_push_is_written_late_still_ends_on_the_newest(self, client, item):
        set_path(client, item, [{"title": "ci", "detail": f"wait: ci pr={PR} head={NEW}"}, *HEAD[1:]])
        github(item, "pushed", pr=URL, head_sha=NEWER, before=NEW, received=3)
        ci(item, "passed", sha=NEWER)
        assert path(item)[0].status == "pending"  # NEW isn't seen yet
        github(item, "pushed", pr=URL, head_sha=OLD, before="d" * 40, received=1)
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD, received=2)
        assert path(item)[0].result == {"head": NEWER}
        ci(item, "passed", sha=NEW)
        assert path(item)[0].result == {"head": NEWER}

    @pytest.mark.parametrize("verdict, failed", [("passed", ()), ("failed", ["test"])])
    def test_older_pushes_written_after_the_verdict_leave_it_standing(self, client, item, verdict, failed):
        came = time.time()
        set_path(client, item, HEAD)
        ci(item, verdict, sha=NEW, failed=failed)
        step, before = path(item)[0], step_rows(item)
        for n, (sha, prior) in enumerate([(NEWER, "d" * 40), (OLD, NEWER), (NEW, OLD)]):
            github(item, "pushed", pr=URL, head_sha=sha, before=prior, received=came - 30 + n)
            now = path(item)[0]
            assert (now.status, now.note, now.result) == (step.status, step.note, step.result)
        assert step_rows(item) == before

    def test_a_verdict_counts_by_when_the_push_before_came(self, client, item):
        came = time.time()
        set_path(client, item, HEAD)
        ci(item, "passed", sha=NEW)
        github(item, "pushed", pr=URL, head_sha=OLD, before="d" * 40, received=came - 30)
        patch(client, item, "ci", status="pending")
        assert path(item)[0].status == "pending"  # only the older push is in
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD, received=came - 29)
        assert path(item)[0].result == {"head": NEW}

    def test_late_pushes_that_start_from_the_passed_head_reopen_it(self, client, item):
        came = time.time()
        set_path(client, item, HEAD)
        ci(item, "passed", sha=OLD)
        patch(client, item, "deliver", status="done")
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD, received=came - 30)
        github(item, "pushed", pr=URL, head_sha=NEWER, before=NEW, received=came - 29)
        patch(client, item, "deliver", status="pending")
        assert path(item)[0].status == "pending"

    def test_a_dropped_late_push_still_shows_the_passed_head_was_left(self, client, item):
        came = time.time()
        set_path(client, item, HEAD)
        ci(item, "passed", sha=OLD)
        github(item, "pushed", pr=URL, head_sha=NEWER, before=NEW, received=came - 29)
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD, received=came - 30)
        assert path(item)[0].status == "pending"

    def test_a_newer_push_reopens_even_when_the_one_between_was_missed(self, client, passed):
        github(passed, "pushed", pr=URL, head_sha=NEWER, before=NEW, received=time.time())
        assert path(passed)[0].status == "pending"

    def test_a_type_with_no_head_resets_a_failed_wait(self, client, item, tmp_path, monkeypatch):
        spec = {"field": "github", "done": {"verb": "ok"}, "failed": {"verb": "bad"}, "reset": {"verb": "again"}}
        (tmp_path / "types.json").write_text(json.dumps({"deploy": spec}))
        monkeypatch.setenv(config.ENV, str(tmp_path / "types.json"))
        set_path(client, item, [{"title": "deploy", "detail": "wait: deploy"}, {"title": "next"}])
        github(item, "bad")
        assert path(item)[0].status == "failed"
        github(item, "again")
        assert path(item)[0].status == "pending"

    @pytest.mark.parametrize("gap, newest", [(1, NEWER), (60, NEW)])
    def test_the_next_push_stamped_just_before_the_last_one_counts(self, client, item, gap, newest):
        came = time.time()
        set_path(client, item, HEAD)
        github(item, "pushed", pr=URL, head_sha=NEW, before=OLD, received=came)
        ci(item, "passed", sha=NEW)
        github(item, "pushed", pr=URL, head_sha=NEWER, before=NEW, received=came - gap)
        assert path(item)[0].status == ("pending" if newest == NEWER else "done")
        ci(item, "passed", sha=NEWER)
        assert path(item)[0].result == {"head": newest}

    def test_a_skipped_step_between_the_wait_and_the_next_is_passed_over(self, client, item):
        set_path(client, item, [HEAD[0], {"title": "extra", "status": "skipped"}, *HEAD[1:]])
        ci(item, "passed", sha=OLD)
        response = patch(client, item, "deliver", status="done", note=f"head: {NEW}")
        assert response.status_code == status.HTTP_409_CONFLICT and OLD in response.json()["error"]
        pushed(item, sha=NEW)
        assert statuses(item)[:3] == [("ci", "pending"), ("extra", "skipped"), ("deliver", "pending")]

    def test_a_verdict_that_lands_before_its_push_still_decides(self, client, item):
        set_path(client, item, HEAD)
        ci(item, "failed", sha=OLD, failed=["test"])
        pushed(item, sha=OLD)
        github(item, "ci", pr=URL, head_sha=NEW, verdict="passed", failed=[])
        pushed(item, sha=NEW)
        assert (path(item)[0].status, path(item)[0].result) == ("done", {"head": NEW})

    def test_a_push_back_to_a_passed_head_needs_a_new_verdict(self, client, passed):
        pushed(passed, sha=NEW)
        github(passed, "pushed", pr=URL, head_sha=OLD, before=NEW)
        assert path(passed)[0].status == "pending"
        ci(passed, "passed", sha=OLD)
        assert path(passed)[0].result == {"head": OLD}

    def test_a_reset_naming_the_new_head_waits_for_its_events(self, client, passed):
        patch(client, passed, "ci", status="pending", detail=f"wait: ci pr={PR} head={NEW[:10]}")
        assert path(passed)[0].status == "pending"
        ci(passed, "failed", sha=OLD, failed=["late"])
        ci(passed, "passed", sha=OLD)
        assert path(passed)[0].status == "pending"
        pushed(passed, sha=NEW)
        assert path(passed)[0].status == "pending"
        ci(passed, "passed", sha=NEW)
        assert path(passed)[0].result == {"head": NEW}

    def test_a_named_head_pushed_over_waits_for_the_newest(self, client, passed):
        patch(client, passed, "ci", status="pending", detail=f"wait: ci pr={PR} head={NEW}")
        pushed(passed, sha=NEW)
        github(passed, "pushed", pr=URL, head_sha=NEWER, before=NEW)
        ci(passed, "passed", sha=NEW)
        assert path(passed)[0].status == "pending"
        ci(passed, "passed", sha=NEWER)
        assert path(passed)[0].result == {"head": NEWER}

    def test_a_reset_with_no_named_head_is_reopened_by_the_push(self, client, passed):
        patch(client, passed, "ci", status="pending")
        assert path(passed)[0].status == "done"  # the push event isn't in yet
        pushed(passed, sha=NEW)
        assert path(passed)[0].status == "pending"

    def test_redelivery_checks_the_wait_again(self, client, passed):
        patch(client, passed, "deliver", status="done", note=f"head: {OLD}")
        pushed(passed, sha=NEW)
        patch(client, passed, "deliver", status="pending")
        assert statuses(passed)[:2] == [("ci", "pending"), ("deliver", "pending")]
        ci(passed, "passed", sha=NEW)
        assert patch(client, passed, "deliver", status="done", note=f"head: {NEW}").status_code == 200
        pushed(passed, sha=NEWER)
        ci(passed, "passed", sha=NEWER)
        patch(client, passed, "deliver", status="pending")
        assert statuses(passed)[:2] == [("ci", "done"), ("deliver", "pending")]  # already green
        assert path(passed)[0].result == {"head": NEWER}

    def test_deliver_is_refused_on_another_head_by_every_write(self, client, passed):
        steps = path(passed)
        deliver = next(s for s in steps if s.title == "deliver")
        note = f"Done.\nhead: {NEW}"
        deliver.detail = "actions: Go=done+note"
        deliver.save()
        entries = [{"id": str(s.id)} | ({"status": "done", "note": note} if s == deliver else {}) for s in steps]
        before = step_rows(passed)
        for response in (
            patch(client, passed, "deliver", status="done", note=note),
            patch(client, passed, "deliver", action="Go", note=note),
            set_path(client, passed, entries),
            client.post(
                steps_url(passed), {"title": "new", "status": "done", "note": note, "position": 1}, format="json"
            ),
        ):
            assert response.status_code == status.HTTP_409_CONFLICT
            assert OLD in response.json()["error"] and NEW in response.json()["error"]
        deliver.refresh_from_db()
        assert (deliver.status, deliver.note, step_rows(passed)) == ("pending", "", before)
        assert len(path(passed)) == len(steps)

    @pytest.mark.parametrize("note", [f"head: {OLD}", f"head: {OLD[:7]}", "no commit named"])
    def test_deliver_is_taken_on_the_passed_head_or_with_none_named(self, client, passed, note):
        assert patch(client, passed, "deliver", status="done", note=note).status_code == 200

    def test_deliver_waits_for_an_open_wait_but_not_for_one_finished_by_hand(self, client, item):
        set_path(client, item, HEAD)
        response = patch(client, item, "deliver", status="done", note=f"head: {NEW}")
        assert response.status_code == status.HTTP_409_CONFLICT and "hasn't passed" in response.json()["error"]
        patch(client, item, "ci", status="done")
        pushed(item, sha=NEW)
        assert path(item)[0].status == "done"
        assert patch(client, item, "deliver", status="done", note=f"head: {NEW}").status_code == 200


# the children plug-in


def closed_state(project):
    return State.objects.create(name="Done", project=project, workspace=project.workspace, group="completed")


def block(item, blocker):
    IssueRelation.objects.create(
        issue=item, related_issue=blocker, relation_type="blocked_by", project=item.project, workspace=item.workspace
    )
    activity(item, "blocked_by", blocker)


def activity(issue, field, other=None, new_value=None):
    row = IssueActivity.objects.create(
        issue=issue,
        project=issue.project,
        workspace=issue.workspace,
        field=field,
        verb="updated",
        new_value=new_value,
        new_identifier=other.id if other else None,
        epoch=int(timezone.now().timestamp()),
    )
    record_provenance([row])  # as the activity task does


def close(issue, state):
    issue.state = state
    issue.save()
    activity(issue, "state", new_value=state.name)


@pytest.mark.contract
@pytest.mark.django_db
class TestChildren:
    def test_done_when_the_last_blocker_closes(self, client, item, project):
        done = closed_state(project)
        a, b = make_issue(project, "a"), make_issue(project, "b")
        set_path(client, item, [{"title": "children", "detail": "wait: children"}])
        assert path(item)[0].status == "pending"  # no blockers yet
        block(item, a)
        block(item, b)
        close(a, done)
        assert path(item)[0].status == "pending"
        close(b, done)
        step = path(item)[0]
        assert (step.status, step.note) == ("done", "all 2 blocking items closed")

    def test_blockers_already_closed_when_it_becomes_current(self, client, item, project):
        a = make_issue(project, "a", state=closed_state(project))
        block(item, a)
        set_path(client, item, [{"title": "children", "detail": "wait: children"}])
        assert path(item)[0].status == "done"

    def test_cancelled_counts_as_closed_and_removing_the_open_blocker_finishes_it(self, client, item, project):
        cancelled = State.objects.create(name="X", project=project, workspace=project.workspace, group="cancelled")
        a, b = make_issue(project, "a", state=cancelled), make_issue(project, "b")
        block(item, a)
        block(item, b)
        set_path(client, item, [{"title": "children", "detail": "wait: children"}])
        assert path(item)[0].status == "pending"
        IssueRelation.objects.filter(issue=item, related_issue=b).delete()
        activity(item, "blocked_by", b)
        assert path(item)[0].status == "done"

    def test_deleting_the_open_blocker_item_finishes_it(self, client, item, project):
        a, b = make_issue(project, "a", state=closed_state(project)), make_issue(project, "b")
        block(item, a)
        block(item, b)
        set_path(client, item, [{"title": "children", "detail": "wait: children"}])
        assert path(item)[0].status == "pending"
        b.delete()
        row = IssueActivity.objects.create(
            issue_id=b.id,
            project=project,
            workspace=project.workspace,
            field="issue",
            verb="deleted",
            epoch=int(timezone.now().timestamp()),
        )
        record_provenance([row])
        assert path(item)[0].status == "done"
