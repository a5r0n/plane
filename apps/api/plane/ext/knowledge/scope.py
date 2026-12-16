# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The walk: which docs apply to an item, a feature, a repo or a project, in order, and why each one does.

It reads level by level for every start at once, so a page of items costs the queries of one, and it goes
only through what its reader may read."""

from dataclasses import dataclass, field

from django.db.models import Q

from plane.db.models import IssueLabel, IssueRelation
from plane.ext.knowledge.levels import BINDING_SECTIONS, binds
from plane.ext.knowledge.models import ANCHORS, Doc, Entry, FeatureChange, FeatureRepo, GroupProject, Repo
from plane.ext.knowledge.specs import is_closed

LEVELS_UP = 10  # how far the walk climbs, through items and through features
LABEL = "repo:"
KIND, DOC = Entry.Kind, Doc.Kind
PROSE = {KIND.TEXT, KIND.FACT, KIND.BEHAVIOUR}  # what a section gives its meaning to
LISTED = {KIND.SOURCE, KIND.INCIDENT}  # these have lists of their own
ENDED = ("settled", "retired", "closed")  # a doc in one of these has left every context
LARGE = ("description_html", "description_json", "description_binary", "description_stripped")


# what an entry says, by its kind or, for prose, by its section


def is_goal(entry):
    return entry.kind == KIND.GOAL or (entry.section == "Goal" and entry.kind in PROSE)


def is_done(entry):
    return entry.kind == KIND.DONE or (entry.section == "Done" and entry.kind in PROSE)


def is_must_hold(entry):
    said = entry.section == "Must hold" and entry.kind not in LISTED | {KIND.QUESTION}
    return entry.kind == KIND.MUST_HOLD or said


def is_question(entry):
    return entry.kind == KIND.QUESTION or (entry.section == "Open questions" and entry.kind not in LISTED)


def is_binding(entry):
    if entry.kind in LISTED or (is_goal(entry) and entry.section not in BINDING_SECTIONS - {"Goal"}):
        return False
    return is_question(entry) or binds(entry)


def name_of(issue):
    return f"{issue.project.identifier}-{issue.sequence_id}"


@dataclass
class Placed:
    """A doc in scope. `above` marks a parent's spec, of which only the Goal and Must hold apply."""

    doc: Doc
    why: str
    entries: list
    above: bool = False

    @property
    def binding(self):
        return [entry for entry in self.entries if is_binding(entry) and (not self.above or is_must_hold(entry))]


@dataclass
class Scope:
    """What one start has in scope; every list runs from the most specific to the least."""

    item: object = None
    feature: object = None
    repo: object = None
    project: object = None
    spec: object = None  # the item's own, closed or not
    above: list = field(default_factory=list)  # the items above it, nearest first
    ideas: list = field(default_factory=list)  # (idea, the item that implements it)
    features: list = field(default_factory=list)  # (feature, why)
    repos: list = field(default_factory=list)  # (repo, why)
    labels: list = field(default_factory=list)  # the item's repo: labels
    has_repo: bool = False  # whether one of them has a Repo record that serves its project
    changes: bool = False  # whether the item names a feature it changes
    docs: list = field(default_factory=list)  # Placed
    unwritten: list = field(default_factory=list)  # addresses in scope that have no doc yet
    empty: list = field(default_factory=list)  # pks of specs above with nothing in them, no more in scope than none
    stopped: list = field(default_factory=list)  # {"at", "why"}: where a cap cut the walk

    def __post_init__(self):
        if self.item is not None:
            self.project = self.item.project
        elif self.feature is not None:
            self.project = self.feature.project

    def entries(self):
        return [entry for placed in self.docs for entry in placed.entries]


def climb(starts, load):
    """({start pk: the rows above it, nearest first}, {pk of each start the cap cut short}). A loop ends where
    it closes, and a parent the reader can't read ends the line without a word."""
    known, lines = {row.pk: row for row in starts}, {row.pk: [row] for row in starts}

    def next_up(line):
        pk = line[-1].parent_id
        return None if pk in {row.pk for row in line} else pk

    for level in range(LEVELS_UP + 1):
        wanted = {pk: next_up(line) for pk, line in lines.items() if len(line) == level + 1}
        missing = {pk for pk in wanted.values() if pk} - set(known)
        if missing:
            known.update({row.pk: row for row in load(missing)})
        found = {pk: known[up] for pk, up in wanted.items() if up in known}
        if level == LEVELS_UP:
            return {pk: line[1:] for pk, line in lines.items()}, set(found)
        for pk, row in found.items():
            lines[pk].append(row)


class Walk:
    """Fills the scopes of these starts, as one reader sees them."""

    def __init__(self, reader, scopes):
        self.reader, self.scopes = reader, scopes
        self.items = [scope for scope in scopes if scope.item is not None]
        if self.items:
            self._climb_items()
            self._find_ideas()
            self._find_labels()
        self._climb_features()
        self._find_feature_repos()
        for scope in scopes:
            if scope.repo is not None:
                scope.repos = [(scope.repo, "the repo asked about")]
        self._place()

    # what hangs together

    def _issues(self, pks):
        return self.reader.issues().filter(pk__in=pks).select_related("project", "state").defer(*LARGE)

    def _climb_items(self):
        lines, cut = climb([scope.item for scope in self.items], self._issues)
        for scope in self.items:
            scope.above = lines[scope.item.pk]
            if scope.item.pk in cut:
                top = name_of(scope.above[-1])
                scope.stopped.append({"at": top, "why": f"more than {LEVELS_UP} items above {name_of(scope.item)}"})

    def _find_ideas(self):
        line = {issue.pk for scope in self.items for issue in (scope.item, *scope.above)}
        rows = IssueRelation.objects.filter(relation_type="implemented_by", related_issue__in=line)
        rows = list(rows.values_list("related_issue_id", "issue_id"))
        ideas = {issue.pk: issue for issue in self._issues({idea for _, idea in rows})} if rows else {}
        of = {}
        for builder, idea in rows:
            if idea in ideas:
                of.setdefault(builder, []).append(ideas[idea])
        for scope in self.items:
            seen = {scope.item.pk, *(issue.pk for issue in scope.above)}
            for builder in (scope.item, *scope.above):
                for idea in sorted(of.get(builder.pk, []), key=name_of):
                    if idea.pk not in seen:
                        seen.add(idea.pk)
                        scope.ideas.append((idea, builder))

    def _find_labels(self):
        rows = IssueLabel.objects.filter(
            issue__in=[scope.item.pk for scope in self.items],
            label__deleted_at__isnull=True,
            label__name__startswith=LABEL,
        )
        labels = {}
        for issue_id, name in rows.values_list("issue_id", "label__name"):
            labels.setdefault(issue_id, set()).add(name)
        names = {name.removeprefix(LABEL) for found in labels.values() for name in found}
        if not names:
            return
        # whether a label has its record isn't secret from who sees the label; what the record holds is
        repos = {repo.name: repo for repo in Repo.objects.filter(workspace__slug=self.reader.slug, name__in=names)}
        pks = [repo.pk for repo in repos.values()]
        serves = set(Repo.projects.through.objects.filter(repo__in=pks).values_list("repo_id", "project_id"))
        readable = set(self.reader.repos().filter(pk__in=pks).values_list("pk", flat=True))
        for scope in self.items:
            scope.labels = sorted(labels.get(scope.item.pk, ()))
            for label in scope.labels:
                repo = repos.get(label.removeprefix(LABEL))
                if repo is None or (repo.pk, scope.item.project_id) not in serves:
                    continue
                scope.has_repo = True
                if repo.pk in readable:
                    scope.repos.append((repo, f"the repo of {name_of(scope.item)}"))

    def _climb_features(self):
        changed = {}
        pks = [scope.item.pk for scope in self.items]
        for issue_id, feature_id in FeatureChange.objects.filter(issue__in=pks).values_list("issue_id", "feature_id"):
            changed.setdefault(issue_id, set()).add(feature_id)

        def load(pks):
            return self.reader.features().filter(pk__in=pks).select_related("project")

        wanted = {pk for found in changed.values() for pk in found}
        features = {row.pk: row for row in load(wanted)} if wanted else {}
        features.update({scope.feature.pk: scope.feature for scope in self.scopes if scope.feature is not None})
        if features:
            lines, cut = climb(list(features.values()), load)
        for scope in self.scopes:
            if scope.item is not None:
                scope.changes = scope.item.pk in changed
                own = [features[pk] for pk in changed.get(scope.item.pk, ()) if pk in features]
                tail, first = f", which {name_of(scope.item)} changes", f"changed by {name_of(scope.item)}"
            else:
                own = [scope.feature] if scope.feature is not None else []
                tail, first = "", "the feature asked about"
            own.sort(key=address_of_feature)
            above = [
                (level, row, f"above {address_of_feature(feature)}{tail}")
                for feature in own
                for level, row in enumerate(lines[feature.pk])
            ]
            above.sort(key=lambda found: found[0])
            seen = set()
            for row, why in [*((row, first) for row in own), *((row, why) for _, row, why in above)]:
                if row.pk not in seen:
                    seen.add(row.pk)
                    scope.features.append((row, why))
            for feature in own:
                if feature.pk in cut:
                    why = f"more than {LEVELS_UP} features above {address_of_feature(feature)}"
                    scope.stopped.append({"at": address_of_feature(lines[feature.pk][-1]), "why": why})

    def _find_feature_repos(self):
        """Work on a feature with no item has no label, so every repo that implements it counts."""
        asked = [scope for scope in self.scopes if scope.feature is not None]
        for scope in asked:
            links = FeatureRepo.objects.filter(feature=scope.feature).values("repo")
            why = f"implements {address_of_feature(scope.feature)}"
            scope.repos = [(repo, why) for repo in self.reader.repos().filter(pk__in=links).order_by("name")]

    # the docs on it

    def _place(self):
        project_ids = {scope.project.pk for scope in self.scopes if scope.project is not None}
        joined = GroupProject.objects.filter(project__in=project_ids).values_list("project_id", "group_id")
        group_ids = dict(joined)
        groups = {repo.group_id for scope in self.scopes for repo, _ in scope.repos} | set(group_ids.values())
        self.groups = {group.pk: group for group in self.reader.groups().filter(pk__in=groups - {None})}
        places = {id(scope): self._places(scope, group_ids) for scope in self.scopes}

        if self.items:
            self.reader.specs([scope.item.pk for scope in self.items])  # creates what's missing
        anchors = {}
        for found in places.values():
            for _, anchor, target, _ in found:
                anchors.setdefault(anchor, set()).add(target and target.pk)
        wanted = Q()
        for anchor, pks in anchors.items():
            wanted |= Q(**{f"{anchor}__in": pks}) if anchor else Q(**WORKSPACE)
        docs = {}
        for doc in self.reader.docs().filter(wanted):
            docs.setdefault((doc.kind, doc.anchor, doc.anchor and getattr(doc, f"{doc.anchor}_id")), []).append(doc)
        by_pk = {doc.pk: doc for found in docs.values() for doc in found}
        entries = {}
        for entry in Entry.objects.filter(doc__in=by_pk, status=Entry.Status.ACTIVE):
            entry.doc = by_pk[entry.doc_id]
            entries.setdefault(entry.doc_id, []).append(entry)

        for scope in self.scopes:
            for kind, anchor, target, why in places[id(scope)]:
                found = docs.get((kind, anchor, target and target.pk), [])
                own = kind == DOC.SPEC and target == scope.item
                if own and found:
                    scope.spec = Placed(found[0], why, entries.get(found[0].pk, []))
                if kind == DOC.SPEC and is_closed(target):
                    continue
                if not found and kind != DOC.REFERENCE:
                    scope.unwritten.append(str(Doc(kind=kind, **({anchor: target} if anchor else {})).address))
                for doc in sorted(found, key=lambda doc: doc.slug):
                    above = kind == DOC.SPEC and not own
                    if above and doc.pk not in entries:
                        scope.empty.append(doc.pk)  # a mere read creates one
                    elif doc.status not in ENDED:
                        scope.docs.append(Placed(doc, why, entries.get(doc.pk, []), above))

    def _places(self, scope, group_ids):
        """(doc kind, anchor, its target, why) for all that may apply, in the walk's order."""
        found, hung = [], []  # hung: what a reference may hang on, with its name

        def on(kind, anchor, target, why, name):
            found.append((kind, anchor, target, why))
            if (anchor, target, name) not in hung:
                hung.append((anchor, target, name))

        if scope.item is not None:
            me = name_of(scope.item)
            on(DOC.SPEC, "issue", scope.item, f"the spec of {me}", me)
            for issue in scope.above:
                on(DOC.SPEC, "issue", issue, f"the spec of {name_of(issue)}, above {me}", name_of(issue))
            on(DOC.DESIGN, "issue", scope.item, f"design on {me}", me)
            for issue in scope.above:
                on(DOC.DESIGN, "issue", issue, f"design on {name_of(issue)}, above {me}", name_of(issue))
            for idea, builder in scope.ideas:
                why = f"design on {name_of(idea)}, which {name_of(builder)} implements"
                on(DOC.DESIGN, "issue", idea, why, name_of(idea))
        for feature, why in scope.features:
            on(DOC.FEATURE, "feature", feature, why, address_of_feature(feature))
        for repo, why in scope.repos:
            on(DOC.REPO_PROFILE, "repo", repo, why, repo.label)
        for repo, _ in scope.repos:
            group = self.groups.get(repo.group_id)
            if group is not None and ("group", group, f"group:{group.name}") not in hung:
                on(DOC.REPO_PROFILE, "group", group, f"the group of {repo.label}", f"group:{group.name}")
        if scope.project is not None:
            name = f"project:{scope.project.identifier}"
            on(DOC.PROJECT_PROFILE, "project", scope.project, f"the profile of {name}", name)
            on(DOC.PRODUCT, "project", scope.project, f"the product of {name}", name)
            group = self.groups.get(group_ids.get(scope.project.pk))
            if group is not None:
                on(DOC.PROJECT_PROFILE, "group", group, f"the group of {name}", f"group:{group.name}")
        on(DOC.CHARTER, None, None, "the charter", "the workspace")
        return found + [(DOC.REFERENCE, anchor, target, f"reference on {name}") for anchor, target, name in hung]


WORKSPACE = {f"{name}__isnull": True for name in ANCHORS}


def address_of_feature(feature):
    return f"feature:{feature.project.identifier}/{feature.slug}"


def walk_items(reader, pks):
    """The scopes of those of these items the reader can read."""
    issues = reader.issues().filter(pk__in=pks).select_related("project", "state").defer(*LARGE)
    scopes = [Scope(item=issue) for issue in issues]
    Walk(reader, scopes)
    return scopes
