# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One Needs you push per agent session's batch of revisions that wait on the owner; see FORK.md, Web Push."""

import logging

from celery import shared_task
from django.db import transaction

from plane.db.models import WorkspaceMember
from plane.ext import push
from plane.ext.knowledge import identities
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.models import Revision
from plane.ext.models import PushSettings, PushSubscription
from plane.settings.redis import redis_instance

log = logging.getLogger("plane.ext.knowledge")

WINDOW = 10 * 60  # from a batch's first revision to its push
OPEN_TTL = WINDOW * 3  # past this, a window whose task was lost no longer holds the next one back
HELD_TTL = 24 * 60 * 60
PREFIX = "squadron:knowledge-push:"
INBOX = "/{slug}/knowledge/inbox/"


def waits(revision):
    """Call when a saved revision starts to wait on the owner: its push goes out when its batch's window closes."""
    # the session that proposed it, whoever's accept or merge raised its level
    batch = (str(revision.workspace_id), str(revision.created_by_id), revision.client_session)
    pk = str(revision.pk)
    transaction.on_commit(lambda: hold(batch, pk))


def _keys(batch):
    name = ":".join(batch)
    return f"{PREFIX}held:{name}", f"{PREFIX}open:{name}"


def hold(batch, pk):
    """Add a revision to its batch, and open the window if none is; never raises."""
    try:
        if push.vapid() is None:
            return
        redis = redis_instance()
        held, opened = _keys(batch)
        redis.rpush(held, pk)
        redis.expire(held, HELD_TTL)
        if redis.set(opened, 1, nx=True, ex=OPEN_TTL):
            try:
                push_revisions.apply_async(batch, countdown=WINDOW)
            except Exception:
                redis.delete(opened)  # the session's next revision tries again
                raise
    except Exception:
        log.exception("knowledge push: could not queue")


def take(batch):
    """The batch's revision ids, removed from Redis."""
    redis = redis_instance()
    held, opened = _keys(batch)
    redis.delete(opened)  # first, so a revision added from here on opens a window of its own
    pipe = redis.pipeline()
    pipe.lrange(held, 0, -1)
    pipe.delete(held)
    return [pk.decode() for pk in pipe.execute()[0]]


@shared_task
def push_revisions(workspace_id, proposer_id, session):
    try:
        held = take((workspace_id, proposer_id, session))
        keys = push.vapid()
        found = Revision.objects.filter(pk__in=held).select_related("workspace", "created_by")
        waiting = [revision for revision in found if revision.waits_on == "owner"]
        if keys is None or not waiting:
            return
        members = WorkspaceMember.objects.filter(workspace_id=workspace_id, is_active=True)
        owners = members.filter(member_id__in=identities.owners()).exclude(member_id=proposer_id)
        off = PushSettings.objects.filter(needs_you=False).values("user_id")
        for owner in owners.exclude(member_id__in=off).select_related("member"):
            readable = Reader(owner.member, waiting[0].workspace.slug).revisions().filter(pk__in=held)
            pks = set(readable.values_list("pk", flat=True))
            shown = [revision for revision in waiting if revision.pk in pks]
            if not shown:
                continue
            for subscription in PushSubscription.objects.filter(user_id=owner.member_id):
                push.deliver(subscription, payload(shown), keys)
    except Exception:
        log.exception("knowledge push: send failed")


def payload(revisions):
    """Who proposes how much, and to which docs; never what the revisions say."""
    first, count = revisions[0], len(revisions)
    docs = ", ".join(dict.fromkeys(revision.address for revision in revisions))
    what = "a change" if count == 1 else f"{count} changes"
    return {
        "title": "Knowledge inbox",
        "body": push.cut(f"Needs you: {push.actor_name(first.created_by)} proposes {what}: {docs}"),
        "url": INBOX.format(slug=first.workspace.slug),
        "tag": f"knowledge-{first.pk}",  # one per batch, so no batch's push replaces another's
        "icon": push.ICONS["needs_you"],
        "badge": push.BADGE,
        "silent": False,
    }
