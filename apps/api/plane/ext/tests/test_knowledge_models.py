# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The knowledge tables and what they refuse, through the model and straight at the database."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from plane.db.models import IssueComment
from plane.ext.knowledge.models import (
    ANCHORED,
    Citation,
    Doc,
    Entry,
    EntryWatch,
    Feature,
    FeatureChange,
    FeatureRepo,
    Group,
    GroupProject,
    LevelsPolicy,
    Repo,
    Revision,
)
from plane.ext.models import WorkItemStep
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import levels_policy, run_in_threads

pytestmark = pytest.mark.django_db


def add(doc, kind="fact", body="The sky is blue.", **fields):
    fields.setdefault("section", Doc.SECTIONS[doc.kind][0])
    return Entry.objects.create(doc=doc, kind=kind, body=body, **fields)


def refused(match, make):
    with pytest.raises(ValidationError, match=match):
        make()


@pytest.fixture
def charter(workspace):
    return Doc.objects.create(workspace=workspace, kind="charter")


@pytest.fixture
def repo(workspace, project):
    repo = Repo.objects.create(workspace=workspace, name="api", github="acme/api", default_branch="main")
    repo.projects.add(project)
    return repo


@pytest.fixture
def feature(project):
    return Feature.objects.create(project=project, slug="steps", name="Steps")


@pytest.fixture
def spec(workspace, normal):
    return Doc.objects.create(workspace=workspace, kind="spec", issue=normal)


# entries: length, reason, keys


def test_a_statement_stops_at_400_characters(charter):
    add(charter, body="é" * 400)
    refused("at most 400 characters", lambda: add(charter, body="é" * 401))
    refused("at most 400 characters", lambda: add(charter, kind="source", body="x" * 401, target="https://a.test"))


def test_a_text_block_holds_longer_prose(charter):
    assert len(add(charter, kind="text", body="x" * 5000).body) == 5000


@pytest.mark.parametrize("kind", ["rule", "decision", "must_hold"])
@pytest.mark.parametrize("reason", ["", "  \n"])
def test_a_binding_statement_needs_a_reason(charter, kind, reason):
    refused("needs a reason", lambda: add(charter, kind=kind, reason=reason))
    assert add(charter, kind=kind, reason="Because.").pk


@pytest.mark.parametrize("change", [{"body": "x" * 401}, {"reason": ""}, {"body": " "}, {"key": ""}])
def test_the_database_refuses_too(charter, change):
    entry = add(charter, kind="rule", reason="Because.")
    with pytest.raises(IntegrityError), transaction.atomic():
        Entry.objects.filter(pk=entry.pk).update(**change)


def test_an_edit_is_checked_like_a_new_entry(charter):
    entry = add(charter, kind="rule", reason="Because.")
    entry.reason = ""
    refused("needs a reason", entry.save)


def test_keys_count_up_per_kind(charter):
    made = [add(charter), add(charter), add(charter, kind="rule", reason="x"), add(charter, kind="done")]
    assert [entry.key for entry in made] == ["F1", "F2", "R1", "DN1"]
    assert made[2].address == "charter#R1"


@pytest.mark.parametrize("soft", [True, False])
def test_a_key_is_never_reused(charter, soft):
    add(charter)
    last = add(charter)
    stale = Doc.objects.get(pk=charter.pk)
    last.delete(soft=soft)
    stale.save()
    assert add(charter).key == "F3"


def test_a_refused_entry_takes_no_key_and_can_be_fixed(charter):
    entry = Entry(doc=charter, kind="rule", section="Rules", body="Do.")
    refused("needs a reason", entry.save)
    entry.reason = "Because."
    entry.save()
    assert entry.key == "R1"


@pytest.mark.django_db(transaction=True)
def test_entries_added_at_once_get_their_own_keys(charter):
    keys = run_in_threads(4, lambda: add(charter).key)
    assert sorted(keys) == ["F1", "F2", "F3", "F4"]


def test_a_section_belongs_to_the_docs_kind(spec):
    refused("no section", lambda: add(spec, section="Failure modes"))
    assert "Failure modes" in Doc.SECTIONS["feature"] and "Failure modes" in Doc.SECTIONS["repo_profile"]


def test_only_a_source_has_a_target(charter):
    refused("a source needs a target", lambda: add(charter, kind="source"))
    refused("only a source", lambda: add(charter, readable=True))


def test_a_floor_is_a_charter_rule_that_nothing_overrides(charter, spec):
    refused("only a rule", lambda: add(charter, floor=True))
    refused("only a charter rule", lambda: add(spec, kind="rule", reason="x", floor=True))
    floor = add(charter, kind="rule", reason="x", floor=True)
    rule = add(charter, kind="rule", reason="x")
    fact = add(charter)
    refused("floor rule", lambda: add(spec, kind="rule", reason="x", overrides=floor))
    refused("names a rule", lambda: add(spec, kind="rule", reason="x", overrides=fact))
    assert add(spec, kind="rule", reason="x", overrides=rule).overrides == rule


# docs


@pytest.fixture
def anchors(project, repo, feature, normal, workspace):
    return {
        "project": project,
        "repo": repo,
        "feature": feature,
        "issue": normal,
        "repo group": Group.objects.create(workspace=workspace, name="sdks", kind="repo"),
        "project group": Group.objects.create(workspace=workspace, name="bots", kind="project"),
    }


ADDRESSES = {
    ("charter", None): "charter",
    ("product", "project"): "project:EP/product",
    ("project_profile", "project"): "project:EP/profile",
    ("project_profile", "project group"): "group:bots/profile",
    ("repo_profile", "repo"): "repo:api/profile",
    ("repo_profile", "repo group"): "group:sdks/profile",
    ("feature", "feature"): "feature:EP/steps",
    ("design", "issue"): "EP-{n}/design",
    ("spec", "issue"): "EP-{n}/spec",
}


def field(anchor):
    return anchor.split()[-1]


def test_each_kind_of_doc_takes_its_own_anchor_and_address(workspace, anchors, normal):
    for kind in Doc.Kind.values:
        for name in [None, *anchors]:
            fields = {field(name): anchors[name]} if name else {}

            def make():
                slug = f"ref-{name or 'none'}".replace(" ", "-") if kind == "reference" else ""
                return Doc.objects.create(workspace=workspace, kind=kind, slug=slug, **fields)

            if kind == "reference":
                assert str(make().address).startswith("ref:ref-")
            elif (kind, name) in ADDRESSES:
                doc = make()
                assert str(doc.address) == ADDRESSES[kind, name].format(n=normal.sequence_id)
                assert doc.status == Doc.STATUSES[kind][0]
                with pytest.raises((ValidationError, IntegrityError)), transaction.atomic():
                    make()  # one doc per address
            else:
                refused("anchored", make)


def test_two_anchors_are_refused(workspace, project, repo):
    refused(
        "anchored",
        lambda: Doc.objects.create(workspace=workspace, kind="reference", slug="x", project=project, repo=repo),
    )


def test_every_kind_is_described():
    for table in (ANCHORED, Doc.STATUSES, Doc.SECTIONS):
        assert set(table) == set(Doc.Kind.values)
    assert set(Entry.PREFIXES) == set(Entry.Kind.values)
    assert len(set(Entry.PREFIXES.values())) == len(Entry.PREFIXES)


def test_status_slug_and_budget(workspace, charter, spec):
    refused("can't be", lambda: Doc.objects.create(workspace=workspace, kind="reference", slug="a", status="building"))
    refused("valid slug", lambda: Doc.objects.create(workspace=workspace, kind="reference", slug="Not Ok"))
    assert (charter.soft_budget, spec.soft_budget) == (30, None)
    charter.budget = 12
    assert charter.soft_budget == 12


# repos, groups, features


def test_a_code_repo_needs_github_and_a_system_does_not(workspace):
    refused("GitHub", lambda: Repo.objects.create(workspace=workspace, name="web"))
    cluster = Repo.objects.create(workspace=workspace, name="cluster", kind="system")
    assert (cluster.label, cluster.owner_merges) == ("repo:cluster", False)


def test_names_are_unique_and_stay_reserved(workspace, repo):
    Group.objects.create(workspace=workspace, name="shared", kind="repo")
    repo.delete()
    for make in (
        lambda: Group.objects.create(workspace=workspace, name="shared", kind="project"),
        lambda: Repo.objects.create(workspace=workspace, name="api", kind="system"),
    ):
        with pytest.raises((ValidationError, IntegrityError)), transaction.atomic():
            make()
    refused("valid repo name", lambda: Repo.objects.create(workspace=workspace, name="a/b", kind="system"))


def test_groups_hold_one_kind(workspace, project, repo):
    repos = Group.objects.create(workspace=workspace, name="sdks", kind="repo")
    projects = Group.objects.create(workspace=workspace, name="bots", kind="project")
    repo.group = projects
    refused("repo group", repo.save)
    refused("project group", lambda: GroupProject.objects.create(project=project, group=repos))
    assert GroupProject.objects.create(project=project, group=projects).group == projects


def test_features_form_a_tree_in_one_project(project, other_project, feature):
    child = Feature.objects.create(project=project, slug="step-blocks", name="Step blocks", parent=feature)
    feature.parent = child
    refused("under itself", feature.save)
    refused("same project", lambda: Feature.objects.create(project=other_project, slug="x", name="X", parent=child))
    assert set(Feature.Status.values) == {"planned", "alpha", "beta", "live", "deprecated", "removed"}


def test_a_feature_spans_repos_and_folders_and_items_change_it(feature, repo, normal):
    FeatureRepo.objects.create(feature=feature, repo=repo)
    link = FeatureRepo.objects.create(feature=feature, repo=repo, folder="packages/steps/")
    assert link.folder == "packages/steps"
    FeatureChange.objects.create(issue=normal, feature=feature)
    assert list(normal.squadron_changes.values_list("feature__slug", flat=True)) == ["steps"]
    with pytest.raises(IntegrityError), transaction.atomic():
        FeatureChange.objects.create(issue=normal, feature=feature)


def test_a_watch_keeps_a_clean_path(charter, repo):
    assert EntryWatch.objects.create(entry=add(charter), repo=repo, path="src//steps/").path == "src/steps"


# revisions, citations, the levels policy


def test_a_revision_needs_a_reason(workspace, spec):
    revision = Revision.objects.create(workspace=workspace, doc=spec, reason="Asked for.", operations=[{"op": "add"}])
    assert revision.status == "proposed"
    refused("needs a reason", lambda: Revision.objects.create(workspace=workspace, reason=" "))
    refused("L0, L1 or L2", lambda: Revision.objects.create(workspace=workspace, reason="x", level=3))
    spec.baseline = revision
    spec.save()
    assert Doc.objects.get(pk=spec.pk).baseline == revision


def test_a_citation_is_in_a_comment_or_a_step_note(charter, project, create_user):
    item = make_issue(project, "Cites")
    common = {"project": project, "workspace": project.workspace, "issue": item}
    comment = IssueComment.objects.create(actor=create_user, comment_html="<p>charter#F1</p>", **common)
    step = WorkItemStep.objects.create(title="Plan", **common)
    entry = add(charter)
    Citation.objects.create(entry=entry, issue=item, comment=comment)
    Citation.objects.create(entry=entry, issue=item, step=step)
    for wrong in ({}, {"comment": comment, "step": step}, {"comment": comment}):
        with pytest.raises(IntegrityError), transaction.atomic():
            Citation.objects.create(entry=entry, issue=item, **wrong)
    assert entry.citations.count() == 2


def test_a_workspace_has_one_levels_policy(workspace):
    LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy())
    with pytest.raises((ValidationError, IntegrityError)), transaction.atomic():
        LevelsPolicy.objects.create(workspace=workspace, policy=levels_policy())


def test_hard_deleting_an_item_takes_its_docs(spec, normal):
    add(spec)
    normal.delete(soft=False)
    assert not Doc.all_objects.filter(pk=spec.pk).exists()
