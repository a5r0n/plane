# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The context query: the walk, its order and its caps, the two tiers, the version, and who sees what."""

import json

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from plane.db.models import APIToken, IssueLabel, IssueLink, IssueRelation, Label, ProjectMember, State
from plane.ext.knowledge.models import (
    MAX_STATEMENT,
    Doc,
    Entry,
    Feature,
    FeatureChange,
    FeatureRepo,
    Group,
    GroupProject,
    Repo,
    Revision,
)
from plane.ext.models import StepBlock, WorkItemStep
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.test_knowledge_reads import member

pytestmark = pytest.mark.django_db

REASONED = ("rule", "decision", "must_hold")
PLACES = {
    "charter": ("Rules", "rule"),
    "product": ("Rules and decisions", "rule"),
    "project_profile": ("Board rules", "rule"),
    "repo_profile": ("Conventions", "rule"),
    "feature": ("Rules and decisions", "rule"),
    "design": ("Rules and decisions", "decision"),
    "spec": ("Must hold", "must_hold"),
    "reference": ("Content", "rule"),
}


def say(doc, body="Said.", kind=None, section=None, **fields):
    """An entry: what its doc usually holds, unless told otherwise."""
    usual_section, usual_kind = PLACES[doc.kind]
    kind = kind or usual_kind
    if kind in REASONED:
        fields.setdefault("reason", "Because.")
    if kind == "source":
        fields.setdefault("target", "https://docs.test/page")
        section = section or "Sources"
    return Entry.objects.create(doc=doc, kind=kind, section=section or usual_section, body=body, **fields)


def write(workspace, kind, body="Said.", summary="When.", status="", slug="", **anchor):
    """A doc with one entry of the kind it usually holds."""
    doc = Doc.objects.create(workspace=workspace, kind=kind, summary=summary, status=status, slug=slug, **anchor)
    say(doc, body)
    return doc


def key(issue):
    return f"{issue.project.identifier}-{issue.sequence_id}"


def relate(issue, other, kind):
    return IssueRelation.objects.create(issue=issue, related_issue=other, relation_type=kind, project=issue.project)


def link(issue, url, title=""):
    return IssueLink.objects.create(issue=issue, url=url, title=title, project=issue.project)


def put_label(issue, name):
    label, _ = Label.objects.get_or_create(name=name, project=issue.project, workspace=issue.workspace)
    return IssueLabel.objects.create(issue=issue, label=label, project=issue.project)


def propose(doc, **fields):
    fields = {"address": str(doc.address) if doc else "", "reason": "Better.", "level": 2, **fields}
    return Revision.objects.create(workspace=fields.pop("workspace", None) or doc.workspace, doc=doc, **fields)


def get(client, workspace, root="/api/v1/", **query):
    return client.get(f"{root}workspaces/{workspace.slug}/knowledge/context/", query)


@pytest.fixture
def ask(clients, workspace):
    def read(item=None, **query):
        if item is not None:
            query["item"] = key(item)
        response = get(clients.api_key, workspace, **query)
        assert response.status_code == 200, response.content
        return response.json()

    return read


@pytest.fixture
def client_of(workspace):
    def make(user):
        client = APIClient()
        token = APIToken.objects.create(user=user, workspace=workspace, label="t")
        client.credentials(HTTP_X_API_KEY=token.token)
        return client

    return make


def docs(data):
    return [row["address"] for row in data["available"]["docs"]]


def whys(data):
    return {row["address"]: row["why"] for row in data["available"]["docs"]}


def bodies(data):
    return [row["body"] for row in data["binding"]]


@pytest.fixture
def full(workspace, project, create_user):
    """An item with something at every step of the walk."""

    class Full:
        top = make_issue(project, "Top", epic=True)
        parent = make_issue(project, "Parent", parent=top)
        item = make_issue(project, "The item", parent=parent)
        sibling = make_issue(project, "Sibling", parent=parent)
        blocker = make_issue(project, "Blocker")
        idea = make_issue(project, "Idea")
        big_idea = make_issue(project, "Big idea")
        tree = Feature.objects.create(project=project, slug="steps", name="Steps")
        feature = Feature.objects.create(project=project, slug="blocks", name="Blocks", parent=tree)
        sdks = Group.objects.create(workspace=workspace, name="sdks", kind="repo")
        bots = Group.objects.create(workspace=workspace, name="bots", kind="project")
        repo = Repo.objects.create(
            workspace=workspace, name="api", github="acme/api", default_branch="main", group=sdks
        )

    f = Full
    f.repo.projects.add(project)
    GroupProject.objects.create(project=project, group=f.bots)
    put_label(f.item, "repo:api")
    relate(f.idea, f.item, "implemented_by")
    relate(f.big_idea, f.top, "implemented_by")
    relate(f.item, f.blocker, "blocked_by")
    FeatureChange.objects.create(issue=f.item, feature=f.feature)
    anchors = [
        ("spec", {"issue": f.item}),
        ("spec", {"issue": f.parent}),
        ("spec", {"issue": f.top}),
        ("design", {"issue": f.item}),
        ("design", {"issue": f.parent}),
        ("design", {"issue": f.top}),
        ("design", {"issue": f.idea}),
        ("design", {"issue": f.big_idea}),
        ("feature", {"feature": f.feature}),
        ("feature", {"feature": f.tree}),
        ("repo_profile", {"repo": f.repo}),
        ("repo_profile", {"group": f.sdks}),
        ("project_profile", {"project": project}),
        ("product", {"project": project}),
        ("project_profile", {"group": f.bots}),
        ("charter", {}),
    ]
    # written backwards, so an order that comes from the rows' age shows
    made = [write(workspace, kind, f"{kind} {i}", **anchor) for i, (kind, anchor) in reversed([*enumerate(anchors)])]
    f.docs = made[::-1]
    f.in_order = [str(doc.address) for doc in f.docs]
    return f


# the walk


def test_the_walk_gives_every_doc_in_order_and_says_why(ask, full):
    data, f = ask(full.item), full
    assert docs(data) == f.in_order
    me, parent, top = key(f.item), key(f.parent), key(f.top)
    assert list(whys(data).values()) == [
        f"the spec of {me}",
        f"the spec of {parent}, above {me}",
        f"the spec of {top}, above {me}",
        f"design on {me}",
        f"design on {parent}, above {me}",
        f"design on {top}, above {me}",
        f"design on {key(f.idea)}, which {me} implements",
        f"design on {key(f.big_idea)}, which {top} implements",
        f"changed by {me}",
        f"above feature:EP/blocks, which {me} changes",
        f"the repo of {me}",
        "the group of repo:api",
        "the profile of project:EP",
        "the product of project:EP",
        "the group of project:EP",
        "the charter",
    ]
    assert data["start"] == {"at": me, "project": "EP"}
    assert data["stopped"] == [] and data["over_budget"] == []


def test_the_most_specific_docs_rules_come_first(ask, full):
    assert [row["address"].split("#")[0] for row in ask(full.item)["binding"]] == full.in_order


def test_references_on_anything_in_scope_come_last(ask, full, workspace, project):
    on = {
        "r-item": {"issue": full.item},
        "r-parent": {"issue": full.parent},
        "r-idea": {"issue": full.idea},
        "r-feature": {"feature": full.feature},
        "r-tree": {"feature": full.tree},
        "r-repo": {"repo": full.repo},
        "r-repo-group": {"group": full.sdks},
        "r-project": {"project": project},
        "r-project-group": {"group": full.bots},
        "r-workspace": {},
    }
    for slug, anchor in reversed(on.items()):
        write(workspace, "reference", slug=slug, **anchor)
    write(workspace, "reference", slug="r-sibling", issue=full.sibling)
    write(workspace, "reference", slug="r-old", status="retired")
    data = ask(full.item)
    assert docs(data) == full.in_order + [f"ref:{slug}" for slug in on]
    assert whys(data)["ref:r-repo"] == "reference on repo:api"
    assert whys(data)["ref:r-workspace"] == "reference on the workspace"
    assert data["binding"][-1]["address"] == "ref:r-workspace#R1"


def test_a_parents_spec_gives_only_its_goal_and_must_hold(ask, full):
    spec = Doc.objects.get(kind="spec", issue=full.parent)
    for kind, section in [("goal", "Goal"), ("done", "Done"), ("out_of_scope", "Out of scope"), ("question", "Goal")]:
        say(spec, f"parent {kind}", kind, section)
    data = ask(full.item)
    assert [row["body"] for row in data["binding"] if row["address"].startswith(str(spec.address))] == ["spec 1"]
    row = next(row for row in data["available"]["docs"] if row["address"] == str(spec.address))
    assert row["goal"] == [{"address": f"{spec.address}#G1", "body": "parent goal"}]


def test_blockers_and_siblings_come_by_title_and_goal_only(ask, full, workspace):
    for issue in (full.sibling, full.blocker):
        doc = write(workspace, "spec", "secret must hold", issue=issue)
        say(doc, f"goal of {issue.name}", "goal", "Goal")
        say(doc, f"long goal of {issue.name}", "text", "Goal")
    data, me = ask(full.item), key(full.item)

    def row(issue, why):
        address = f"{key(issue)}/spec"
        goal = [
            {"address": f"{address}#G1", "body": f"goal of {issue.name}"},
            {"address": f"{address}#T1", "body": f"long goal of {issue.name}"},
        ]
        return {"address": address, "title": issue.name, "goal": goal, "why": why}

    assert data["available"]["related"] == [
        row(full.blocker, f"blocks {me}"),
        row(full.sibling, f"shares a parent with {me}"),
    ]
    assert "secret" not in json.dumps(data)


def test_a_blocker_that_is_only_a_step_block_is_listed_until_it_closes(ask, project, workspace):
    item, other = make_issue(project, "Waits"), make_issue(project, "Waited for")
    step = WorkItemStep.objects.create(issue=other, title="Merge", project=project, workspace=workspace, sort_order=1)
    block = StepBlock.objects.create(issue=item, related_issue=other, related_step=step, project=project)
    assert [row["title"] for row in ask(item)["available"]["related"]] == ["Waited for"]
    StepBlock.objects.filter(pk=block.pk).update(closed_at=timezone.now())
    assert ask(item)["available"]["related"] == []


@pytest.mark.parametrize("group", ["completed", "cancelled"])
def test_a_closed_items_spec_is_out_but_a_done_ideas_design_stays(ask, full, project, workspace, group):
    ended = State.objects.create(name="Ended", project=project, workspace=workspace, group=group)
    for issue in (full.parent, full.sibling, full.blocker, full.idea):
        issue.state = ended
        issue.save()
    data = ask(full.item)
    gone = f"{key(full.parent)}/spec"
    assert docs(data) == [address for address in full.in_order if address != gone]
    assert "spec 1" not in bodies(data) and "design 6" in bodies(data)
    assert data["available"]["related"] == []


@pytest.mark.parametrize("kind, number, status", [("design", 6, "settled"), ("feature", 8, "retired")])
def test_a_settled_design_and_a_retired_doc_are_out(ask, full, kind, number, status):
    Doc.objects.filter(pk=full.docs[number].pk).update(status=status)
    data = ask(full.item)
    assert docs(data) == full.in_order[:number] + full.in_order[number + 1 :]
    assert f"{kind} {number}" not in bodies(data)


def test_superseded_and_retired_entries_are_out(ask, full):
    for status in ("superseded", "retired"):
        say(full.docs[15], status, status=status)
    assert not {"superseded", "retired"} & set(bodies(ask(full.item)))


# the caps


def chain(project, length):
    """Items one above the other, the lowest first."""
    above, line = None, []
    for i in range(length):
        above = make_issue(project, f"Level {i}", parent=above)
        line.append(above)
    return line[::-1]


def test_a_deep_tree_stops_at_the_cap_and_says_where(ask, project, workspace):
    line = chain(project, 13)  # the item and 12 above it
    for issue in line:
        write(workspace, "spec", issue=issue)
    above, features = None, []
    for i in range(13):
        above = Feature.objects.create(project=project, slug=f"f{i}", name=f"F{i}", parent=above)
        features.insert(0, above)
        write(workspace, "feature", feature=above)
    FeatureChange.objects.create(issue=line[0], feature=features[0])
    data = ask(line[0])
    in_reach = [f"{key(issue)}/spec" for issue in line[:11]] + [f"feature:EP/{row.slug}" for row in features[:11]]
    assert docs(data) == in_reach
    assert data["stopped"] == [
        {"at": key(line[10]), "why": f"more than 10 items above {key(line[0])}"},
        {"at": "feature:EP/f2", "why": "more than 10 features above feature:EP/f12"},
    ]
    assert ask(line[2])["stopped"] == []  # exactly 10 above it


def test_a_tree_past_the_cap_costs_no_more_queries(ask, project):
    def count(issue):
        ask(issue)
        with CaptureQueriesContext(connection) as queries:
            ask(issue)
        return len(queries)

    line = chain(project, 40)
    assert count(line[0]) == count(line[20])


def test_a_loop_of_parents_ends(ask, project, workspace):
    line = chain(project, 3)
    type(line[2]).objects.filter(pk=line[2].pk).update(parent=line[0])
    for issue in line:
        write(workspace, "spec", issue=issue)
    data = ask(line[0])
    assert docs(data) == [f"{key(issue)}/spec" for issue in line] and data["stopped"] == []


def test_related_items_stop_at_their_cap(ask, project, monkeypatch):
    monkeypatch.setattr("plane.ext.knowledge.context.RELATED", 2)
    parent = make_issue(project, "Parent")
    items = [make_issue(project, f"Child {i}", parent=parent) for i in range(4)]
    data = ask(items[0])
    assert [row["title"] for row in data["available"]["related"]] == ["Child 3", "Child 2"]
    assert [row["at"] for row in data["stopped"]] == [key(items[2])]


# the tiers


BOUND = [
    ("spec", "must_hold", "Must hold"),
    ("spec", "out_of_scope", "Out of scope"),
    ("spec", "done", "Done"),
    ("spec", "text", "Must hold"),
    ("spec", "text", "Out of scope"),
    ("spec", "text", "Done"),
    ("spec", "question", "Behaviour"),
    ("spec", "must_hold", "Goal"),
    ("design", "rule", "How it works"),
    ("design", "decision", "How it works"),
    ("design", "question", "Open questions"),
    ("design", "text", "Open questions"),
    ("design", "text", "Rules and decisions"),
    ("charter", "fact", "Rules"),
]
NOT_BOUND = [
    ("spec", "goal", "Goal"),
    ("spec", "text", "Goal"),
    ("spec", "behaviour", "Behaviour"),
    ("design", "text", "How it works"),
    ("design", "fact", "How it works"),
    ("design", "incident", "Rules and decisions"),
    ("design", "source", "Sources"),
]


@pytest.mark.parametrize(
    "bound, doc, kind, section",
    [(True, *row) for row in BOUND] + [(False, *row) for row in NOT_BOUND],
)
def test_what_binds_goes_by_kind_and_by_section(ask, workspace, normal, bound, doc, kind, section):
    made = Doc.objects.create(workspace=workspace, kind=doc, **({} if doc == "charter" else {"issue": normal}))
    entry = say(made, "The words.", kind, section)
    expected = [(entry.address, "The words.", entry.reason, kind)] if bound else []
    found = ask(normal)["binding"]
    assert [(row["address"], row["body"], row.get("reason", ""), row["kind"]) for row in found] == expected


def test_available_has_what_does_not_bind(ask, workspace, normal):
    spec = Doc.objects.create(workspace=workspace, kind="spec", issue=normal)
    say(spec, "Why we do it.", "goal", "Goal")
    say(spec, "At more length.", "text", "Goal")
    design = write(workspace, "design", summary="Read before touching steps.", issue=normal)
    say(design, "It fell over.", "incident", "How it works")
    data = ask(normal)["available"]
    assert [(row["summary"], row["status"], [goal["body"] for goal in row["goal"]]) for row in data["docs"]] == [
        ("", "draft", ["Why we do it.", "At more length."]),
        ("Read before touching steps.", "drafting", []),
    ]
    assert data["incidents"] == [{"address": f"{design.address}#I1", "body": "It fell over.", "reason": ""}]


# the length


LONG = "**The contract**\n\n" + "Every word of it. " * 500


def test_a_long_text_comes_as_its_first_line_and_the_rest_whole(ask, clients, workspace, full):
    """Nothing that binds goes missing or moves, and only a long text outside a statement's section is cut."""
    design, spec = full.docs[3], full.docs[0]
    most = "x" * MAX_STATEMENT
    whole = [
        say(design, most, "text"),
        say(design, most, "rule"),
        say(design, most, "question", "Open questions"),
        say(design, LONG, "text", "Open questions"),
        *(say(spec, LONG, "text", section) for section in ("Must hold", "Out of scope", "Done")),
    ]
    before = [row["address"] for row in ask(full.item)["binding"]]
    size = len(json.dumps(ask(full.item)))
    long = say(design, LONG, "text")
    line = say(design, most + "y", "text")
    data = ask(full.item)
    rows = {row["address"]: row for row in data["binding"]}
    assert [address for address in rows if address not in (long.address, line.address)] == before
    assert len(rows) == len(before) + 2
    for entry in whole:
        assert rows[entry.address]["body"] == entry.body and "cut" not in rows[entry.address]
    assert rows[long.address] == {
        "address": long.address,
        "kind": "text",
        "section": "Rules and decisions",
        "body": "**The contract**",
        "confirmed": False,
        "cut": True,
    }
    assert rows[line.address]["body"] == most and rows[line.address]["cut"] is True
    assert len(json.dumps(data)) - size < 1000
    url = f"/api/v1/workspaces/{workspace.slug}/knowledge/entries/"
    assert clients.api_key.get(url, {"address": long.address}).json()["body"] == LONG


def test_a_long_goal_or_override_is_cut_where_it_repeats(ask, full):
    say(full.docs[0], LONG, "text", "Goal")
    say(Doc.objects.create(workspace=full.item.workspace, kind="spec", issue=full.sibling), LONG, "text", "Goal")
    say(full.docs[10], LONG, "text", reason="Why.", overrides=full.docs[15].entries.get())
    data = ask(full.item)
    [mine] = data["available"]["docs"][0]["goal"]
    [theirs] = next(row for row in data["available"]["related"] if row["title"] == "Sibling")["goal"]
    [over] = next(row for row in data["binding"] if row["address"] == "charter#R1")["overridden_by"]
    assert [(row["body"], row["cut"]) for row in (mine, theirs, over)] == [("**The contract**", True)] * 3


def test_a_long_text_of_blanks_the_database_takes_does_not_break_the_answer(ask, full):
    blank = say(full.docs[3], "\u00a0" * (MAX_STATEMENT + 1), "text")
    [row] = [row for row in ask(full.item)["binding"] if row["address"] == blank.address]
    assert row["body"] == "\u00a0" * MAX_STATEMENT and row["cut"] is True


def test_a_change_past_the_cut_moves_the_version(ask, full):
    long = say(full.docs[3], LONG, "text")
    before = ask(full.item)
    Entry.objects.filter(pk=long.pk).update(body=LONG + "And one more.")
    after = ask(full.item)
    assert after["binding"] == before["binding"] and after["version"] != before["version"]
    assert ask(full.item, fields="version") == {"version": after["version"]}


# which rule wins


def test_an_accepted_override_stands_beside_the_charter_rule(ask, full):
    ruled = full.docs[15].entries.get()
    over = say(full.docs[10], "Not here.", overrides=ruled, reason="This repo has no CI.")
    data = {row["address"]: row for row in ask(full.item)["binding"]}
    assert data["charter#R1"]["overridden_by"] == [
        {"address": over.address, "body": "Not here.", "reason": "This repo has no CI."}
    ]
    assert data[over.address]["overrides"] == "charter#R1"
    assert "overridden_by" not in data["repo:api/profile#R1"]


@pytest.mark.parametrize("kind, section", [("fact", "Deploy"), ("behaviour", "Runbook"), ("text", "Conventions")])
def test_an_override_of_any_kind_shows(ask, full, kind, section):
    over = say(full.docs[10], "Not here.", kind, section, reason="Why.", overrides=full.docs[15].entries.get())
    data = {row["address"]: row for row in ask(full.item)["binding"]}
    assert over.address not in data
    assert [row["address"] for row in data["charter#R1"]["overridden_by"]] == [over.address]


def test_a_parents_override_shows_only_as_its_must_hold(ask, full):
    ruled, spec = full.docs[15].entries.get(), Doc.objects.get(kind="spec", issue=full.parent)
    say(spec, "Not in scope.", "behaviour", "Behaviour", reason="Why.", overrides=ruled)
    over = say(spec, "In scope.", overrides=ruled)
    data = {row["address"]: row for row in ask(full.item)["binding"]}
    assert [row["address"] for row in data["charter#R1"]["overridden_by"]] == [over.address]


def test_a_proposed_override_is_only_pending(ask, full):
    waiting = propose(full.docs[10], operations=[{"op": "add", "overrides": "charter#R1"}])
    data = ask(full.item)
    assert "overridden_by" not in next(row for row in data["binding"] if row["address"] == "charter#R1")
    assert [row["revision"] for row in data["available"]["pending"]] == [str(waiting.pk)]


def test_an_override_out_of_scope_does_not_show(ask, full, workspace, project):
    other = Repo.objects.create(workspace=workspace, name="web", kind="system")
    other.projects.add(project)
    profile = write(workspace, "repo_profile", repo=other)
    say(profile, "Elsewhere.", overrides=full.docs[15].entries.get())
    data = ask(full.item)
    assert all("overridden_by" not in row for row in data["binding"]) and "Elsewhere" not in json.dumps(data)


def test_a_floor_rule_gives_way_to_nothing(ask, full):
    ruled = full.docs[15].entries.get()
    say(full.docs[10], "Not here.", overrides=ruled)
    Entry.objects.filter(pk=ruled.pk).update(floor=True)
    assert all("overridden_by" not in row for row in ask(full.item)["binding"])


def test_a_challenged_rule_shows_the_pending_challenge(ask, full):
    rule = full.docs[10].entries.get()
    said = {"why": "It blocks us.", "alternative": "Ask first.", "improves": "Speed."}
    waiting = propose(full.docs[10], challenge=said, challenged=rule)
    propose(full.docs[10], challenge=said, challenged=rule, status="rejected")
    found = {row["address"]: row.get("challenges", []) for row in ask(full.item)["binding"]}
    assert found.pop(rule.address) == [{"revision": str(waiting.pk), **said}]
    assert not any(found.values())


# groups


def test_a_repo_groups_and_a_project_groups_rules_apply(ask, workspace, project):
    """Nothing over the API makes a group yet, so these are made here."""
    sdks = Group.objects.create(workspace=workspace, name="sdks", kind="repo")
    bots = Group.objects.create(workspace=workspace, name="bots", kind="project")
    write(workspace, "repo_profile", "Every SDK is typed.", group=sdks)
    write(workspace, "project_profile", "Every bot has an owner.", group=bots)
    repo = Repo.objects.create(workspace=workspace, name="py", github="acme/py", default_branch="main")
    repo.projects.add(project)
    item = make_issue(project, "In no group")
    put_label(item, "repo:py")
    assert bodies(ask(item)) == []
    repo.group = sdks
    repo.save()
    GroupProject.objects.create(project=project, group=bots)
    for query in ({"item": item}, {"address": "repo:py/profile"}):
        assert bodies(ask(**query)) == ["Every SDK is typed.", "Every bot has an owner."]
    assert bodies(ask(address="project:EP/profile")) == ["Every bot has an owner."]


# sources, pending revisions and budgets


def test_an_unreadable_source_is_listed_with_the_readable_ones(ask, full):
    feature, repo = full.docs[8], full.docs[10]
    say(feature, "The plan.", "source", target="https://claude.ai/artifact/abc")
    say(feature, "The code.", "source", target="repo:web:README.md", readable=True)
    say(repo, "The wiki.", "source", target="https://wiki.test/x", required=True)
    link(full.item, "https://claude.ai/artifact/def", "Design")
    rows = ask(full.item)["available"]["sources"]
    assert [(row["target"], row["readable"], row["required"], row["address"]) for row in rows] == [
        ("https://claude.ai/artifact/abc", False, False, "feature:EP/blocks#S1"),
        ("repo:web:README.md", True, False, "feature:EP/blocks#S2"),
        ("https://wiki.test/x", False, True, "repo:api/profile#S1"),
        ("https://claude.ai/artifact/def", False, True, None),
    ]
    assert [rows[0]["why"], rows[3]["why"]] == [f"changed by {key(full.item)}", f"linked from {key(full.item)}"]


@pytest.mark.parametrize(
    "url, readable",
    [
        ("https://plane.test/test-workspace/browse/EP-1/", True),
        ("https://plane.test/elsewhere/browse/EP-1/", False),
        ("https://github.com/Acme/api/blob/main/README.md", True),
        ("https://github.com/acme/other", False),
        ("https://github.com/acme/api/issues/4", True),
        ("https://docs.test/any/page", True),
        ("https://docs.test.evil.test/any/page", False),
        ("https://claude.ai/code/artifact/abc", False),
        ("https://claude.ai/artifact/abc", False),
        ("ftp://docs.test/x", False),
        ("https://[bad", False),
        ("https://github.com/acme/api/pull/12", None),
        ("https://github.com/acme/api/pull/12/files", None),
        ("https://claude.ai/code/session_01AbC", None),
    ],
)
def test_which_links_agents_can_open(ask, full, settings, workspace, url, readable):
    """None is a link that isn't a source at all."""
    settings.WEB_URL = "https://plane.test"
    assert workspace.slug == "test-workspace"
    say(full.docs[15], "Our docs.", "source", target="https://docs.test/", readable=True)
    say(full.docs[15], "Closed.", "source", target="https://claude.ai/", readable=False)
    say(full.docs[10], "Not the charter's word.", "source", target="https://github.com/acme/other", readable=True)
    link(full.item, url)
    found = [row["readable"] for row in ask(full.item)["available"]["sources"] if row["address"] is None]
    assert found == ([] if readable is None else [readable])


def test_pending_revisions_of_docs_in_scope_are_listed(ask, full, workspace, project):
    here = propose(full.docs[8], reason="A feature fix.")
    propose(full.docs[8], status="applied")
    propose(full.docs[8], status="rejected")
    propose(write(workspace, "design", issue=full.sibling))
    fresh = make_issue(project, "Fresh")
    new = propose(None, workspace=workspace, address=f"{key(fresh)}/design", issue=fresh, level=1)
    assert ask(full.item)["available"]["pending"] == [
        {
            "revision": str(here.pk),
            "address": "feature:EP/blocks",
            "reason": "A feature fix.",
            "level": 2,
            "waits_on": "owner",
        }
    ]
    found = ask(fresh)["available"]["pending"]
    assert [(row["revision"], row["waits_on"]) for row in found] == [(str(new.pk), "review")]


def test_a_doc_over_its_budget_is_named(ask, full):
    Doc.objects.filter(pk=full.docs[15].pk).update(budget=2)
    say(full.docs[15], "Two.")
    say(full.docs[15], "Prose.", "text")
    say(full.docs[15], "Read it.", "source")
    assert ask(full.item)["over_budget"] == []
    say(full.docs[15], "Three.")
    assert ask(full.item)["over_budget"] == [{"address": "charter", "statements": 3, "budget": 2}]


# the version


def test_the_same_inputs_give_the_same_version(ask, full):
    first = ask(full.item)["version"]
    Entry.objects.update(last_cited_at=timezone.now(), last_confirmed_at=timezone.now(), updated_at=timezone.now())
    Doc.objects.update(updated_at=timezone.now())
    assert ask(full.item)["version"] == first and len(first) == 64
    assert ask(full.item, fields="version") == {"version": first}
    assert ask(full.sibling)["version"] != first


def test_the_version_does_not_depend_on_the_rows_order(ask, full):
    links, words = ["https://a.test/", "https://b.test/"], ["One.", "Second."]

    def build(flip):
        Entry.all_objects.filter(body__in=words).delete()  # for good, so their keys are free again
        IssueLink.objects.filter(issue=full.item).delete()
        for url in links[:: -1 if flip else 1]:
            link(full.item, url)
        for body in words[:: -1 if flip else 1]:
            entry = say(full.docs[15], body, "incident")
            Entry.objects.filter(pk=entry.pk).update(key=f"I{100 + len(body)}")  # the keys count up with each build
        return ask(full.item)

    straight = build(flip=False)
    flipped = build(flip=True)
    assert straight["available"]["sources"] != flipped["available"]["sources"]
    assert straight["version"] == flipped["version"]


def test_swapping_two_parents_moves_the_version(ask, project, workspace):
    """It reverses whose must hold wins, and nothing else."""
    line = chain(project, 3)
    for issue in line:
        write(workspace, "spec", issue=issue)
    rows = type(line[0]).objects
    before = ask(line[0])
    rows.filter(pk=line[0].pk).update(parent=line[2])
    rows.filter(pk=line[2].pk).update(parent=line[1])
    rows.filter(pk=line[1].pk).update(parent=None)
    after = ask(line[0])
    assert docs(after) == [docs(before)[0], docs(before)[2], docs(before)[1]]
    assert sorted(whys(after).items()) == sorted(whys(before).items())
    assert after["version"] != before["version"]


def test_reading_a_parent_does_not_move_the_version(ask, project, workspace):
    """A read creates a missing spec, which says nothing yet."""
    parent = make_issue(project, "Parent")
    item = make_issue(project, "Item", parent=parent)
    before = ask(item)
    ask(parent)
    made = Doc.objects.get(issue=parent)
    assert ask(item) == before
    waiting = propose(made)
    assert [row["revision"] for row in ask(item)["available"]["pending"]] == [str(waiting.pk)]
    say(made)
    assert docs(ask(item))[1] == str(made.address)


MOVES = {
    "a body": lambda f: Entry.objects.filter(doc=f.docs[15]).update(body="Other."),
    "a reason": lambda f: Entry.objects.filter(doc=f.docs[15]).update(reason="Other."),
    "confirmed": lambda f: Entry.objects.filter(doc=f.docs[15]).update(confirmed=True),
    "an entry": lambda f: say(f.docs[8], "New."),
    "an override": lambda f: Entry.objects.filter(doc=f.docs[10]).update(overrides=f.docs[15].entries.get()),
    "a challenge": lambda f: propose(  # made in a doc that isn't in scope, so it isn't also a pending one
        write(f.item.workspace, "design", issue=f.sibling), challenged=f.docs[15].entries.get()
    ),
    "a doc's status": lambda f: Doc.objects.filter(pk=f.docs[6].pk).update(status="building"),
    "a summary": lambda f: Doc.objects.filter(pk=f.docs[6].pk).update(summary="Other."),
    "a doc": lambda f: Doc.objects.filter(pk=f.docs[6].pk).update(status="settled"),
    "a goal": lambda f: say(f.docs[1], "New.", "goal", "Goal"),
    "an incident": lambda f: say(f.docs[8], "Fell.", "incident", "Failure modes"),
    "a source": lambda f: say(f.docs[8], "Read.", "source"),
    "a link": lambda f: link(f.item, "https://a.test/"),
    "a sibling's title": lambda f: type(f.item).objects.filter(pk=f.sibling.pk).update(name="Other"),
    "a proposal": lambda f: propose(f.docs[8]),
    "a budget": lambda f: Doc.objects.filter(pk=f.docs[15].pk).update(budget=0),
}


@pytest.mark.parametrize("what", MOVES)
def test_each_part_moves_the_version(ask, full, what):
    before = ask(full.item)["version"]
    MOVES[what](full)
    assert ask(full.item)["version"] != before


def test_where_the_walk_stops_moves_the_version(ask, project):
    line = chain(project, 12)
    before = ask(line[0])
    assert before["stopped"]
    type(line[0]).objects.filter(pk=line[10].pk).update(parent=None)
    assert ask(line[0])["stopped"] == [] and ask(line[0])["version"] != before["version"]


# work with no item


def test_a_feature_gives_its_rules_and_incidents(ask, full):
    say(full.docs[8], "It fell over.", "incident", "Failure modes")
    FeatureRepo.objects.create(feature=full.feature, repo=full.repo, folder="src")
    data = ask(address="feature:EP/blocks")
    assert docs(data) == full.in_order[8:]
    assert bodies(data)[:2] == ["feature 8", "feature 9"]
    assert [row["body"] for row in data["available"]["incidents"]] == ["It fell over."]
    assert list(whys(data).values())[:3] == [
        "the feature asked about",
        "above feature:EP/blocks",
        "implements feature:EP/blocks",
    ]
    assert data["start"] == {"at": "feature:EP/blocks", "project": "EP"} and data["available"]["related"] == []


def test_a_repo_names_its_project_when_it_serves_several(ask, full, other_project, workspace):
    everything = full.in_order[10:]
    assert docs(ask(address="repo:api/profile")) == everything
    full.repo.projects.add(other_project)
    write(workspace, "project_profile", project=other_project)
    data = ask(address="repo:api/profile")
    assert docs(data) == ["repo:api/profile", "group:sdks/profile", "charter"]
    assert data["start"] == {"at": "repo:api", "project": None}
    assert docs(ask(address="repo:api/profile", project="EP")) == everything
    assert docs(ask(address="repo:api/profile", project="OT")) == [
        "repo:api/profile",
        "group:sdks/profile",
        "project:OT/profile",
        "charter",
    ]


@pytest.mark.parametrize("form", ["profile", "product"])
def test_a_project_starts_at_its_profile(ask, full, form):
    data = ask(address=f"project:EP/{form}")
    assert docs(data) == full.in_order[12:] and data["start"] == {"at": "project:EP", "project": "EP"}


@pytest.mark.parametrize(
    "status, query",
    [
        (400, {}),
        (400, {"item": "EP-1", "address": "project:EP/profile"}),
        (400, {"address": "charter"}),
        (400, {"address": "EP-1/spec"}),
        (400, {"address": "nonsense"}),
        (400, {"address": "repo:api/profile#R1"}),
        (400, {"address": "project:EP/profile", "project": "EP"}),
        (400, {"item": "EP-1", "project": "EP"}),
        (400, {"item": "EP-1", "fields": "binding"}),
        (400, {"item": "EP-\x001"}),
        (404, {"item": "nonsense"}),
        (404, {"item": "EP-999"}),
        (404, {"address": "feature:EP/none"}),
        (404, {"address": "repo:none/profile"}),
        (404, {"address": "repo:api/profile", "project": "OT"}),
        (404, {"address": "project:NO/profile"}),
    ],
)
def test_a_bad_question_says_what_is_wrong(clients, workspace, full, status, query):
    response = get(clients.api_key, workspace, **query)
    assert response.status_code == status and response.json()["error"]


def test_the_web_app_reads_the_same(clients, workspace, full, ask):
    response = get(clients.session, workspace, "/api/", item=key(full.item))
    assert response.status_code == 200 and response.json() == ask(full.item)


# who sees what

STARTS = [
    {"address": "feature:EP/blocks"},
    {"address": "repo:api/profile"},
    {"address": "project:EP/profile"},
    {"address": "project:EP/product"},
]


@pytest.mark.parametrize("role", [None, 15, 20])
def test_someone_outside_the_project_gets_nothing_from_it(client_of, workspace, full, other_project, role):
    """Not a workspace admin either."""
    user = member(workspace, "outsider", [other_project] if role else [], workspace_role=role or 15)
    client = client_of(user)
    for query in [{"item": key(full.item)}, *STARTS]:
        response = get(client, workspace, **query)
        assert response.status_code == 404, query
        missing = {name: text.replace("EP", "NO").replace("api", "no") for name, text in query.items()}
        hidden, absent = response.json()["error"], get(client, workspace, **missing).json()["error"]
        assert hidden.replace("EP", "NO").replace("api", "no") == absent


def test_someone_outside_the_workspace_is_refused(client_of, full, workspace):
    from plane.db.models import User

    stranger = User.objects.create(email="stranger@plane.so", username="stranger")
    assert get(client_of(stranger), workspace, item=key(full.item)).status_code == 403


@pytest.fixture
def mixed(workspace, project, other_project):
    """An item of project OT, tied in every way to things in EP that all say "hidden"."""

    class Mixed:
        item = make_issue(other_project, "Mine")
        parent = make_issue(project, "hidden parent")
        idea = make_issue(project, "hidden idea")
        blocker = make_issue(project, "hidden blocker")
        tree = Feature.objects.create(project=project, slug="hidden-tree", name="hidden")
        feature = Feature.objects.create(project=project, slug="hidden-feature", name="hidden", parent=tree)
        repo = Repo.objects.create(workspace=workspace, name="hidden-repo", kind="system")

    m = Mixed
    type(m.item).objects.filter(pk=m.item.pk).update(parent=m.parent)
    m.item.refresh_from_db()
    relate(m.idea, m.item, "implemented_by")
    relate(m.item, m.blocker, "blocked_by")
    m.repo.projects.add(project)
    put_label(m.item, "repo:hidden-repo")
    FeatureRepo.objects.create(feature=m.feature, repo=m.repo)
    FeatureChange.objects.create(issue=m.item, feature=m.feature)
    say(write(workspace, "spec", "hidden", issue=m.parent), "hidden goal", "goal", "Goal")
    say(write(workspace, "spec", "hidden", issue=m.blocker), "hidden goal", "goal", "Goal")
    charter = write(workspace, "charter", "Open to all.")
    m.design = write(workspace, "design", "hidden", issue=m.idea)
    say(m.design, "hidden question", "question", "Open questions")
    for feature in (m.feature, m.tree):
        doc = write(workspace, "feature", "hidden", feature=feature)
        say(doc, "hidden", "source", target="https://hidden.test/", required=True)
        say(doc, "hidden", overrides=charter.entries.get())
        propose(doc, reason="hidden", challenge={"why": "hidden"}, challenged=charter.entries.get())
    write(workspace, "reference", "hidden", slug="hidden-ref", feature=m.feature)
    write(workspace, "repo_profile", "hidden", repo=m.repo)
    return m


def test_nothing_from_a_project_the_caller_is_not_in(client_of, workspace, project, other_project, mixed):
    query = {"item": key(mixed.item)}
    inside = get(client_of(member(workspace, "both", [project, other_project])), workspace, **query).json()
    assert len(inside["available"]["docs"]) == 7  # what there is to hide: parent, idea, two features, a reference...
    assert inside["available"]["sources"] and inside["available"]["related"] and inside["available"]["pending"]
    charter = next(row for row in inside["binding"] if row["address"] == "charter#R1")
    assert charter["overridden_by"] and charter["challenges"]

    response = get(client_of(member(workspace, "one", [other_project])), workspace, **query)
    assert response.status_code == 200
    text = response.content.decode()
    hidden = [key(mixed.parent), key(mixed.idea), key(mixed.blocker), "EP", "hidden"]
    assert not [word for word in hidden if word in text]
    assert bodies(response.json()) == ["Open to all."]
    assert docs(response.json()) == [f"{key(mixed.item)}/spec", "charter"]


def test_where_the_walk_stops_names_nothing_hidden(client_of, workspace, project, other_project):
    """Long lines of items and features in EP, above an item in OT."""
    item, line = make_issue(other_project, "Mine"), chain(project, 12)
    type(item).objects.filter(pk=item.pk).update(parent=line[0])
    above = None
    for i in range(12):
        above = Feature.objects.create(project=project, slug=f"f{i}", name=f"F{i}", parent=above)
    FeatureChange.objects.create(issue=item, feature=above)
    both = client_of(member(workspace, "both", [project, other_project]))
    assert len(get(both, workspace, item=key(item)).json()["stopped"]) == 2
    one = client_of(member(workspace, "one", [other_project]))
    assert get(one, workspace, item=key(item)).json()["stopped"] == []


def test_a_limited_guest_gets_nothing_of_other_peoples_items(client_of, workspace, project, full):
    project.guest_view_all_features = False
    project.save()
    guest = member(workspace, "guest", [project], role=5)
    type(full.item).objects.filter(pk=full.item.pk).update(created_by=guest)
    for issue in (full.sibling, full.blocker):
        say(write(workspace, "spec", issue=issue), "another's goal", "goal", "Goal")
    response = get(client_of(guest), workspace, item=key(full.item))
    assert response.status_code == 200
    data = response.json()
    assert docs(data) == [f"{key(full.item)}/spec", f"{key(full.item)}/design", "charter"]
    assert data["available"]["related"] == [] and data["start"]["project"] == "EP"
    for word in ("Parent", "Sibling", "Blocker", "another's", key(full.parent), key(full.top)):
        assert word not in response.content.decode()
    ProjectMember.objects.filter(member=guest).update(role=15)
    assert docs(get(client_of(guest), workspace, item=key(full.item)).json()) == full.in_order


def test_a_limited_guest_gets_no_proposal_on_a_doc_to_be(client_of, workspace, project, normal):
    project.guest_view_all_features = False
    project.save()
    guest = member(workspace, "guest", [project], role=5)
    type(normal).objects.filter(pk=normal.pk).update(created_by=guest)
    waiting = propose(None, workspace=workspace, address="project:EP/product", reason="Not for guests.")
    waiting.projects.add(project)

    def pending():
        data = get(client_of(guest), workspace, item=key(normal)).json()
        return [row["revision"] for row in data["available"]["pending"]]

    assert pending() == []
    ProjectMember.objects.filter(member=guest).update(role=15)
    assert pending() == [str(waiting.pk)]


def test_a_caller_in_one_of_a_repos_projects_must_still_name_it(client_of, workspace, project, other_project, full):
    full.repo.projects.add(other_project)
    write(workspace, "project_profile", project=other_project)
    client = client_of(member(workspace, "one", [other_project]))
    data = get(client, workspace, address="repo:api/profile").json()
    assert docs(data) == ["repo:api/profile", "group:sdks/profile", "charter"]
    assert data["start"] == {"at": "repo:api", "project": None}
    named = get(client, workspace, address="repo:api/profile", project="OT").json()
    assert "project:OT/profile" in docs(named)


def test_a_read_creates_the_items_missing_spec_and_no_other(ask, project):
    parent = make_issue(project, "Parent")
    item = make_issue(project, "Item", parent=parent)
    ask(item)
    assert list(Doc.objects.values_list("issue_id", flat=True)) == [item.pk]
