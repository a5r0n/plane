# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Web Push for "Needs you" and "Finished" events; see FORK.md, Web Push."""

import html
import json
import logging
import os
import re
import uuid
from datetime import timedelta
from urllib.parse import urlparse

import requests

from celery import shared_task
from django.utils import timezone
from django.utils.html import strip_tags
from urllib3.util import parse_url

from plane.db.models import (
    Issue,
    IssueActivity,
    IssueAssignee,
    IssueComment,
    IssueSubscriber,
    ProjectMember,
    State,
    User,
)
from plane.ext.models import PushSettings, PushSubscription, WorkItemStep

logger = logging.getLogger("plane.worker")

MENTIONED = "in_app:issue_activities:mentioned"
NEEDS_YOU, FINISHED, LEAD_FINISHED = "needs_you", "finished", "lead_finished"
FINISHED_GROUPS = ("completed", "cancelled")
TTL = 24 * 60 * 60
LIMIT = 200
# a comment the actor posted this long before finishing the item is its closing comment
CLOSING_WINDOW = timedelta(minutes=10)
ICONS = {"needs_you": "/push/needs-you.png", "comment": "/push/comment.png", "finished": "/push/done.png"}
BADGE = "/push/badge.png"
BLOCK = re.compile(r"<\s*/?\s*(p|div|li|h[1-6]|br|blockquote|pre|tr|ul|ol)\b[^>]*>", re.I)
MENTION = re.compile(
    r"<mention-component\b[^>]*\bentity_identifier=[\"']([^\"']+)[\"'][^>]*>(?:\s*</mention-component\s*>)?", re.I
)
PRE = re.compile(r"(<pre\b[^>]*>.*?</pre\s*>)", re.I | re.S)
TAG_OR_NEWLINE = re.compile(r"</?[A-Za-z][^>]*>|\n")
END = re.compile(r"[.!?]+(?=\s|$)")
# a period after these doesn't end a sentence
ABBREVIATIONS = {"e.g", "i.e", "vs", "cf", "etc", "approx"}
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
    """{receiver_id: [(kind, event), ...]} in priority order; never the actor.

    An event is ("assigned", None), ("mentioned", comment id or None), ("commented", comment id)
    or ("finished", state name).
    """
    members = {
        str(m)
        for m in ProjectMember.objects.filter(project_id=issue.project_id, is_active=True).values_list(
            "member_id", flat=True
        )
    }
    out = {}

    def add(receiver, kind, event):
        receiver = str(receiver) if receiver else None
        if receiver and receiver != str(actor_id) and receiver in members:
            out.setdefault(receiver, []).append((kind, event))

    # a mention comes from a new comment or an edited one
    comment = next(
        (
            a.get("new_identifier")
            for a in activities
            if a.get("field") == "comment" and a.get("verb") in ("created", "updated")
        ),
        None,
    )
    for activity in activities:
        if activity.get("field") == "assignees" and activity.get("new_identifier"):
            add(activity["new_identifier"], NEEDS_YOU, ("assigned", None))
    for receiver in mentioned:
        add(receiver, NEEDS_YOU, ("mentioned", comment))
    for activity in activities:
        field, verb = activity.get("field"), activity.get("verb")
        if field == "comment" and verb == "created":
            for assignee in IssueAssignee.objects.filter(issue=issue).values_list("assignee_id", flat=True):
                add(assignee, NEEDS_YOU, ("commented", activity.get("new_identifier")))
        elif field == "state" and activity.get("new_identifier"):
            state = State.objects.filter(pk=activity["new_identifier"], project_id=issue.project_id).first()
            if state and state.group in FINISHED_GROUPS:
                event = ("finished", state.name)
                add(issue.created_by_id, FINISHED, event)
                for follower in IssueSubscriber.objects.filter(issue=issue).values_list("subscriber_id", flat=True):
                    add(follower, FINISHED, event)
                # a lead who created or follows is under the Finished switch only
                lead = str(issue.project.project_lead_id or "")
                if FINISHED not in (kind for kind, _ in out.get(lead, [])):
                    add(lead, LEAD_FINISHED, event)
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
        name = actor_name(actor)
        for receiver, candidates in receivers.items():
            # the first kind the receiver has on; one push per receiver
            event = next((event for kind, event in candidates if getattr(wanted.get(receiver), kind, True)), None)
            if event is None:
                continue
            data = payload(issue, *message(issue, actor_id, name, receiver, event))
            for subscription in PushSubscription.objects.filter(user_id=receiver):
                deliver(subscription, data, keys)
    except Exception:
        logger.exception("push: send failed")


def actor_name(actor):
    return actor_name_text(actor.display_name) if actor else "Someone"


def actor_name_text(name):
    return re.sub(r"\s*\(agent\)\s*$", "", name)


def cut(text, limit=LIMIT):
    """text in at most limit characters, cut at a word with an ellipsis when it's longer."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).rstrip(" ,;:-") + "…"


def code_line(match):
    """Inside a code block: a tag on one line, a newline in its text a line break."""
    return "<br>" if match.group() == "\n" else " ".join(match.group().split())


def user_id(text):
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return None


def lines(comment_html):
    """The comment's text, one entry per paragraph, list item or line break; mentions read @name."""
    # source whitespace is one space, except a code block's line breaks
    source = "".join(
        TAG_OR_NEWLINE.sub(code_line, part) if PRE.fullmatch(part) else " ".join(part.split())
        for part in PRE.split(comment_html or "")
    )
    ids = {user_id(i) for i in MENTION.findall(source)} - {None}
    names = {}
    if ids:
        names = {str(pk): name for pk, name in User.objects.filter(pk__in=ids).values_list("id", "display_name")}
    source = MENTION.sub(
        lambda m: "@" + html.escape(actor_name_text(names.get(user_id(m.group(1)), "someone"))), source
    )
    text = html.unescape(strip_tags(BLOCK.sub("\n", source)))
    return [" ".join(line.split()) for line in text.split("\n") if line.strip()]


def first_sentence(comment_html):
    first = next(iter(lines(comment_html)), "")
    for end in END.finditer(first):
        words = first[: end.start()].split()
        word = words[-1].lstrip("(").lower() if words else ""
        # a list number opening the line, or "1." after a colon when a "2." follows
        if word.isdigit() and len(words) == 1:
            continue
        if word == "1" and words[-2].endswith(":") and re.search(r"\s2\.(\s|$)", first[end.end() :]):
            continue
        # "etc." ends a sentence only before a capital
        if word == "etc" and not first[end.end() :].lstrip()[:1].isupper():
            continue
        if word in ABBREVIATIONS - {"etc"}:
            continue
        return first[: end.end()]
    return first


def comment_text(issue, comment_id):
    if not comment_id:
        return ""
    comment = IssueComment.objects.filter(pk=comment_id, issue_id=issue.id).first()
    return first_sentence(comment.comment_html) if comment else ""


def closing_line(issue, actor_id):
    """The first line of the actor's newest comment, if they posted it just before finishing the item."""
    change = IssueActivity.objects.filter(issue_id=issue.id, field="state").order_by("-created_at").first()
    finished_at = change.created_at if change else timezone.now()
    comment = (
        IssueComment.objects.filter(
            issue_id=issue.id,
            actor_id=actor_id,
            created_at__gte=finished_at - CLOSING_WINDOW,
            created_at__lte=finished_at,
        )
        .order_by("-created_at")
        .first()
    )
    return next(iter(lines(comment.comment_html)), "") if comment else ""


def current_step_title(issue, receiver):
    """The title of the item's current step when that step is the receiver's, else ''."""
    step = (
        WorkItemStep.objects.filter(issue_id=issue.id, status__in=WorkItemStep.OPEN)
        .order_by(*WorkItemStep.ORDER)
        .first()
    )
    return step.title if step and str(step.actor_id) == str(receiver) else ""


def message(issue, actor_id, name, receiver, event):
    """(look, line): which icon and sound the push gets, and what the body says after the identifier."""
    what, value = event
    if what == "assigned":
        step = current_step_title(issue, receiver)
        return "needs_you", f"Needs you: {step}" if step else f"Needs you: {name} assigned you"
    if what in ("mentioned", "commented"):
        text = comment_text(issue, value)
        if text:
            return "comment", f"{name}: {text}"
        return "comment", f"{name} mentioned you" if what == "mentioned" else f"{name} commented"
    closing = closing_line(issue, actor_id)
    return "finished", f"{value}: {closing}" if closing else f"{value} by {name}"


def payload(issue, look, line):
    """The push: the item's name as title, its identifier first in the body; never its description."""
    ident = f"{issue.project.identifier}-{issue.sequence_id}"
    return {
        "title": cut(issue.name),
        "body": cut(f"{ident} · {line}"),
        "url": f"/{issue.workspace.slug}/browse/{ident}/",
        "tag": str(issue.id),
        "icon": ICONS[look],
        "badge": BADGE,
        "silent": look == "finished",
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
