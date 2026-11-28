# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Web Push for "Needs you" and "Finished" events; see FORK.md, Web Push."""

import json
import logging
import os
from urllib.parse import urlparse

import requests

from celery import shared_task
from django.utils import timezone
from urllib3.util import parse_url

from plane.db.models import Issue, IssueAssignee, IssueSubscriber, ProjectMember, State, User
from plane.ext.models import PushSettings, PushSubscription

logger = logging.getLogger("plane.worker")

MENTIONED = "in_app:issue_activities:mentioned"
NEEDS_YOU, FINISHED, LEAD_FINISHED = "needs_you", "finished", "lead_finished"
FINISHED_GROUPS = ("completed", "cancelled")
TTL = 24 * 60 * 60
TIMEOUT = 10
# browsers' push services; the server POSTs to the endpoint, so no other host is accepted
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "jmt17.google.com",  # Chrome Beta, Dev, Canary and Linux Chromium
    "push.services.mozilla.com",
    "notify.windows.com",
    "push.apple.com",
)


def vapid():
    """(public, private, subject), or None when push is not configured."""
    keys = tuple(
        os.environ.get(name, "").strip() for name in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT")
    )
    return keys if all(keys) else None


def push_host(endpoint):
    """The push service host the sender will connect to, or None if it isn't one of PUSH_HOSTS."""
    # no userinfo, backslash, whitespace or port: parsers then agree on the host
    if (
        not isinstance(endpoint, str)
        or any(c in endpoint for c in "@\\")
        or any(c.isspace() or ord(c) < 32 for c in endpoint)
    ):
        return None
    try:
        parsed, sent = urlparse(endpoint), parse_url(endpoint)
        port = parsed.port
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or port is not None
        or host != (sent.host or "").lower()
        or not any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)
    ):
        return None
    return host


class NoRedirects(requests.Session):
    """A 3xx is returned as the answer, so a push service can't send the worker elsewhere."""

    def request(self, *args, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(*args, **kwargs)


def enqueue(issue_id, actor_id, activities, notifications):
    """Called after notification rows are saved; never raises, and only queues work."""
    try:
        if vapid() is None:
            return
        # a repeat description edit adds no activity, but its mention rows still count
        mentioned = sorted({str(n.receiver_id) for n in notifications if n.sender == MENTIONED})
        activities = [
            {"field": a.get("field"), "verb": a.get("verb"), "new_identifier": a.get("new_identifier")}
            for a in activities or []
            if str((a.get("issue_detail") or {}).get("id", issue_id)) == str(issue_id)
        ]
        if activities or mentioned:
            send_push.delay(issue_id=str(issue_id), actor_id=str(actor_id), activities=activities, mentioned=mentioned)
    except Exception:
        logger.exception("push: could not queue")


def classify(issue, actor_id, activities, mentioned):
    """{receiver_id: [(kind, event line), ...]} in priority order; never the actor."""
    members = {
        str(m)
        for m in ProjectMember.objects.filter(project_id=issue.project_id, is_active=True).values_list(
            "member_id", flat=True
        )
    }
    out = {}

    def add(receiver, kind, line):
        receiver = str(receiver) if receiver else None
        if receiver and receiver != str(actor_id) and receiver in members:
            out.setdefault(receiver, []).append((kind, line))

    for activity in activities:
        if activity.get("field") == "assignees" and activity.get("new_identifier"):
            add(activity["new_identifier"], NEEDS_YOU, "assigned you")
    for receiver in mentioned:
        add(receiver, NEEDS_YOU, "mentioned you")
    for activity in activities:
        field, verb = activity.get("field"), activity.get("verb")
        if field == "comment" and verb == "created":
            for assignee in IssueAssignee.objects.filter(issue=issue).values_list("assignee_id", flat=True):
                add(assignee, NEEDS_YOU, "commented")
        elif field == "state" and activity.get("new_identifier"):
            state = State.objects.filter(pk=activity["new_identifier"], project_id=issue.project_id).first()
            if state and state.group in FINISHED_GROUPS:
                line = f"moved it to {state.name}"
                add(issue.created_by_id, FINISHED, line)
                for follower in IssueSubscriber.objects.filter(issue=issue).values_list("subscriber_id", flat=True):
                    add(follower, FINISHED, line)
                # a lead who created or follows is under the Finished switch only
                lead = str(issue.project.project_lead_id or "")
                if FINISHED not in (kind for kind, _ in out.get(lead, [])):
                    add(lead, LEAD_FINISHED, line)
    return out


@shared_task
def send_push(issue_id, actor_id, activities, mentioned):
    try:
        keys = vapid()
        issue = Issue.objects.select_related("project", "workspace").filter(pk=issue_id).first()
        if keys is None or issue is None:
            return
        receivers = classify(issue, actor_id, activities, mentioned)
        if not receivers:
            return
        wanted = {str(s.user_id): s for s in PushSettings.objects.filter(user_id__in=receivers)}
        actor = User.objects.filter(pk=actor_id).first()
        name = actor.display_name if actor else "Someone"
        for receiver, candidates in receivers.items():
            # the first kind the receiver has on; one push per receiver
            line = next((line for kind, line in candidates if getattr(wanted.get(receiver), kind, True)), None)
            if line is None:
                continue
            for subscription in PushSubscription.objects.filter(user_id=receiver):
                deliver(subscription, payload(issue, f"{name} {line}"), keys)
    except Exception:
        logger.exception("push: send failed")


def payload(issue, line):
    ident = f"{issue.project.identifier}-{issue.sequence_id}"
    return {
        "title": f"{ident} {issue.name}"[:200],
        "body": line[:200],
        "url": f"/{issue.workspace.slug}/browse/{ident}/",
        "tag": str(issue.id),
    }


def deliver(subscription, data, keys):
    from pywebpush import WebPushException, webpush

    host = push_host(subscription.endpoint)
    if host is None:
        logger.warning("push: subscription %s is not a push service endpoint, skipped", subscription.pk)
        return
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=json.dumps(data),
            vapid_private_key=keys[1],
            vapid_claims={"sub": keys[2]},  # fresh dict: pywebpush adds aud and exp to it
            ttl=TTL,
            timeout=TIMEOUT,
            headers={"Urgency": "high"},
            requests_session=NoRedirects(),
        )
    except WebPushException as error:
        code = getattr(error.response, "status_code", None)
        if code in (404, 410):
            subscription.delete()
            logger.info("push: %s gone (%s), subscription removed", host, code)
        else:
            logger.warning("push: %s refused (%s)", host, code)
        return
    except Exception as error:
        logger.warning("push: %s failed (%s)", host, type(error).__name__)
        return
    PushSubscription.objects.filter(pk=subscription.pk).update(last_success_at=timezone.now())
