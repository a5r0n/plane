# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Web Push: who gets a push for which event, the send, and the user's routes."""

import json
import time
from datetime import timedelta
from contextlib import contextmanager
from unittest import mock

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.notification_task import notifications
from plane.db.models import (
    APIToken,
    Issue,
    IssueAssignee,
    IssueComment,
    IssueSubscriber,
    Notification,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.ext import push
from plane.ext.models import PushSettings, PushSubscription, WorkItemStep
from plane.ext.tests.conftest import make_issue, make_project

KEYS = {
    "VAPID_PUBLIC_KEY": "BPublicKeyForTests",
    "VAPID_PRIVATE_KEY": "private-key-for-tests",
    "VAPID_SUBJECT": "mailto:ops@example.com",
}
FCM = "https://fcm.googleapis.com/fcm/send/"


@pytest.fixture(autouse=True)
def vapid_keys(monkeypatch):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)


def add_member(workspace, project, email):
    user = User.objects.create(email=email, username=email.split("@")[0], first_name=email.split("@")[0].title())
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def owner(create_user):
    return create_user


@pytest.fixture
def project(db, workspace, owner):
    project = make_project(workspace, owner, "Push", "PU")
    for name, group in (("In Progress", "started"), ("Done", "completed"), ("Cancelled", "cancelled")):
        State.objects.create(name=name, group=group, project=project, workspace=workspace)
    return project


@pytest.fixture
def pilot(workspace, project):
    return add_member(workspace, project, "pilot@example.com")


@pytest.fixture
def item(project, owner):
    issue = make_issue(project, "Ship push")
    Issue.objects.filter(pk=issue.pk).update(created_by=owner)
    issue.refresh_from_db()
    return issue


def subscribe(user, n=1):
    return PushSubscription.objects.create(user=user, endpoint=f"{FCM}{user.id}-{n}", p256dh="p", auth="a")


def state(project, name):
    return State.objects.get(project=project, name=name)


@contextmanager
def pipeline():
    """The real activity, notification and push tasks, inline; yields the pushes as (user_id, payload)."""
    sent = []
    with (
        mock.patch.object(issue_activity, "delay", side_effect=lambda **kw: issue_activity(**kw)),
        mock.patch.object(notifications, "delay", side_effect=lambda **kw: notifications(**kw)),
        mock.patch.object(push.send_push, "delay", side_effect=lambda **kw: push.send_push(**kw)),
        mock.patch.object(push, "deliver", side_effect=lambda sub, data, keys: sent.append((sub.user_id, data))),
    ):
        yield sent


def run(type, issue, actor, requested, current=None):
    with pipeline() as sent:
        issue_activity(
            type=type,
            requested_data=json.dumps(requested),
            current_instance=json.dumps(current) if current is not None else None,
            issue_id=str(issue.id),
            actor_id=str(actor.id),
            project_id=str(issue.project_id),
            epoch=int(time.time()),
            notification=True,
        )
    return sent


def assign(issue, actor, user):
    IssueAssignee.objects.create(issue=issue, assignee=user, project=issue.project, workspace=issue.workspace)
    return run("issue.activity.updated", issue, actor, {"assignee_ids": [str(user.id)]}, {"assignee_ids": []})


def move(issue, actor, name):
    old, new = issue.state_id, state(issue.project, name)
    Issue.objects.filter(pk=issue.pk).update(state=new)  # save() would clear created_by outside a request
    issue.refresh_from_db()
    return run("issue.activity.updated", issue, actor, {"state_id": str(new.id)}, {"state_id": str(old)})


# ---------------------------------------------------------------- Needs you


@pytest.mark.django_db
def test_assigned_by_someone_else_is_needs_you(item, owner, pilot):
    subscribe(owner)
    sent = assign(item, pilot, owner)
    assert len(sent) == 1
    user_id, data = sent[0]
    assert user_id == owner.id
    assert data["title"] == "Ship push"
    assert data["body"] == f"PU-1 · Needs you: {pilot.display_name} assigned you"
    assert data["url"] == f"/{item.workspace.slug}/browse/PU-1/"
    assert data["tag"] == str(item.id)


@pytest.mark.django_db
def test_self_assign_sends_nothing(item, owner):
    subscribe(owner)
    assert assign(item, owner, owner) == []


@pytest.mark.django_db
def test_created_already_assigned_over_the_api(clients, project, owner, pilot):
    """The v1 create sends `assignees`; the assignee is subscribed, gets an inbox row and a push."""
    token = APIToken.objects.create(user=pilot, label="Pilot", token="pilot-token-for-push")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    subscribe(owner)
    url = f"/api/v1/workspaces/{project.workspace.slug}/projects/{project.id}/work-items/"
    with pipeline() as sent:
        response = client.post(url, {"name": "Born assigned", "assignees": [str(owner.id)]}, format="json")
    assert response.status_code == 201, response.data

    issue_id = response.data["id"]
    assert IssueSubscriber.objects.filter(issue_id=issue_id, subscriber=owner).exists()
    assert Notification.objects.filter(entity_identifier=issue_id, receiver=owner).exists()
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · Needs you: {pilot.display_name} assigned you")]


def mention(user):
    return (
        f'<p>hey <mention-component entity_identifier="{user.id}" entity_name="user_mention"></mention-component></p>'
    )


@pytest.mark.django_db(transaction=True)
def test_mention_in_description_is_needs_you(item, owner, pilot):
    """Default preferences; transactional, so a failing email-log write after the inbox rows is seen."""
    subscribe(owner)
    sent = run(
        "issue.activity.updated", item, pilot, {"description_html": mention(owner)}, {"description_html": "<p></p>"}
    )
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · {pilot.display_name} mentioned you")]


@pytest.mark.django_db(transaction=True)
def test_created_assigned_with_a_mention_is_needs_you(clients, project, owner, pilot):
    token = APIToken.objects.create(user=pilot, label="Pilot", token="pilot-token-for-push")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    subscribe(owner)
    url = f"/api/v1/workspaces/{project.workspace.slug}/projects/{project.id}/work-items/"
    data = {"name": "Born assigned", "assignees": [str(owner.id)], "description_html": mention(owner)}
    with pipeline() as sent:
        response = client.post(url, data, format="json")
    assert response.status_code == 201, response.data
    assert [u for u, _ in sent] == [owner.id]


@pytest.mark.django_db
def test_created_with_the_project_default_assignee(clients, project, owner, pilot):
    """No assignees in the request: the project default is tracked like an explicit assignee."""
    project.default_assignee = owner
    project.save()
    token = APIToken.objects.create(user=pilot, label="Pilot", token="pilot-token-for-push")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    subscribe(owner)
    url = f"/api/v1/workspaces/{project.workspace.slug}/projects/{project.id}/work-items/"
    with pipeline() as sent:
        response = client.post(url, {"name": "Default assignee"}, format="json")
    assert response.status_code == 201, response.data

    issue_id = response.data["id"]
    assert IssueAssignee.objects.filter(issue_id=issue_id, assignee=owner).exists()
    assert IssueSubscriber.objects.filter(issue_id=issue_id, subscriber=owner).exists()
    assert Notification.objects.filter(entity_identifier=issue_id, receiver=owner).exists()
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · Needs you: {pilot.display_name} assigned you")]


@pytest.mark.django_db
def test_mention_rows_queue_a_push_without_activities(item, owner, pilot):
    """A repeat description edit by the same actor adds no activity row, only mention rows."""
    row = Notification(receiver_id=owner.id, sender=push.MENTIONED)
    with mock.patch.object(push.send_push, "delay") as queued:
        push.enqueue(item.id, pilot.id, [], [row])
    assert queued.call_args.kwargs["mentioned"] == [str(owner.id)]
    assert queued.call_args.kwargs["activities"] == []


def comment_on(item, actor, comment_html):
    comment = IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=actor, comment_html=comment_html
    )
    return run("comment.activity.created", item, actor, {"comment_html": comment_html, "id": str(comment.id)})


@pytest.mark.django_db
def test_comment_on_assigned_item_carries_its_first_sentence(item, owner, pilot):
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    subscribe(owner)
    sent = comment_on(item, pilot, "<p>Plan is ready. Approve it when you can.</p><p>Second paragraph.</p>")
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · {pilot.display_name}: Plan is ready.")]
    assert sent[0][1]["icon"] == "/push/comment.png"
    assert sent[0][1]["silent"] is False


@pytest.mark.django_db(transaction=True)
def test_mention_in_a_comment_carries_the_comment(item, owner, pilot):
    subscribe(owner)
    sent = comment_on(item, pilot, f"<p>Can you check this? {mention(owner)[3:-4]}</p>")
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · {pilot.display_name}: Can you check this?")]


@pytest.mark.django_db(transaction=True)
def test_mention_added_by_editing_a_comment_carries_the_comment(item, owner, pilot):
    comment = IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=pilot, comment_html="<p>Draft</p>"
    )
    subscribe(owner)
    edited = f"<p>Can you check this? {mention(owner)[3:-4]}</p>"
    IssueComment.objects.filter(pk=comment.pk).update(comment_html=edited)
    sent = run(
        "comment.activity.updated",
        item,
        pilot,
        {"comment_html": edited},
        {"comment_html": "<p>Draft</p>", "id": str(comment.id)},
    )
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · {pilot.display_name}: Can you check this?")]


@pytest.mark.django_db
def test_a_mention_reads_as_the_name(item, owner, pilot):
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    subscribe(owner)
    sent = comment_on(item, pilot, f"<p>{mention(pilot)[3:-4]} please look.</p>")
    assert [d["body"] for _, d in sent] == [f"PU-1 · {pilot.display_name}: hey @{pilot.display_name} please look."]


@pytest.mark.django_db
def test_comment_with_no_text_falls_back_to_commented(item, owner, pilot):
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    subscribe(owner)
    sent = comment_on(item, pilot, "<p></p>")
    assert [d["body"] for _, d in sent] == [f"PU-1 · {pilot.display_name} commented"]


# ---------------------------------------------------------------- Finished


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Done", "Cancelled"])
def test_finished_goes_to_the_creator(item, owner, pilot, name):
    subscribe(owner)
    sent = move(item, pilot, name)
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · {name} by {pilot.display_name}")]


@pytest.mark.django_db
def test_finished_goes_to_every_follower_but_the_actor(workspace, project, item, owner, pilot):
    follower = add_member(workspace, project, "follower@example.com")
    for user in (follower, pilot):
        IssueSubscriber.objects.create(issue=item, subscriber=user, project=project, workspace=workspace)
        subscribe(user)
    subscribe(owner)
    PushSettings.objects.create(user=follower, lead_finished=False)  # a follower is under Finished, not the lead switch
    sent = move(item, pilot, "Done")
    assert sorted(u for u, _ in sent) == sorted([owner.id, follower.id])
    assert {d["body"] for _, d in sent} == {f"PU-1 · Done by {pilot.display_name}"}


@pytest.mark.django_db
def test_follower_with_finished_off_gets_nothing(workspace, project, item, owner, pilot):
    follower = add_member(workspace, project, "follower@example.com")
    IssueSubscriber.objects.create(issue=item, subscriber=follower, project=project, workspace=workspace)
    subscribe(follower)
    PushSettings.objects.create(user=follower, finished=False)
    assert move(item, pilot, "Done") == []


@pytest.mark.django_db
def test_in_progress_sends_nothing(item, owner, pilot):
    subscribe(owner)
    assert move(item, pilot, "In Progress") == []


@pytest.mark.django_db
def test_own_move_to_done_sends_nothing(item, owner):
    subscribe(owner)
    assert move(item, owner, "Done") == []


@pytest.mark.django_db
def test_project_lead_gets_finished_without_subscribing(workspace, project, item, owner, pilot):
    lead = add_member(workspace, project, "lead@example.com")
    project.project_lead = lead
    project.save()
    subscribe(lead)
    assert not IssueSubscriber.objects.filter(issue=item, subscriber=lead).exists()
    assert [u for u, _ in move(item, pilot, "Done")] == [lead.id]


@pytest.mark.django_db
def test_lead_switch_off_stops_only_the_lead_push(workspace, project, item, owner, pilot):
    lead = add_member(workspace, project, "lead@example.com")
    project.project_lead = lead
    project.save()
    subscribe(lead)
    subscribe(owner)
    PushSettings.objects.create(user=lead, lead_finished=False)
    PushSettings.objects.create(user=owner, lead_finished=False)  # owner gets it as creator, not lead
    assert [u for u, _ in move(item, pilot, "Done")] == [owner.id]


@pytest.mark.django_db
def test_creator_who_leads_is_under_the_finished_switch(project, item, owner, pilot):
    project.project_lead = owner
    project.save()
    subscribe(owner)
    PushSettings.objects.create(user=owner, lead_finished=False)
    assert [u for u, _ in move(item, pilot, "Done")] == [owner.id]


# ---------------------------------------------------------------- what a push shows


def step(item, title, actor, status="pending", order=1):
    return WorkItemStep.objects.create(
        issue=item,
        project=item.project,
        workspace=item.workspace,
        title=title,
        actor=actor,
        status=status,
        sort_order=order,
    )


@pytest.mark.django_db
def test_needs_you_names_the_receivers_current_step(item, owner, pilot):
    step(item, "Plan", pilot, status="done", order=1)
    step(item, "Approve plan", owner, order=2)
    subscribe(owner)
    ((_, data),) = assign(item, pilot, owner)
    assert data["body"] == "PU-1 · Needs you: Approve plan"
    assert (data["icon"], data["badge"], data["silent"]) == ("/push/needs-you.png", "/push/badge.png", False)


@pytest.mark.django_db
def test_needs_you_without_a_step_of_yours_says_who_assigned(item, owner, pilot):
    step(item, "Build", pilot)
    step(item, "Approve plan", owner, order=2)
    subscribe(owner)
    assert [d["body"] for _, d in assign(item, pilot, owner)] == [
        f"PU-1 · Needs you: {pilot.display_name} assigned you"
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Done", "Cancelled"])
def test_finished_carries_the_closing_comments_first_line_and_is_silent(item, owner, pilot, name):
    IssueComment.objects.create(
        issue=item,
        project=item.project,
        workspace=item.workspace,
        actor=pilot,
        comment_html="<p>Shipped in v1.4.3 and checked live.</p><ul><li>details</li></ul>",
    )
    subscribe(owner)
    ((_, data),) = move(item, pilot, name)
    assert data["body"] == f"PU-1 · {name}: Shipped in v1.4.3 and checked live."
    assert (data["icon"], data["silent"]) == ("/push/done.png", True)


@pytest.mark.django_db
def test_finished_ignores_an_old_or_someone_elses_comment(item, owner, pilot):
    old = IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=pilot, comment_html="<p>Old news.</p>"
    )
    IssueComment.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=1))
    IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=owner, comment_html="<p>Mine.</p>"
    )
    subscribe(owner)
    assert [d["body"] for _, d in move(item, pilot, "Done")] == [f"PU-1 · Done by {pilot.display_name}"]


@pytest.mark.django_db
def test_finished_ignores_a_comment_after_the_state_change(item, owner, pilot):
    later = IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=pilot, comment_html="<p>Afterthought.</p>"
    )
    IssueComment.objects.filter(pk=later.pk).update(created_at=timezone.now() + timedelta(minutes=1))
    subscribe(owner)
    assert [d["body"] for _, d in move(item, pilot, "Done")] == [f"PU-1 · Done by {pilot.display_name}"]


@pytest.mark.django_db
def test_agent_suffix_is_dropped_from_the_actor(item, owner, pilot):
    User.objects.filter(pk=pilot.pk).update(display_name="Pilot (agent)")
    pilot.refresh_from_db()
    subscribe(owner)
    assert [d["body"] for _, d in assign(item, pilot, owner)] == ["PU-1 · Needs you: Pilot assigned you"]


@pytest.mark.django_db
def test_long_name_and_comment_are_cut_at_a_word_with_the_identifier_first(item, owner, pilot):
    Issue.objects.filter(pk=item.pk).update(name="word " * 50)
    item.refresh_from_db()
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    subscribe(owner)
    ((_, data),) = comment_on(item, pilot, "<p>" + "longword " * 40 + "end.</p>")
    assert data["title"].endswith("word…") and len(data["title"]) <= push.LIMIT
    assert data["body"].startswith(f"PU-1 · {pilot.display_name}: longword")
    assert data["body"].endswith("longword…") and len(data["body"]) <= push.LIMIT


@pytest.mark.django_db(transaction=True)
def test_the_description_is_never_in_a_push(item, owner, pilot):
    Issue.objects.filter(pk=item.pk).update(description_html="<p>secret description</p>")
    item.refresh_from_db()
    subscribe(owner)
    sent = assign(item, pilot, owner) + move(item, pilot, "Done")
    sent += run(
        "issue.activity.updated", item, pilot, {"description_html": mention(owner)}, {"description_html": "<p></p>"}
    )
    assert len(sent) == 3
    assert all("secret" not in json.dumps(data) for _, data in sent)


@pytest.mark.parametrize(
    "text, limit, expected",
    [
        ("short", 200, "short"),
        ("a" * 200, 200, "a" * 200),
        ("one two three", 10, "one two…"),
        ("x" * 20, 10, "x" * 9 + "…"),
        ("  spaced   out  ", 200, "spaced out"),
    ],
)
def test_cut(text, limit, expected):
    assert push.cut(text, limit) == expected


def test_first_sentence_reads_only_the_first_block():
    assert push.first_sentence("<p>Hi &amp; bye! More.</p><p>Next</p>") == "Hi & bye!"
    assert push.first_sentence("<p>v1.4.3 shipped</p>") == "v1.4.3 shipped"
    assert push.first_sentence("<p></p>") == ""


@pytest.mark.parametrize(
    "comment_html, expected",
    [
        ("<p>Use a flag, e.g. --dry-run. Then ship.</p>", "Use a flag, e.g. --dry-run."),
        ("<p>Tabs vs. spaces: tabs. Done.</p>", "Tabs vs. spaces: tabs."),
        ("<p>1. Approve the plan. 2. Merge.</p>", "1. Approve the plan."),
        ("<p>Line one\nstill line one. Next.</p>", "Line one still line one."),
        ("<p>Two options: 1. Redis. 2. Memory.</p>", "Two options: 1. Redis."),
        ("<p>Tests passed: 67. Deploying now.</p>", "Tests passed: 67."),
        ("<p>Exit code: 1. Retrying.</p>", "Exit code: 1."),
        ("<p>Open items: 0. Ready to merge.</p>", "Open items: 0."),
        ("<p>Fixed in version: 2024. Please check.</p>", "Fixed in version: 2024."),
        ("<p>We need logs, metrics, etc. The rest can wait.</p>", "We need logs, metrics, etc."),
        ("<p>Logs, metrics, etc. and more. Then ship.</p>", "Logs, metrics, etc. and more."),
    ],
)
def test_first_sentence_skips_abbreviations_list_numbers_and_source_newlines(comment_html, expected):
    assert push.first_sentence(comment_html) == expected


def test_a_code_block_keeps_its_lines():
    assert push.lines('<pre\nclass="x"><code>$ ls</code></pre>') == ["$ ls"]
    assert push.lines("<pre><code>a < b\nc > d</code></pre>") == ["a < b", "c > d"]
    assert push.lines("<pre><code>$ make test\nFAILED 3\nFAILED 4</code></pre><p>Fixed.</p>") == [
        "$ make test",
        "FAILED 3",
        "FAILED 4",
        "Fixed.",
    ]


@pytest.mark.django_db
def test_a_mention_sits_flush_against_punctuation(pilot):
    tag = f'<mention-component entity_identifier="{pilot.id}" entity_name="user_mention"></mention-component>'
    name = pilot.display_name
    assert push.lines(f"<p>Waiting on {tag}. ({tag}) {tag}, check {tag}'s note.</p>") == [
        f"Waiting on @{name}. (@{name}) @{name}, check @{name}'s note."
    ]


@pytest.mark.django_db
def test_a_mention_with_a_malformed_id_reads_someone():
    bad = "g" * 8 + "-0000-0000-0000-" + "0" * 12
    tag = f'<mention-component entity_identifier="{bad}" entity_name="user_mention"></mention-component>'
    assert push.lines(f"<p>Over to {tag}.</p>") == ["Over to @someone."]


# ---------------------------------------------------------------- switches, keys, failures


@pytest.mark.django_db
def test_kind_switched_off_sends_nothing(item, owner, pilot):
    subscribe(owner)
    PushSettings.objects.create(user=owner, needs_you=False, finished=False)
    assert assign(item, pilot, owner) == []
    assert move(item, pilot, "Done") == []


@pytest.mark.django_db
def test_first_kind_switched_on_is_sent(item, owner, pilot):
    """Needs you off, Finished on: assigning the creator and moving to Done in one update sends Finished."""
    subscribe(owner)
    PushSettings.objects.create(user=owner, needs_you=False)
    old, done = item.state_id, state(item.project, "Done")
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    Issue.objects.filter(pk=item.pk).update(state=done)
    sent = run(
        "issue.activity.updated",
        item,
        pilot,
        {"assignee_ids": [str(owner.id)], "state_id": str(done.id)},
        {"assignee_ids": [], "state_id": str(old)},
    )
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"PU-1 · Done by {pilot.display_name}")]


@pytest.mark.django_db
def test_lead_who_created_with_finished_off_gets_nothing(project, item, owner, pilot):
    """The lead switch covers only items the lead neither created nor follows."""
    project.project_lead = owner
    project.save()
    subscribe(owner)
    PushSettings.objects.create(user=owner, finished=False)
    assert move(item, pilot, "Done") == []


@pytest.mark.django_db
def test_every_device_of_the_receiver_gets_one(item, owner, pilot):
    subscribe(owner, 1)
    subscribe(owner, 2)
    assert len(assign(item, pilot, owner)) == 2


@pytest.mark.django_db
def test_no_vapid_keys_means_no_send(item, owner, pilot, monkeypatch):
    monkeypatch.delenv("VAPID_PRIVATE_KEY")
    subscribe(owner)
    with mock.patch.object(push.send_push, "delay") as queued:
        push.enqueue(item.id, pilot.id, [{"field": "assignees", "new_identifier": str(owner.id)}], [])
    assert not queued.called
    assert assign(item, pilot, owner) == []


@pytest.mark.django_db
def test_queue_failure_keeps_the_inbox(item, owner, pilot):
    with mock.patch.object(push.send_push, "delay", side_effect=RuntimeError("broker down")):
        with mock.patch.object(notifications, "delay", side_effect=lambda **kw: notifications(**kw)):
            issue_activity(
                type="issue.activity.updated",
                requested_data=json.dumps({"assignee_ids": [str(owner.id)]}),
                current_instance=json.dumps({"assignee_ids": []}),
                issue_id=str(item.id),
                actor_id=str(pilot.id),
                project_id=str(item.project_id),
                epoch=int(time.time()),
                notification=True,
            )
    assert Notification.objects.filter(entity_identifier=item.id, receiver=owner).exists()


def webpush_error(code):
    from pywebpush import WebPushException

    return WebPushException("push service said no", response=mock.Mock(status_code=code))


@pytest.mark.django_db
@pytest.mark.parametrize("code", [404, 410])
def test_gone_deletes_the_subscription(owner, code):
    sub = subscribe(owner)
    with mock.patch("pywebpush.webpush", side_effect=webpush_error(code)):
        push.deliver(sub, {"title": "t"}, push.vapid())
    assert not PushSubscription.objects.filter(pk=sub.pk).exists()


@pytest.mark.django_db
def test_other_failure_keeps_the_subscription_and_hides_the_key(owner):
    sub = subscribe(owner)
    with mock.patch.object(push, "logger") as logger:
        with mock.patch("pywebpush.webpush", side_effect=webpush_error(500)):
            push.deliver(sub, {"title": "t"}, push.vapid())
        with mock.patch("pywebpush.webpush", side_effect=ValueError(KEYS["VAPID_PRIVATE_KEY"])):
            push.deliver(sub, {"title": "t"}, push.vapid())
    assert PushSubscription.objects.filter(pk=sub.pk).exists()
    logged = str(logger.mock_calls)
    assert "fcm.googleapis.com" in logged
    assert KEYS["VAPID_PRIVATE_KEY"] not in logged and str(owner.id) not in logged


@pytest.mark.django_db
def test_send_uses_ttl_and_fresh_claims(owner):
    sub = subscribe(owner)
    with mock.patch("pywebpush.webpush") as webpush:
        push.deliver(sub, {"title": "t"}, push.vapid())
        push.deliver(sub, {"title": "t"}, push.vapid())
    first, second = (c.kwargs for c in webpush.call_args_list)
    assert first["ttl"] == push.TTL and first["timeout"] == push.TIMEOUT
    assert first["vapid_private_key"] == KEYS["VAPID_PRIVATE_KEY"]
    assert first["vapid_claims"] is not second["vapid_claims"]
    sub.refresh_from_db()
    assert sub.last_success_at is not None


def real_keys():
    """A browser's p256dh/auth and a VAPID private key, so the real webpush runs."""
    import base64
    import os as _os

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    browser = ec.generate_private_key(ec.SECP256R1()).public_key()
    point = browser.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    server = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big")
    return b64(point), b64(_os.urandom(16)), b64(server)


@pytest.mark.django_db
def test_redirect_is_not_followed(owner):
    import requests

    p256dh, auth, private = real_keys()
    sub = PushSubscription.objects.create(user=owner, endpoint=FCM + "x", p256dh=p256dh, auth=auth)
    hosts = []

    def answer(adapter, request, **kwargs):
        hosts.append(request.url)
        response = requests.Response()
        response.status_code, response.url, response.request = 307, request.url, request
        response.headers["Location"] = "http://127.0.0.1:8000/internal"
        return response

    with mock.patch("requests.adapters.HTTPAdapter.send", autospec=True, side_effect=answer):
        push.deliver(sub, {"title": "t"}, (KEYS["VAPID_PUBLIC_KEY"], private, KEYS["VAPID_SUBJECT"]))
    assert hosts == [FCM + "x"]
    sub.refresh_from_db()
    assert sub.last_success_at is None


@pytest.mark.django_db
def test_stored_endpoint_off_the_list_is_never_contacted(owner):
    sub = PushSubscription.objects.create(
        user=owner, endpoint="https://elsewhere.example\\@fcm.googleapis.com/x", p256dh="p", auth="a"
    )
    with mock.patch("pywebpush.webpush") as webpush:
        push.deliver(sub, {"title": "t"}, push.vapid())
    assert not webpush.called


# ---------------------------------------------------------------- routes

SUBS = "/api/users/me/push/subscriptions/"


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def body(endpoint):
    return {"endpoint": endpoint, "keys": {"p256dh": "p", "auth": "a"}}


@pytest.mark.django_db
def test_config_serves_only_the_public_key(owner, monkeypatch):
    response = client_for(owner).get("/api/users/me/push/config/")
    assert response.json() == {"enabled": True, "public_key": KEYS["VAPID_PUBLIC_KEY"]}
    monkeypatch.delenv("VAPID_SUBJECT")
    assert client_for(owner).get("/api/users/me/push/config/").json() == {"enabled": False, "public_key": None}


@pytest.mark.django_db
def test_routes_need_a_login():
    assert APIClient().post(SUBS, body(FCM + "x"), format="json").status_code in (401, 403)


@pytest.mark.django_db
def test_subscriptions_are_the_callers_own(workspace, project, owner, pilot):
    endpoint = FCM + "device"
    assert client_for(owner).post(SUBS, body(endpoint), format="json").status_code == 204
    assert PushSubscription.objects.get(endpoint=endpoint).user == owner
    assert client_for(owner).get(SUBS).json() == {"endpoints": [endpoint]}
    assert client_for(pilot).get(SUBS).json() == {"endpoints": []}

    # someone else can't remove it
    client_for(pilot).delete(SUBS, {"endpoint": endpoint}, format="json")
    assert PushSubscription.objects.filter(endpoint=endpoint, user=owner).exists()

    # the same browser signed in as someone else moves to them
    client_for(pilot).post(SUBS, body(endpoint), format="json")
    assert PushSubscription.objects.get(endpoint=endpoint).user == pilot

    client_for(pilot).delete(SUBS, {"endpoint": endpoint}, format="json")
    assert not PushSubscription.objects.filter(endpoint=endpoint).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", [FCM + "x", "https://jmt17.google.com/fcm/send/x"])
def test_push_service_endpoints_are_accepted(owner, endpoint):
    assert client_for(owner).post(SUBS, body(endpoint), format="json").status_code == 204


@pytest.mark.django_db
@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/x",
        "https://example.com/x",
        "https://10.0.0.1/x",
        "https://elsewhere.example\\@fcm.googleapis.com/x",
        "https://elsewhere.example@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com\\.elsewhere.example/x",
        "https://fcm.googleapis.com /x",
        "https://evilfcm.googleapis.com.example/x",
    ],
)
def test_only_push_service_endpoints(owner, endpoint):
    assert client_for(owner).post(SUBS, body(endpoint), format="json").status_code == 400
    assert not PushSubscription.objects.exists()


@pytest.mark.django_db
def test_settings_default_on_and_patch(project, owner, pilot):
    url = "/api/users/me/push/settings/"
    assert client_for(pilot).get(url).json() == {
        "needs_you": True,
        "finished": True,
        "lead_finished": True,
        "leads_projects": False,
    }
    project.project_lead = pilot
    project.save()
    response = client_for(pilot).patch(url, {"finished": False}, format="json")
    assert response.json() == {"needs_you": True, "finished": False, "lead_finished": True, "leads_projects": True}
    assert PushSettings.objects.get(user=pilot).finished is False
    assert not PushSettings.objects.filter(user=owner).exists()
