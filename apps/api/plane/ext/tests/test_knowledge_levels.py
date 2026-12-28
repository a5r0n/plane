# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Levels: the rules a change falls under, who may apply it, and the policy that says so."""

import copy
from types import SimpleNamespace

import pytest

from plane.db.models import IssueActivity, IssueComment, IssueLink, IssueRelation, State
from plane.ext.github import tasks
from plane.ext.knowledge import levels, policy
from plane.ext.knowledge.models import Doc, Entry, Feature, FeatureChange, LevelsPolicy, Repo, Revision
from plane.ext.models import WorkItemStep
from plane.ext.steps import write_step
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import levels_policy
from plane.ext.tests.test_knowledge_revisions import (  # noqa: F401
    Caller,
    caused,
    member,
    no_tasks,
    ok,
    path,
    refused,
    say,
    team,
)

pytestmark = pytest.mark.django_db

PROFILE = "project:EP/profile"
RULE = {"op": "add", "kind": "rule", "section": "Board rules", "body": "Say why.", "reason": "It helps."}
FACT = {"op": "add", "kind": "fact", "section": "Labels and states", "body": "Four states."}
WHY = {"why": "It blocks.", "alternative": "Uno.", "improves": "Speed."}


@pytest.fixture
def world(team, workspace, project, normal):  # noqa: F811
    """Every kind of doc, past its free stage, with a policy that names the Wingman as reviewer."""
    normal.state = State.objects.create(name="Doing", project=project, workspace=workspace, group="started")
    normal.save()
    repo = Repo.objects.create(workspace=workspace, name="api", kind="system")
    repo.projects.add(project)
    feature = Feature.objects.create(project=project, slug="steps", name="Steps")
    Feature.objects.create(project=project, slug="paths", name="Paths")
    made = {
        "charter": {},
        "project_profile": {"project": project},
        "repo_profile": {"repo": repo},
        "feature": {"feature": feature},
        "product": {"project": project},
        "spec": {"issue": normal},
        "design": {"issue": normal, "status": "approved"},
        "reference": {"slug": "terms"},
    }
    docs = {kind: Doc.objects.create(workspace=workspace, kind=kind, **fields) for kind, fields in made.items()}
    set_policy(workspace, levels_policy(team.wingman.user.id))

    def entry(doc, kind="rule", section=None, body="One.", confirmed=True, **fields):
        section = section or ("Labels and states" if kind == "fact" else "Board rules")
        if kind == "source":
            fields["target"] = "https://example.com"
        return Entry.objects.create(
            doc=docs[doc], kind=kind, section=section, body=body, reason="Why.", confirmed=confirmed, **fields
        )

    return SimpleNamespace(docs=docs, entry=entry, item=f"EP-{normal.sequence_id}", issue=normal, repo=repo)


def set_policy(workspace, data):
    row = LevelsPolicy(workspace=workspace, policy=data)
    LevelsPolicy.all_objects.filter(workspace=workspace).delete()
    LevelsPolicy.objects.bulk_create([row])  # unchecked, so it may be bad


def lands(response, level, *rules):
    """The revision got this level and these rules, and only L0 applied."""
    data = ok(response, "applied" if level == 0 else "proposed")
    assert (data["level"], data["rules"]) == (level, list(rules)), data
    assert data["waits_on"] == {0: None, 1: "review", 2: "owner", None: "owner"}[level]
    return data


def held(team, response, *rules):  # noqa: F811
    """At L2: no agent can decide it, the reviewer and a workspace admin included."""
    data = lands(response, 2, *rules)
    admin = Caller(team.workspace, member(team.workspace, f"admin{Revision.objects.count()}", workspace_role=20), "v1")
    for caller in (team.agent, team.pilot, team.wingman, team.tower, admin):
        for decision in ("accept", "reject"):
            # an admin outside the project doesn't even see a project's revisions
            assert caller.decide(data["id"], decision, note="Mine.").status_code in (403, 404)
    assert Revision.objects.get(pk=data["id"]).status == "proposed"
    return data


# which rules a change falls under


APPLIES = {"behaviour", "fact", "question", "incident", "text", "source"}
QUIET = {  # a section that doesn't bind, per doc
    "charter": "Sources",
    "project_profile": "Labels and states",
    "repo_profile": "Runbook",
    "feature": "What it does",
    "product": "What it is",
    "spec": "Behaviour",
    "design": "How it works",
    "reference": "Content",
}


@pytest.mark.parametrize("doc", Doc.Kind.values)
def test_each_kind_of_entry_added_to_each_kind_of_doc(team, world, doc):  # noqa: F811
    for kind in Entry.Kind.values:
        op = {"op": "add", "kind": kind, "section": QUIET[doc], "body": "Text.", "reason": "Why."}
        if kind == "source":
            op["target"] = "https://example.com"
        response = team.agent.propose(str(world.docs[doc].address), op)
        if kind in APPLIES:
            lands(response, 0, "note")
        elif doc == "spec" and kind in ("must_hold", "out_of_scope", "done"):
            lands(response, 0, "tighten")
        else:
            held(team, response, "charter" if doc == "charter" else "rule")


@pytest.mark.parametrize(
    "doc, section",
    [
        ("charter", "Rules"),
        ("spec", "Goal"),
        ("spec", "Must hold"),
        ("project_profile", "Board rules"),
        ("design", "Rules and decisions"),
    ],
)
def test_text_put_among_the_rules_is_a_rule(team, world, doc, section):  # noqa: F811
    op = {"op": "add", "kind": "text", "section": section, "body": "Except on Fridays."}
    held(team, team.agent.propose(str(world.docs[doc].address), op), "charter" if doc == "charter" else "rule")


def test_a_change_to_a_rule_waits_on_the_owner(team, world):  # noqa: F811
    world.entry("project_profile")
    world.entry("project_profile", confirmed=False)
    for key, rule in (("R1", "rule"), ("R2", "unconfirmed")):
        held(team, team.agent.propose(PROFILE, {"op": "supersede", "keys": [key], "body": "Uno."}), rule)
        held(team, team.agent.propose(PROFILE, {"op": "edit", "key": key, "reason": "Or not."}), rule)
        held(team, team.agent.propose(PROFILE, {"op": "retire", "key": key}), "retire")
    softer = {"op": "supersede", "keys": ["R1"], "kind": "fact", "section": "Labels and states", "body": "Uno."}
    held(team, team.agent.propose(PROFILE, softer), "rule", "retire")
    assert set(Entry.objects.values_list("status", flat=True)) == {"active"}


def test_a_spec_after_its_baseline(team, world):  # noqa: F811
    spec = f"{world.item}/spec"
    for kind, section in (("must_hold", "Must hold"), ("out_of_scope", "Out of scope"), ("done", "Done")):
        key = world.entry("spec", kind, section).key
        lands(team.agent.propose(spec, {"op": "add", "kind": kind, "section": section, "body": "x", "reason": "y"}), 0,
              "tighten")  # fmt: skip
        held(team, team.agent.propose(spec, {"op": "supersede", "keys": [key], "body": "Less."}), "rule")
        held(team, team.agent.propose(spec, {"op": "retire", "key": key}), "retire")
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "More."}
    held(team, team.agent.propose(spec, goal), "rule")


def test_merging_or_retiring_anything_waits(team, world):  # noqa: F811
    for _ in range(2):
        world.entry("project_profile", "fact", confirmed=False)
    both = {"op": "supersede", "keys": ["F1", "F2"], "body": "Both.", "from_source": "README"}
    held(team, team.agent.propose(PROFILE, both), "note", "retire")
    held(team, team.agent.propose(PROFILE, {"op": "retire", "key": "F1"}), "retire")


def test_a_fix_to_a_fact(team, world):  # noqa: F811
    world.entry("project_profile", "fact", confirmed=False)
    world.entry("project_profile", "fact")
    fix = {"op": "supersede", "keys": ["F1"], "body": "Five."}
    refused(team.agent.propose(PROFILE, fix), "needs its evidence")
    lands(team.agent.propose(PROFILE, {**fix, "from_source": "the board"}), 0, "note")
    assert Entry.objects.get(key="F1").status == "superseded"
    held(team, team.agent.propose(PROFILE, {**fix, "keys": ["F2"], "from_source": "x"}), "note", "confirmed")
    for dodge in ({"from_source": " "}, {"kind": "text"}):
        refused(team.agent.propose(PROFILE, {**fix, "keys": ["F3"], **dodge}), "needs its evidence")
    ok(team.owner.propose(PROFILE, {**fix, "keys": ["F2"]}), "applied")


def test_an_agents_comment_is_evidence(team, world, say):  # noqa: F811
    world.entry("project_profile", "fact", confirmed=False)
    comment = say(team.agent, world.issue, "The board has five states now.")
    fix = {"op": "supersede", "keys": ["F1"], "body": "Five."}
    lands(team.agent.propose(PROFILE, fix, cause=caused(comment, "has five states")), 0, "note")


def test_records(team, world):  # noqa: F811
    spec, steps = f"{world.item}/spec", "feature:EP/steps"
    FeatureChange.objects.create(issue=world.issue, feature=Feature.objects.get(slug="steps"))
    held(team, team.agent.propose("repo:api/profile", {"op": "repo", "owner_merges": True}), "record")
    held(team, team.agent.propose(steps, {"op": "feature", "status": "live"}), "feature_status")
    held(team, team.agent.propose(steps, {"op": "feature", "name": "Path"}), "record")
    held(team, team.agent.propose("feature:EP/new", {"op": "feature", "name": "N", "status": "live"}),
         "feature_status", "record")  # fmt: skip
    held(team, team.agent.propose(spec, {"op": "changes", "remove": [steps]}), "record")
    lands(team.agent.propose(spec, {"op": "changes", "add": ["feature:EP/paths"]}), 0, "note")
    for address, status in ((spec, "approved"), (f"{world.item}/design", "drafting"), ("ref:terms", "retired")):
        rule = "retire" if status == "retired" else "record"
        held(team, team.agent.propose(address, {"op": "doc", "status": status}), "note", rule)
    held(team, team.agent.propose(PROFILE, {"op": "doc", "budget": 900}), "note", "record")
    lands(team.agent.propose(PROFILE, {"op": "doc", "summary": "Read it first."}), 0, "note")


def test_the_higher_level_holds(team, world):  # noqa: F811
    held(team, team.agent.propose(PROFILE, FACT, RULE), "note", "rule")
    assert not Entry.objects.exists()


# free while shaping


def test_a_spec_is_free_while_its_item_is_shaped(team, world, project, workspace):  # noqa: F811
    issue = make_issue(project, "Shaping")
    issue.state = State.objects.get(project=project, group="backlog")
    issue.save()
    spec = f"EP-{issue.sequence_id}/spec"
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    lands(team.agent.propose(spec, goal, {**RULE, "section": "Must hold", "kind": "must_hold"}), 0, "free")
    lands(team.agent.propose(spec, {"op": "supersede", "keys": ["M1"], "body": "Less."}), 0, "free")
    lands(team.agent.propose(spec, {"op": "retire", "key": "M2"}), 0, "free")
    change = {"op": "supersede", "keys": ["G1"], "body": "Ship less."}
    doc = Doc.objects.get(issue=issue)

    def agreed():
        held(team, team.agent.propose(spec, change), "unconfirmed")

    doc.baseline = Revision.objects.first()
    doc.save()
    agreed()
    Doc.objects.filter(pk=doc.pk).update(baseline=None, status="approved")
    agreed()
    Doc.objects.filter(pk=doc.pk).update(status="draft")
    for group in ("started", "completed", "cancelled"):
        issue.state = State.objects.create(name=group, project=project, workspace=workspace, group=group)
        issue.save()
        agreed()


def test_a_spec_is_not_freed_by_moving_its_item_back(team, world, project, workspace):  # noqa: F811
    issue, spec = world.issue, f"{world.item}/spec"
    started, backlog = issue.state, State.objects.get(project=project, group="backlog")
    issue.state = backlog
    issue.save()
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    IssueActivity.objects.create(
        issue=issue, project=project, workspace=workspace, field="state", verb="updated", epoch=0,
        old_identifier=started.pk, new_identifier=backlog.pk,
    )  # fmt: skip
    held(team, team.agent.propose(spec, goal), "rule")
    ready = State.objects.create(name="Ready", project=project, workspace=workspace, group="unstarted")
    IssueActivity.objects.filter(field="state").update(old_identifier=backlog.pk, new_identifier=ready.pk)
    lands(team.agent.propose(spec, goal), 0, "free")


def test_a_design_is_free_until_it_is_approved(team, world, other_project):  # noqa: F811
    design = f"OT-{make_issue(other_project, 'Idea').sequence_id}/design"
    decide = {"op": "add", "kind": "decision", "section": "Rules and decisions", "body": "So.", "reason": "Why."}
    lands(team.agent.propose(design, decide), 0, "free")
    lands(team.agent.propose(design, {"op": "retire", "key": "D1"}), 0, "free")
    for status in ("approved", "settled"):
        held(team, team.agent.propose(design, {"op": "doc", "status": status}), "note", "record")
    Doc.objects.filter(issue__project=other_project).update(status="building")
    held(team, team.agent.propose(design, decide), "rule")
    # going back to drafting frees nothing in the revision that asks for it
    held(team, team.agent.propose(design, {"op": "doc", "status": "drafting"}, decide), "note", "rule", "record")


# overrides


def test_an_override_waits_on_the_owner_wherever_it_is(team, world, project, say, path):  # noqa: F811
    world.entry("charter", section="Rules")
    world.entry("project_profile")
    override = {**RULE, "overrides": "charter#R1"}
    held(team, team.agent.propose(PROFILE, override), "override", "rule")
    free = make_issue(project, "Shaping", state=State.objects.get(project=project, group="backlog"))
    must = {**override, "kind": "must_hold", "section": "Must hold"}
    held(team, team.agent.propose(f"EP-{free.sequence_id}/spec", must), "free", "override")
    held(team, team.agent.propose(PROFILE, {"op": "edit", "key": "R1", "overrides": "charter#R1"}),
         "override", "rule")  # fmt: skip
    swap = {"op": "supersede", "keys": ["R1"], "body": "Uno.", "overrides": "charter#R1"}
    challenge = {"rule": f"{PROFILE}#R1", **WHY}
    held(team, team.agent.propose(PROFILE, swap, challenge=challenge, item=world.item), "challenge", "override")
    plan = approved_plan(team, world, say, path)
    held(team, team.agent.propose(PROFILE, override, item=world.item, plan=plan), "planned", "override")
    data = held(team, team.agent.propose(PROFILE, {**FACT, **{"overrides": "charter#R1", "reason": "Why."}}),
                "note", "override")  # fmt: skip
    team.owner.accept(data["id"])
    assert Entry.objects.get(kind="fact").overrides.address == "charter#R1"


def test_an_override_names_an_active_rule_and_a_reason(team, world):  # noqa: F811
    world.entry("charter", section="Rules", floor=True)
    world.entry("charter", section="Rules", status="retired")
    world.entry("charter", "fact", section="Rules")
    world.entry("charter", section="Rules")
    override = {**RULE, "overrides": "charter#R1"}
    for caller in (team.agent, team.owner):
        refused(caller.propose(PROFILE, override), "nothing may override")
        refused(caller.propose(PROFILE, {**override, "overrides": "charter#R2"}), "is retired")
        refused(caller.propose(PROFILE, {**override, "overrides": "charter#F1"}), "names a rule")
        refused(caller.propose(PROFILE, {**override, "overrides": "charter#R9"}), "no entry")
        refused(caller.propose(PROFILE, {**FACT, "overrides": "charter#R3"}), "needs a reason")
    assert not Revision.objects.exists()


def test_an_edit_or_a_supersede_meets_the_same_override_checks(team, world):  # noqa: F811
    floor = world.entry("charter", section="Rules", floor=True)
    world.entry("charter", "fact", section="Rules")
    ruled = world.entry("charter", section="Rules")
    plain = world.entry("project_profile")
    overriding = world.entry("project_profile", "fact", overrides=ruled)
    for caller in (team.agent, team.owner):
        for op in ({"op": "edit", "key": "R1"}, {"op": "supersede", "keys": ["R1"], "body": "Uno."}):
            refused(caller.propose(PROFILE, {**op, "overrides": "charter#R1"}), "nothing may override")
            refused(caller.propose(PROFILE, {**op, "overrides": "charter#F1"}), "names a rule")
        refused(caller.propose(PROFILE, {"op": "edit", "key": "F1", "reason": ""}), "needs a reason")
    assert not Revision.objects.exists()
    for entry in (plain, overriding):
        entry.refresh_from_db()
    assert (plain.overrides, overriding.overrides, overriding.reason) == (None, ruled, "Why.")
    assert floor.address == "charter#R1"


# L1


def test_what_an_items_code_changes_waits_on_its_review(team, world, other_project):  # noqa: F811
    item = world.item
    world.entry("feature", "behaviour", "What it does")
    does = {"op": "supersede", "keys": ["B1"], "body": "Orders."}
    lands(team.agent.propose("feature:EP/steps", does, item=item), 1, "note", "item_change")
    made = lands(team.agent.propose(PROFILE, FACT, item=item), 1, "note", "item_change")
    assert made["item"] == item
    lands(team.agent.propose("feature:EP/new", {"op": "feature", "name": "New"}, item=item), 1, "item_change")
    settle = {"op": "doc", "status": "settled"}
    lands(team.agent.propose(f"{item}/design", settle), 1, "note", "item_change")
    # an item doesn't lower what binds others
    held(team, team.agent.propose(PROFILE, RULE, item=item), "rule")
    held(team, team.agent.propose("repo:api/profile", {"op": "repo", "owner_merges": True}, item=item), "record")
    held(team, team.agent.propose("feature:EP/steps", {"op": "feature", "status": "deprecated"}, item=item),
         "feature_status")  # fmt: skip
    assert made["id"] in team.wingman.list(item=item, status="proposed")
    other = make_issue(other_project, "Elsewhere")
    refused(team.agent.propose(PROFILE, FACT, item=f"OT-{other.sequence_id}"), "doesn't govern")
    for bad in ("EP-999", "EP", 4):
        refused(team.agent.propose(PROFILE, FACT, item=bad), "no item")
    assert team.agent.client.get(team.agent.base, {"item": "EP-999"}).status_code == 400
    world.issue.state = State.objects.create(
        name="Done", project=world.issue.project, workspace=team.workspace, group="completed"
    )
    world.issue.save()
    refused(team.agent.propose(PROFILE, FACT, item=item), "is closed")


def test_a_reviewer_decides_level_1(team, world):  # noqa: F811
    first, second = (ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"] for _ in range(2))
    for caller in (team.agent, team.pilot, team.tower):
        refused(caller.decide(first), "only an owner", 403)
    data = team.wingman.accept(first)
    assert (data["status"], data["decided_by"]) == ("applied", str(team.wingman.user.id))
    row = Revision.objects.get(pk=first)
    assert (row.created_by, row.updated_by) == (team.agent.user, team.wingman.user)
    refused(team.wingman.decide(second, "reject"), "needs a note")
    assert team.wingman.decide(second, "reject", note="Not true.").json()["status"] == "rejected"
    assert Entry.objects.count() == 1


def test_a_reviewer_cannot_decide_its_own(team, world):  # noqa: F811
    pk = lands(team.wingman.propose(PROFILE, FACT, item=world.item), 1, "note", "item_change")["id"]
    refused(team.wingman.decide(pk), "it proposed", 403)
    refused(team.wingman.decide(pk, "reject", note="x"), "it proposed", 403)
    team.owner.accept(pk)


def test_a_challenge_to_a_profile_rule(team, world):  # noqa: F811
    for doc, address in (("project_profile", PROFILE), ("repo_profile", "repo:api/profile")):
        section = "Board rules" if doc == "project_profile" else "Deploy"
        world.entry(doc, section=section)
        world.entry(doc, section=section)
        world.entry(doc, section=section, confirmed=False)
        challenge = {"rule": f"{address}#R1", **WHY}
        looser = {"op": "supersede", "keys": ["R1"], "body": "Sometimes."}

        def propose(*ops, rule="R1", item=world.item, address=address, **more):
            named = {"item": item} if item else {}
            return team.agent.propose(address, *ops, challenge={**challenge, "rule": f"{address}#{rule}"}, **named)

        # only that rule, only replaced, and only with a review to wait on
        held(team, propose(looser, item=None), "rule")
        held(team, propose(looser, rule="R2"), "rule")
        held(team, propose(looser, {**RULE, "section": section}), "challenge", "rule")
        held(team, propose({**looser, "keys": ["R1", "R2"]}), "challenge", "rule", "retire")
        held(team, propose({**looser, "kind": "fact", "section": QUIET[doc]}), "challenge", "retire")
        held(team, propose({"op": "retire", "key": "R1"}), "retire")
        held(team, propose({"op": "edit", "key": "R1", "reason": "Or not."}), "rule")
        held(team, propose({**looser, "keys": ["R3"]}, rule="R3"), "unconfirmed")
        pk = lands(propose(looser), 1, "challenge")["id"]
        assert team.wingman.accept(pk)["status"] == "applied"
        assert Entry.objects.get(doc=world.docs[doc], key="R1").status == "superseded"


def test_a_challenge_to_any_other_rule_waits_on_the_owner(team, world):  # noqa: F811
    for doc, section in (("charter", "Rules"), ("feature", "Rules and decisions")):
        world.entry(doc, section=section)
        address = str(world.docs[doc].address)
        op = {"op": "supersede", "keys": ["R1"], "body": "Sometimes."}
        challenge = {"rule": f"{address}#R1", **WHY}
        rule = "charter" if doc == "charter" else "rule"
        held(team, team.agent.propose(address, op, challenge=challenge, item=world.item), rule)


# what the owner approved


def post_plan(team, world, say, text="plan — Every change says why, in one line."):  # noqa: F811
    comment = say(team.pilot, world.issue, text)
    return {"comment": str(comment.pk), "quote": "change says why"}


def approved_plan(team, world, say, path, title="Approve plan"):  # noqa: F811
    plan, step = post_plan(team, world, say), path.step(team.owner)
    path.change(team.pilot, step, title=title)
    path.change(team.owner, step, status="done")
    return plan


def test_a_rule_the_approved_plan_names(team, world, say, path):  # noqa: F811
    world.entry("project_profile", confirmed=False)
    plan = approved_plan(team, world, say, path)
    data = lands(team.agent.propose(PROFILE, RULE, item=world.item, plan=plan), 1, "planned")
    assert data["plan"] == plan
    assert team.wingman.accept(data["id"])["status"] == "applied"
    looser = {"op": "supersede", "keys": ["R1"], "body": "Sometimes."}
    held(team, team.agent.propose(PROFILE, looser, item=world.item, plan=plan), "unconfirmed")
    held(team, team.agent.propose("charter", {**RULE, "section": "Rules"}, item=world.item, plan=plan), "charter")
    refused(team.agent.propose(PROFILE, RULE, plan=plan), "name the item")
    for bad in ({**plan, "quote": "nobody says why"}, {**plan, "quote": "why"}):
        refused(team.agent.propose(PROFILE, RULE, item=world.item, plan=bad), "quote at least")
    for bad in ("x", {}, {"comment": plan["comment"]}, {**plan, "entry": "x"}):
        refused(team.agent.propose(PROFILE, RULE, item=world.item, plan=bad), "plan takes")


def test_a_plan_the_owner_did_not_approve(team, world, project, say, path):  # noqa: F811
    def refuse(plan, text="hasn't approved", item=world.item):
        refused(team.agent.propose(PROFILE, RULE, item=item, plan=plan), text)

    plan = post_plan(team, world, say)
    refuse(plan)
    step = path.step(team.owner, title="Approve plan")
    path.change(team.pilot, step, status="done")  # an agent finishes the owner's step
    refuse(plan)
    path.change(team.pilot, step, status="pending")
    path.change(team.owner, step, status="failed", note="No.")
    refuse(plan)
    waits = path.step(team.owner, title="Approve plan")
    write_step(world.issue, waits, {"status": "done"}, team.owner.user.id, "wait:children")
    refuse(plan)
    other = path.step(team.owner, title="Check live")
    path.change(team.owner, other, status="done")
    refuse(plan)
    path.change(team.owner, step, status="done")
    lands(team.agent.propose(PROFILE, RULE, item=world.item, plan=plan), 1, "planned")
    refuse(plan, "not a plan of this item", f"EP-{make_issue(project, 'Other').sequence_id}")
    note = say(team.pilot, world.issue, "Every change says why, in one line.")
    refuse({**plan, "comment": str(note.pk)}, "not a plan")
    # a newer plan replaces it, also once deleted
    newer = post_plan(team, world, say)
    refuse(plan, "newer plan")
    refuse(newer)
    IssueComment.objects.get(pk=newer["comment"]).delete()
    refuse(plan, "newer plan")


def test_a_plan_edited_after_the_approval(team, world, say, path):  # noqa: F811
    plan = approved_plan(team, world, say, path)
    data = lands(team.agent.propose(PROFILE, RULE, item=world.item, plan=plan), 1, "planned")
    IssueComment.objects.get(pk=plan["comment"]).save()
    refused(team.agent.propose(PROFILE, RULE, item=world.item, plan=plan), "hasn't approved")
    # the level rose since it was proposed, so it's the owner's now
    refused(team.wingman.decide(data["id"]), "now needs the owner", 403)
    after = team.agent.get(data["id"]).json()
    assert (after["status"], after["level"], after["waits_on"]) == ("proposed", 2, "owner")
    assert not Entry.objects.exists()
    team.owner.accept(data["id"])


def test_a_decision_of_an_approved_design(team, world, project):  # noqa: F811
    idea = make_issue(project, "Idea")
    design = Doc.objects.create(workspace=team.workspace, kind="design", issue=idea, status="building")
    Entry.objects.create(doc=design, kind="decision", section="Rules and decisions", body="So.", reason="Why.")
    Entry.objects.create(doc=design, kind="text", section="How it works", body="Prose.")
    plan = {"entry": f"EP-{idea.sequence_id}/design#D1"}

    def propose(plan=plan):
        return team.agent.propose(PROFILE, RULE, item=world.item, plan=plan)

    refused(propose(), "a design this item builds")
    IssueRelation.objects.create(issue=idea, related_issue=world.issue, relation_type="implemented_by", project=project)
    assert lands(propose(), 1, "planned")["plan"] == plan
    refused(propose({"entry": f"EP-{idea.sequence_id}/design#T1"}), "not an active rule")
    Doc.objects.filter(pk=design.pk).update(status="drafting")
    refused(propose(), "isn't approved yet")


# the owner's word


def test_the_owners_words_apply_at_any_level(team, world, say):  # noqa: F811
    world.entry("charter", section="Rules")
    words = caused(say(team.owner, world.issue, "From now on always say why."))
    rule = {**RULE, "section": "Rules"}
    for response in (
        team.agent.propose("charter", rule, cause=words),
        team.owner.propose("charter", {"op": "retire", "key": "R1"}),
        team.agent.propose(PROFILE, {**RULE, "overrides": "charter#R2"}, cause=words),
    ):
        data = ok(response, "applied")
        assert (data["level"], data["decided_by"]) == (2, str(team.owner.user.id))


def test_level_0_waits_when_nobody_can_say_who_the_owner_is(team, world):  # noqa: F811
    team.path.unlink()
    assert ok(team.agent.propose(PROFILE, FACT))["level"] == 0
    assert not Entry.objects.exists()


def test_level_0_names_nobody_as_its_judge(team, world):  # noqa: F811
    data = lands(team.agent.propose(PROFILE, FACT), 0, "note")
    assert data["decided_by"] is None and data["decided_at"]
    (row,) = IssueActivity.objects.filter(field="knowledge")
    assert row.actor == team.agent.user


# the policy


def change(data):
    return {"op": "levels", "policy": data}


def read(caller):
    return caller.client.get(caller.base.replace("revisions/", "levels/"))


def test_an_agent_cannot_change_the_policy(team, world, say):  # noqa: F811
    mine = change(levels_policy(team.agent.user.id, team.wingman.user.id, charter=0))
    before = read(team.agent).json()
    held(team, team.agent.propose("levels", mine), "policy")
    held(team, team.wingman.propose("levels", mine, item=world.item), "policy")
    # quoting the owner applies anything else at once, but not this
    words = caused(say(team.owner, world.issue, "From now on always say why."))
    data = held(team, team.agent.propose("levels", mine, cause=words), "policy")
    assert read(team.agent).json() == before
    team.owner.accept(data["id"])
    assert read(team.agent).json()["policy"] == mine["policy"]
    assert data["id"] in team.agent.list(address="levels")
    lands(team.agent.propose("charter", {**RULE, "section": "Rules"}), 0, "charter")


def test_the_policy_reads_back_as_the_owner_wrote_it(team, workspace):  # noqa: F811
    assert read(team.agent).status_code == 404
    ok(team.owner.propose("levels", change(levels_policy(team.wingman.user.id))), "applied")
    held_now = read(team.agent).json()["policy"]
    limits = held_now["l0"]
    assert (limits["repos"], limits["max_lines"]) == (["handbook"], 50)
    assert limits["paths"] == ["guides/", "*.md"]
    assert {rule["id"] for rule in held_now["merge"]} == set(policy.MERGE)
    assert held_now["reviewers"] == [str(team.wingman.user.id)]
    outsider = Caller(workspace, member(workspace, "outsider"), team.route)
    assert read(outsider).status_code == 200
    assert not LevelsPolicy.objects.exclude(workspace=workspace).exists()


def without(*keys):
    def edit(data):
        for key in keys[:-1]:
            data = data[key]
        del data[keys[-1]]

    return edit


def setting(value, *keys):
    def edit(data):
        for key in keys[:-1]:
            data = data[key]
        data[keys[-1]] = value

    return edit


def level_of(name, value):
    return lambda data: next(r for r in data["knowledge"] if r["id"] == name).update(level=value)


BAD = {
    "no reviewers": (without("reviewers"), "takes exactly"),
    "an unknown key": (setting(1, "more"), "takes exactly"),
    "a merge reason left out": (without("merge", 0), "leaves out production"),
    "a knowledge rule left out": (without("knowledge", 0), "leaves out free"),
    "an override below L2": (level_of("override", 1), "always level 2"),
    "a policy change below L2": (level_of("policy", 0), "always level 2"),
    "a level there isn't": (level_of("note", 3), "0, 1 or 2"),
    "a level that is a flag": (level_of("note", False), "0, 1 or 2"),
    "a rule nobody enforces": (setting("maybe", "merge", 0, "enforced_by"), "enforced_by"),
    "a rule no code knows": (lambda d: d["knowledge"].append({**d["knowledge"][0], "id": "x"}), "no code enforces"),
    "a rule twice": (lambda d: d["knowledge"].append(d["knowledge"][0]), "twice"),
    "a cap that isn't a number": (setting("99", "l0", "max_lines"), "whole number"),
    "paths that aren't a list": (setting("docs/", "l0", "paths"), "list of texts"),
    "a reviewer that isn't an id": (setting(["wingman"], "reviewers"), "not a user id"),
    "a reviewer outside the workspace": (
        setting(["00000000-0000-4000-8000-000000000000"], "reviewers"),
        "not a member",
    ),
}


@pytest.mark.parametrize("name", BAD)
def test_a_bad_policy_is_refused_for_the_owner_too(team, name):  # noqa: F811
    edit, text = BAD[name]
    data = copy.deepcopy(levels_policy(team.wingman.user.id))
    edit(data)
    refused(team.owner.propose("levels", change(data)), text)
    assert not LevelsPolicy.objects.exists()


def test_the_policys_address_holds_nothing_else(team):  # noqa: F811
    refused(team.owner.propose("levels", RULE), "takes only the levels operation")
    refused(team.owner.propose("levels", {"op": "levels"}), "needs policy")
    for bad in (None, [], "x"):
        refused(team.owner.propose("levels", change(bad)), "policy")
    refused(team.owner.propose("charter", change(levels_policy())), "goes with a levels address")
    response = team.agent.client.get(team.agent.base.replace("revisions/", "docs/"), {"address": "levels"})
    refused(response, "read it from levels/")


@pytest.mark.parametrize("state", ["missing", "malformed"])
def test_without_a_policy_only_level_0_and_the_owner_apply(team, world, say, state):  # noqa: F811
    world.entry("project_profile", "fact", confirmed=False)
    waiting = ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"]  # L1, from when there was one
    if state == "missing":
        LevelsPolicy.all_objects.all().delete()
    else:
        set_policy(team.workspace, {**levels_policy(team.wingman.user.id), "knowledge": []})
    assert levels.load(team.workspace.pk) is None
    assert read(team.agent).status_code == (404 if state == "missing" else 503)
    lands(team.agent.propose(PROFILE, {**FACT, "body": "Five."}), 0, "note")
    lands(team.agent.propose(PROFILE, FACT, item=world.item), None, "note", "item_change")
    lands(team.agent.propose(PROFILE, RULE), None, "rule")
    refused(team.wingman.decide(waiting), "only an owner", 403)
    merge(world.issue)
    assert Revision.objects.get(pk=waiting).status == "proposed"
    words = caused(say(team.owner, world.issue, "From now on always say why."))
    ok(team.agent.propose(PROFILE, RULE, cause=words), "applied")
    first = lands(team.agent.propose("levels", change(levels_policy(team.wingman.user.id))), None, "policy")
    if state == "missing":
        team.owner.accept(first["id"])
        assert read(team.agent).status_code == 200
        team.wingman.accept(waiting)


# with the merge


def merge(issue, base="main"):
    """GitHub says the PR the item links merged."""
    IssueLink.objects.get_or_create(issue=issue, project=issue.project, url="https://github.com/acme/api/pull/7")
    fact = {"verb": "merged", "line": "PR merged", "pr": 7, "sha": "a" * 40, "data": {"base": base}}
    fact["data"]["default_branch"] = "main"
    entry = {"delivery": f"d-{IssueActivity.objects.count()}", "name": "acme/api", "fact": fact, "received": 0}
    tasks.handle("acme/api", str(issue.project_id), entry)


def test_an_item_with_no_review_applies_its_level_1_with_the_merge(team, world, path):  # noqa: F811
    fact = ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"]
    rule = ok(team.agent.propose(PROFILE, RULE, item=world.item))["id"]
    merge(world.issue)  # no path: nobody can tell whether it was reviewed
    path.step(team.pilot)
    review = path.step(team.wingman)
    merge(world.issue)
    assert Revision.objects.get(pk=fact).status == "proposed"
    WorkItemStep.objects.filter(pk=review.pk).update(status="done")
    merge(world.issue)
    assert Revision.objects.get(pk=fact).status == "proposed"
    WorkItemStep.objects.filter(pk=review.pk).update(status="skipped")
    merge(world.issue, base="squad/first")  # stacked: its code isn't on the default branch
    assert Revision.objects.get(pk=fact).status == "proposed"
    config = team.path.read_text()
    team.path.unlink()  # nobody can say who the owner is
    merge(world.issue)
    assert Revision.objects.get(pk=fact).status == "proposed"
    team.path.write_text(config)
    merge(world.issue)
    done = team.agent.get(fact).json()
    assert (done["status"], done["decided_by"]) == ("applied", None)
    assert done["proposed_by"] == str(team.agent.user.id)  # the merge has no user of its own
    assert Revision.objects.get(pk=rule).status == "proposed"
    row = IssueActivity.objects.get(field="knowledge")
    assert row.squadron_provenance.client_agent == "knowledge:merge"


def test_a_stale_revision_stays_behind_at_the_merge(team, world, path):  # noqa: F811
    path.step(team.pilot)
    old = world.entry("project_profile", "fact", confirmed=False)
    change = {"op": "supersede", "keys": ["F1"], "body": "Five.", "from_source": "x"}
    stale = ok(team.agent.propose(PROFILE, change, item=world.item))["id"]
    good = ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"]
    old.reason = "Changed."
    old.save()
    merge(world.issue)
    assert [Revision.objects.get(pk=pk).status for pk in (stale, good)] == ["proposed", "applied"]


def test_a_claim_nobody_judged_stays_behind_at_the_merge(team, world, say, path):  # noqa: F811
    world.entry("project_profile")
    plan = approved_plan(team, world, say, path)  # its path has no reviewer
    claims = {**RULE, "body": "Anything goes."}
    swap = {"op": "supersede", "keys": ["R1"], "body": "Sometimes."}
    challenge = {"rule": f"{PROFILE}#R1", **WHY}
    waiting = [
        lands(team.agent.propose(PROFILE, claims, item=world.item, plan=plan), 1, "planned")["id"],
        lands(team.agent.propose(PROFILE, FACT, claims, item=world.item, plan=plan), 1, "note", "item_change",
              "planned")["id"],
        lands(team.agent.propose(PROFILE, swap, item=world.item, challenge=challenge), 1, "challenge")["id"],
    ]  # fmt: skip
    fact = lands(team.agent.propose(PROFILE, FACT, item=world.item), 1, "note", "item_change")["id"]
    merge(world.issue)
    assert Revision.objects.get(pk=fact).status == "applied"
    assert {Revision.objects.get(pk=pk).status for pk in waiting} == {"proposed"}
    team.wingman.accept(waiting[0])


def test_only_an_item_under_a_spec_or_design_decides_it(team, world, project, say, path):  # noqa: F811
    spec, design = f"{world.item}/spec", f"{world.item}/design"
    goal = {"op": "add", "kind": "goal", "section": "Goal", "body": "Ship."}
    settle = {"op": "doc", "status": "settled"}
    above = make_issue(project, "Above")
    world.issue.parent = above
    world.issue.save()
    plan = approved_plan(team, world, say, path)
    for other in (make_issue(project, "Unrelated"), above):
        name = f"EP-{other.sequence_id}"
        refused(team.agent.propose(spec, goal, item=name), f"doesn't govern {name}")
        refused(team.agent.propose(design, settle, item=name), f"doesn't govern {name}")
    below, builder = make_issue(project, "Below", parent=world.issue), make_issue(project, "Builder")
    IssueRelation.objects.create(
        issue=world.issue, related_issue=builder, relation_type="implemented_by", project=project
    )
    for other in (world.issue, below, builder):
        lands(team.agent.propose(design, settle, item=f"EP-{other.sequence_id}"), 1, "note", "item_change")
    lands(team.agent.propose(spec, goal, item=f"EP-{below.sequence_id}", plan=plan), 1, "planned")


# two status changes that skip the owner


SETTLE = {"op": "doc", "status": "settled"}


def designed(project, status="approved", *states, linked=True):
    """An idea with a design, built by one item per state: linked with implemented_by, or as its sub-items."""
    idea = make_issue(project, "Idea")
    Doc.objects.create(workspace=project.workspace, kind="design", issue=idea, status=status)
    for group in states:
        state, _ = State.objects.get_or_create(name=group, project=project, workspace=project.workspace, group=group)
        if linked:
            builder = make_issue(project, "Builder", state=state)
            IssueRelation.objects.create(
                issue=idea, related_issue=builder, relation_type="implemented_by", project=project
            )
        else:
            make_issue(project, "Part", state=state, parent=idea)
    return f"EP-{idea.sequence_id}/design"


def test_a_design_settles_at_once_when_its_builders_are_done(team, world, project):  # noqa: F811
    for linked in (True, False):
        design = designed(project, "approved", "completed", "completed", linked=linked)
        lands(team.agent.propose(design, SETTLE), 0, "note", "settle_done")
        assert Doc.objects.get(issue__sequence_id=int(design[3:-7])).status == "settled"
    # cancelled ones don't count, and a drafting design settles too once its build is over
    lands(team.agent.propose(designed(project, "drafting", "completed", "cancelled"), SETTLE), 0, "note", "settle_done")
    building = designed(project, "building", "completed", linked=False)
    lands(team.agent.propose(building, SETTLE), 0, "note", "settle_done")


def test_a_design_with_its_build_not_over_does_not_settle_at_once(team, world, project):  # noqa: F811
    open_one = designed(project, "approved", "completed", "started")
    lands(team.agent.propose(open_one, SETTLE), 1, "note", "item_change")
    lands(team.agent.propose(designed(project, "approved", "completed", "unstarted", linked=False), SETTLE),
          1, "note", "item_change")  # fmt: skip
    lands(team.agent.propose(designed(project, "approved"), SETTLE), 1, "note", "item_change")
    lands(team.agent.propose(designed(project, "approved", "cancelled"), SETTLE), 1, "note", "item_change")
    held(team, team.agent.propose(designed(project, "drafting", "started"), SETTLE), "note", "record")
    # more than the status, or a status other than settled
    done = designed(project, "approved", "completed")
    lands(team.agent.propose(done, {**SETTLE, "summary": "Built."}), 1, "note", "item_change")
    held(team, team.agent.propose(designed(project, "approved", "completed"), {"op": "doc", "status": "building"}),
         "note", "record")  # fmt: skip
    # a spec isn't a design, whatever its item's state
    held(team, team.agent.propose(f"{world.item}/spec", {"op": "doc", "status": "approved"}), "note", "record")


def test_a_features_status_moving_forward_waits_on_its_review(team, world):  # noqa: F811
    steps, item = "feature:EP/steps", world.item
    data = lands(team.agent.propose(steps, {"op": "feature", "status": "beta"}, item=item), 1, "feature_forward")
    team.wingman.accept(data["id"])
    assert Feature.objects.get(slug="steps").status == "beta"
    for back in ("alpha", "planned", "deprecated", "removed"):
        held(team, team.agent.propose(steps, {"op": "feature", "status": back}, item=item), "feature_status")
    held(team, team.agent.propose(steps, {"op": "feature", "status": "live"}), "feature_status")  # no item
    Feature.objects.filter(slug="steps").update(status="deprecated")
    held(team, team.agent.propose(steps, {"op": "feature", "status": "live"}, item=item), "feature_status")
    lands(team.agent.propose("feature:EP/paths", {"op": "feature", "status": "live", "name": "P"}, item=item),
          1, "item_change", "feature_forward")  # fmt: skip
    # a new feature made at a later status moved nothing forward
    assert not Feature.objects.filter(slug="glance").exists()
    held(team, team.agent.propose("feature:EP/glance", {"op": "feature", "status": "live", "name": "G"}, item=item),
         "item_change", "feature_status")  # fmt: skip


def test_a_forward_status_is_not_applied_by_the_merge_alone(team, world, path):  # noqa: F811
    forward = {"op": "feature", "status": "live"}
    waiting = lands(team.agent.propose("feature:EP/steps", forward, item=world.item), 1, "feature_forward")["id"]
    fact = ok(team.agent.propose(PROFILE, FACT, item=world.item))["id"]
    path.step(team.pilot)  # no reviewer on the path
    merge(world.issue)
    assert Revision.objects.get(pk=fact).status == "applied"
    assert Revision.objects.get(pk=waiting).status == "proposed"


def before_these_rules(team):  # noqa: F811
    """The policy as it stood before settle_done and feature_forward: still a policy."""
    old = levels_policy(team.wingman.user.id)
    old["knowledge"] = [rule for rule in old["knowledge"] if rule["id"] not in policy.OPTIONAL]
    set_policy(team.workspace, old)
    assert levels.load(team.workspace.pk) is not None


def test_until_the_policy_names_them_nothing_drops_a_level(team, world, project):  # noqa: F811
    before_these_rules(team)
    lands(team.agent.propose(designed(project, "approved", "completed"), SETTLE), 1, "note", "item_change")
    held(team, team.agent.propose(designed(project, "drafting", "completed"), SETTLE), "note", "record")
    forward = {"op": "feature", "status": "live"}
    held(team, team.agent.propose("feature:EP/steps", forward, item=world.item), "feature_status")
    assert read(team.agent).status_code == 200


def test_what_already_waits_keeps_its_level(browse_inbox, team, world, project):  # noqa: F811
    before_these_rules(team)
    waiting = held(team, team.agent.propose(designed(project, "drafting", "completed"), SETTLE), "note", "record")
    set_policy(team.workspace, levels_policy(team.wingman.user.id))  # the owner accepted the new rules
    refused(team.wingman.decide(waiting["id"]), "only an owner", 403)
    row = Revision.objects.get(pk=waiting["id"])
    assert (row.status, row.level, row.rules) == ("proposed", 2, ["note", "record"])
    assert waiting["id"] in [card["id"] for card in browse_inbox(team.owner.user)["owner"]["results"]]
    team.owner.accept(waiting["id"])


@pytest.fixture
def browse_inbox(workspace):
    def read_inbox(user):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f"/api/workspaces/{workspace.slug}/knowledge/inbox/")
        assert response.status_code == 200, response.content
        return response.json()

    return read_inbox
