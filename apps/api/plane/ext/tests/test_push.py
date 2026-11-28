# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Web Push: who gets a push for which event, the send, and the user's routes."""

import json
import time
from contextlib import contextmanager
from unittest import mock

import pytest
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
    UserNotificationPreference,
    WorkspaceMember,
)
from plane.ext import push
from plane.ext.models import PushSettings, PushSubscription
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
    assert data["title"] == "PU-1 Ship push"
    assert data["body"] == f"{pilot.display_name} assigned you"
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
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"{pilot.display_name} assigned you")]


@pytest.mark.django_db
def test_mention_in_description_is_needs_you(item, owner, pilot):
    # upstream writes the mention email log with the wrong receiver; keep email off here
    UserNotificationPreference.objects.filter(user=owner).update(mention=False)
    subscribe(owner)
    html = (
        f'<p>hey <mention-component entity_identifier="{owner.id}" entity_name="user_mention"></mention-component></p>'
    )
    sent = run("issue.activity.updated", item, pilot, {"description_html": html}, {"description_html": "<p></p>"})
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"{pilot.display_name} mentioned you")]


@pytest.mark.django_db
def test_mention_rows_queue_a_push_without_activities(item, owner, pilot):
    """A repeat description edit by the same actor adds no activity row, only mention rows."""
    row = Notification(receiver_id=owner.id, sender=push.MENTIONED)
    with mock.patch.object(push.send_push, "delay") as queued:
        push.enqueue(item.id, pilot.id, [], [row])
    assert queued.call_args.kwargs["mentioned"] == [str(owner.id)]
    assert queued.call_args.kwargs["activities"] == []


@pytest.mark.django_db
def test_comment_on_assigned_item_is_needs_you_without_the_body(item, owner, pilot):
    IssueAssignee.objects.create(issue=item, assignee=owner, project=item.project, workspace=item.workspace)
    IssueSubscriber.objects.create(issue=item, subscriber=owner, project=item.project, workspace=item.workspace)
    subscribe(owner)
    comment = IssueComment.objects.create(
        issue=item, project=item.project, workspace=item.workspace, actor=pilot, comment_html="<p>secret plan</p>"
    )
    sent = run(
        "comment.activity.created",
        item,
        pilot,
        {"comment_html": "<p>secret plan</p>", "id": str(comment.id)},
    )
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"{pilot.display_name} commented")]
    assert "secret" not in json.dumps(sent[0][1])


# ---------------------------------------------------------------- Finished


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Done", "Cancelled"])
def test_finished_goes_to_the_creator(item, owner, pilot, name):
    subscribe(owner)
    sent = move(item, pilot, name)
    assert [(u, d["body"]) for u, d in sent] == [(owner.id, f"{pilot.display_name} moved it to {name}")]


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
    assert {d["body"] for _, d in sent} == {f"{pilot.display_name} moved it to Done"}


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


# ---------------------------------------------------------------- switches, keys, failures


@pytest.mark.django_db
def test_kind_switched_off_sends_nothing(item, owner, pilot):
    subscribe(owner)
    PushSettings.objects.create(user=owner, needs_you=False, finished=False)
    assert assign(item, pilot, owner) == []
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

    # someone else can't remove it
    client_for(pilot).delete(SUBS, {"endpoint": endpoint}, format="json")
    assert PushSubscription.objects.filter(endpoint=endpoint, user=owner).exists()

    # the same browser signed in as someone else moves to them
    client_for(pilot).post(SUBS, body(endpoint), format="json")
    assert PushSubscription.objects.get(endpoint=endpoint).user == pilot

    client_for(pilot).delete(SUBS, {"endpoint": endpoint}, format="json")
    assert not PushSubscription.objects.filter(endpoint=endpoint).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ["http://fcm.googleapis.com/x", "https://example.com/x", "https://10.0.0.1/x"])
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
