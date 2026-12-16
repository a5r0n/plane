# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The owner's push for knowledge revisions: one per agent session's batch. Only the clock and the send are fake."""

import pytest

from plane.celery import app
from plane.db.models import ProjectMember, WorkspaceMember
from plane.ext import push
from plane.ext.knowledge import notify
from plane.ext.knowledge.models import Revision
from plane.ext.models import PushSettings, PushSubscription
from plane.ext.tests.helpers import levels_policy, run_in_threads
from plane.ext.tests.test_knowledge_levels import (  # noqa: F401
    FACT,
    PROFILE,
    merge,
    set_policy,
    world,
)
from plane.ext.tests.test_knowledge_revisions import (  # noqa: F401
    ADD,
    no_tasks,
    ok,
    path,
    refused,
    team,
)
from plane.settings.redis import redis_instance

pytestmark = pytest.mark.django_db

RULE = {**ADD, "section": "Board rules"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT"):
        monkeypatch.setenv(name, "x")

    def sweep():
        redis = redis_instance()
        for key in redis.scan_iter(f"{notify.PREFIX}*"):
            redis.delete(key)

    sweep()
    yield
    sweep()


class Clock:
    """The windows opened and not yet closed, and the pushes sent."""

    def __init__(self):
        self.queued, self.sent = [], []

    def queue(self, args, countdown):
        assert countdown == 600
        self.queued.append(args)

    def close(self):
        """Every open window's time is up: its task runs. Returns the pushes sent, as (user id, payload)."""
        due, self.queued, self.sent = self.queued, [], []
        for args in due:
            notify.push_revisions(*args)
        return self.sent


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(notify.push_revisions, "apply_async", clock.queue)
    monkeypatch.setattr(push, "deliver", lambda sub, data, keys: clock.sent.append((sub.user_id, data)))
    return clock


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    def run(act):
        with django_capture_on_commit_callbacks(execute=True):
            return act()

    return run


@pytest.fixture
def owner(team):  # noqa: F811
    subscribe(team.owner.user)
    return team.owner.user


@pytest.fixture
def propose(commit):
    def run(caller, address="charter", op=ADD, session="S-1", **more):
        caller.client.credentials(**{**caller.client._credentials, "HTTP_X_CLIENT_SESSION": session})
        return commit(lambda: caller.propose(address, op, **more))

    return run


def subscribe(user, n=1):
    endpoint = f"https://fcm.googleapis.com/{user.pk}-{n}"
    PushSubscription.objects.create(user=user, endpoint=endpoint, p256dh="p", auth="a")


def test_a_sessions_proposals_arrive_as_one_push(team, owner, clock, propose):  # noqa: F811
    ids = [ok(propose(team.pilot, address))["id"] for address in ("charter", "charter")]
    ids.append(ok(propose(team.pilot, PROFILE, RULE))["id"])
    assert len(clock.queued) == 1 and clock.sent == []
    ((user_id, data),) = clock.close()
    assert user_id == owner.pk
    assert data == {
        "title": "Knowledge inbox",
        "body": "Needs you: pilot proposes 3 changes: charter, project:EP/profile",
        "url": f"/{team.workspace.slug}/knowledge/inbox/",
        "tag": f"knowledge-{ids[0]}",
        "icon": "/push/needs-you.png",
        "badge": "/push/badge.png",
        "silent": False,
    }


def test_every_device_gets_it_once(team, owner, clock, propose):  # noqa: F811
    subscribe(owner, 2)
    ok(propose(team.pilot))
    sent = clock.close()
    assert [user_id for user_id, _ in sent] == [owner.pk, owner.pk]
    assert sent[0][1]["body"] == "Needs you: pilot proposes a change: charter"


@pytest.mark.parametrize("other", ["session", "account"])
def test_two_sessions_get_two_pushes(team, owner, clock, propose, other):  # noqa: F811
    ok(propose(team.pilot))
    ok(propose(team.pilot, session="S-2") if other == "session" else propose(team.agent))
    ok(propose(team.pilot))
    sent = clock.close()
    assert len(sent) == 2
    assert len({data["tag"] for _, data in sent}) == 2
    assert sorted("2 changes" in data["body"] for _, data in sent) == [False, True]


def test_no_session_is_one_session(team, owner, clock, propose):  # noqa: F811
    for _ in range(2):
        ok(propose(team.pilot, session=""))
    assert len(clock.close()) == 1


def test_after_the_window_the_next_proposal_opens_its_own(team, owner, clock, propose):  # noqa: F811
    for _ in range(2):  # each push names one change: none is told twice
        ok(propose(team.pilot))
        ((_, data),) = clock.close()
        assert "proposes a change:" in data["body"]
    assert clock.close() == []


@pytest.mark.parametrize("by", ["accept", "merge"])
def test_levels_that_rise_later_arrive_as_one_push(team, world, path, owner, clock, propose, commit, by):  # noqa: F811
    waiting = [ok(propose(team.agent, PROFILE, FACT, item=world.item))["id"] for _ in range(2)]
    assert clock.queued == []  # level 1 waits on the reviewer
    set_policy(team.workspace, levels_policy(team.wingman.user.id, item_change=2))
    team.wingman.client.credentials(**{**team.wingman.client._credentials, "HTTP_X_CLIENT_SESSION": "review"})
    if by == "accept":
        for pk in waiting:
            refused(commit(lambda pk=pk: team.wingman.decide(pk)), "now needs the owner", 403)
    else:
        path.step(team.pilot)
        commit(lambda: merge(world.issue))
    assert {row.waits_on for row in Revision.objects.filter(pk__in=waiting)} == {"owner"}
    assert clock.queued == [(str(team.workspace.pk), str(team.agent.user.pk), "S-1")]
    ((_, data),) = clock.close()
    assert "agent proposes 2 changes" in data["body"]


def test_what_waits_on_nobody_or_the_reviewer_sends_nothing(team, world, owner, clock, propose):  # noqa: F811
    ok(propose(team.agent, PROFILE, FACT, item=world.item))
    ok(propose(team.agent, PROFILE, FACT), "applied")
    ok(propose(team.owner), "applied")
    assert propose(team.agent, PROFILE, {**RULE, "body": " "}).status_code == 400
    assert clock.queued == []


def test_only_what_still_waits_is_announced(team, owner, clock, propose):  # noqa: F811
    first, second = (ok(propose(team.pilot))["id"] for _ in range(2))
    team.owner.accept(first)
    ((_, data),) = clock.close()
    assert "proposes a change:" in data["body"]
    third = ok(propose(team.pilot))["id"]
    for pk in (second, third):
        assert team.owner.decide(pk, "reject", note="No.").status_code == 200
    assert clock.close() == []


@pytest.mark.parametrize("why", ["switched off", "can't read it", "left the workspace", "no config", "no keys"])
def test_nobody_to_tell(team, owner, clock, propose, monkeypatch, why):  # noqa: F811
    ok(propose(team.pilot, PROFILE, RULE))
    if why == "switched off":
        PushSettings.objects.create(user=owner, needs_you=False)
    elif why == "can't read it":
        ProjectMember.objects.filter(member=owner).update(is_active=False)
    elif why == "left the workspace":
        WorkspaceMember.objects.filter(member=owner).update(is_active=False)
    elif why == "no config":
        team.path.unlink()
    else:
        monkeypatch.delenv("VAPID_PRIVATE_KEY")
    assert len(clock.queued) == 1
    assert clock.close() == []


def test_other_people_get_nothing(team, owner, clock, propose):  # noqa: F811
    for caller in (team.pilot, team.wingman, team.tower):
        subscribe(caller.user)
    ok(propose(team.pilot))
    assert [user_id for user_id, _ in clock.close()] == [owner.pk]


def test_without_push_keys_nothing_is_held(team, owner, clock, propose, monkeypatch):  # noqa: F811
    monkeypatch.delenv("VAPID_SUBJECT")
    ok(propose(team.pilot))
    assert clock.queued == []
    assert not list(redis_instance().scan_iter(f"{notify.PREFIX}*"))


@pytest.mark.parametrize("down", ["redis", "queue"])
def test_a_proposal_outlives_a_broken_push(team, owner, clock, propose, monkeypatch, down):  # noqa: F811
    def fail(*args, **kwargs):
        raise ConnectionError("down")

    with monkeypatch.context() as broken:
        if down == "redis":
            broken.setattr(notify, "redis_instance", fail)
        else:
            broken.setattr(notify.push_revisions, "apply_async", fail)
        ok(propose(team.pilot))
    ok(propose(team.pilot))
    ((_, data),) = clock.close()
    # the queue's failure kept the first one for the next window
    assert ("2 changes" in data["body"]) is (down == "queue")


def test_a_batch_outlives_its_window(team, owner, clock, propose):  # noqa: F811
    ok(propose(team.pilot))
    redis = redis_instance()
    lives = [redis.ttl(key) for key in redis.scan_iter(f"{notify.PREFIX}*")]
    assert len(lives) == 2
    assert min(lives) > 660  # the 10 minutes, and a minute for a busy worker


def test_proposals_at_the_same_moment_open_one_window(clock):
    batch = ("workspace", "proposer", "S-1")
    run_in_threads(8, lambda: notify.hold(batch, "revision"))
    assert clock.queued == [batch]
    assert len(notify.take(batch)) == 8


def test_the_worker_knows_the_task():
    app.loader.import_default_modules()
    assert notify.push_revisions.name in app.tasks
    from plane.ext import tasks

    assert tasks.push_revisions is notify.push_revisions
