# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Apply a revision's operations to the one doc its address names, creating what isn't there yet.

Nothing here decides who may apply: `run` always writes, and the caller rolls back what may only be proposed.
Every write goes through a model's save(), where the rules live."""

import copy

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import ForeignKey, Max

from plane.db.models import Issue, Project, WorkspaceMember
from plane.ext.knowledge.addresses import Address, AddressError, clean_path, parse
from plane.ext.knowledge.models import (
    Doc,
    Entry,
    EntryWatch,
    Feature,
    FeatureChange,
    FeatureRepo,
    Group,
    LevelsPolicy,
    Repo,
)

GAP = 1000.0  # sort_order spacing
MAX_OPERATIONS = 100


class RevisionError(ValueError):
    """The revision can't be proposed or applied as it stands."""


TEXT, FLAG, COUNT, LIST, OBJECT = "text", "true or false", "a whole number", "a list", "an object"
TYPES = {TEXT: str, FLAG: bool, COUNT: int, LIST: list, OBJECT: dict}

ENTRY = {
    "section": TEXT,
    "body": TEXT,
    "reason": TEXT,
    "floor": FLAG,
    "overrides": TEXT,
    "watches": LIST,
    "from_source": TEXT,
    "target": TEXT,
    "readable": FLAG,
    "required": FLAG,
    "public_docs": FLAG,
}
FIELDS = {
    "repo": {
        "kind": TEXT,
        "github": TEXT,
        "default_branch": TEXT,
        "owner_merges": FLAG,
        "group": TEXT,
        "add_projects": LIST,
        "remove_projects": LIST,
    },
    "feature": {"name": TEXT, "status": TEXT, "parent": TEXT, "add_repos": LIST, "remove_repos": LIST},
    "doc": {"summary": TEXT, "status": TEXT, "budget": COUNT, "anchor": OBJECT},
    "changes": {"add": LIST, "remove": LIST},
    "add": {"kind": TEXT, **ENTRY},
    "edit": {"key": TEXT, **ENTRY},
    "supersede": {"keys": LIST, "kind": TEXT, **ENTRY},
    "retire": {"key": TEXT},
    "levels": {"policy": OBJECT},
}
NEEDS = {
    "add": ("kind", "section", "body"),
    "edit": ("key",),
    "supersede": ("keys", "body"),
    "retire": ("key",),
    "levels": ("policy",),
}
CLEARS = ("group", "overrides", "parent", "budget")  # null empties these
# only one kind of address has the record behind these
ONLY_ON = {"repo": "repo", "feature": "feature", "changes": "spec", "levels": "levels"}
ENTRY_COLUMNS = ("section", "body", "reason", "floor", "from_source", "target", "readable", "required", "public_docs")


def check(operations):
    """Refuse operations that are malformed whatever the state of the doc."""
    if not isinstance(operations, list) or not operations:
        raise RevisionError("operations must be a list with at least one operation")
    if len(operations) > MAX_OPERATIONS:
        raise RevisionError(f"a revision takes at most {MAX_OPERATIONS} operations")
    for op in operations:
        name = op.get("op") if isinstance(op, dict) else None
        if not isinstance(name, str) or name not in FIELDS:
            raise RevisionError(f"an operation's op is one of {', '.join(FIELDS)}")
        fields = {key: value for key, value in op.items() if key != "op"}
        unknown = sorted(set(fields) - set(FIELDS[name]))
        if unknown:
            raise RevisionError(f"{name} takes no {', '.join(unknown)}; it takes {', '.join(FIELDS[name])}")
        missing = [key for key in NEEDS.get(name, ()) if key not in fields]
        if missing:
            raise RevisionError(f"{name} needs {', '.join(missing)}")
        if not set(fields) - ({"key"} if name == "edit" else set()):
            raise RevisionError(f"{name} changes nothing")
        for key, value in fields.items():
            kind = FIELDS[name][key]
            if value is None and key in CLEARS:
                continue
            if not isinstance(value, TYPES[kind]) or (kind == COUNT and isinstance(value, bool)):
                raise RevisionError(f"{name}: {key} must be {kind}")


def lock(workspace_id, address):
    """One write at a time per doc, held to the end of the transaction, also while the doc doesn't exist.
    A spec's or design's item is locked first: a step write holds that when its effects come for the doc."""
    if address.form in ("spec", "design"):
        where = {"project__identifier": address.project, "sequence_id": address.number}
        items = Issue.all_objects.filter(workspace_id=workspace_id, **where)
        list(items.select_for_update(of=("self",)).only("pk"))
    name = f"squadron-knowledge:{workspace_id}:{address.doc}"
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [name])


def explain(exc):
    """A model's refusal as one line."""
    if hasattr(exc, "message_dict"):
        return "; ".join(
            text if name == "__all__" else f"{name}: {text}"
            for name, texts in exc.message_dict.items()
            for text in texts
        )
    return "; ".join(exc.messages)


def entry_state(entry):
    """What a revision may change on an entry, as it stands."""
    return {
        "kind": entry.kind,
        "status": entry.status,
        **{name: getattr(entry, name) for name in ENTRY_COLUMNS},
        "overrides": entry.overrides.address if entry.overrides else None,
        "watches": [f"repo:{watch.repo.name}:{watch.path}" for watch in entry.watches.all()],
    }


def repo_state(repo):
    return {
        "kind": repo.kind,
        "github": repo.github,
        "default_branch": repo.default_branch,
        "owner_merges": repo.owner_merges,
        "group": repo.group.name if repo.group else None,
        "projects": identifiers(repo.projects.all()),
    }


def feature_state(feature):
    return {
        "name": feature.name,
        "status": feature.status,
        "parent": feature.parent.slug if feature.parent else None,
        "repos": [
            {"repo": link.repo.name, "folder": link.folder} for link in feature.repo_links.select_related("repo")
        ],
    }


def identifiers(projects):
    return list(projects.order_by("identifier").values_list("identifier", flat=True))


class Edit:
    """One run of a revision over the doc at `address`, seeing only what `reader` sees."""

    def __init__(self, workspace_id, address, reader, author_id, cause=None):
        self.workspace_id, self.address, self.reader = workspace_id, address, reader
        self.author_id, self.cause = author_id, cause
        self.anchor = None  # the anchor's field name on Doc, None for the workspace
        self.on = None  # the anchor itself, None while it doesn't exist
        self.doc = reader.doc_at(address)
        self.touched = []  # entry keys
        self.changed = []  # per operation: ([each entry it changes, as it was], the entry it leaves), or None
        self._find_anchor()
        self.existed = self.doc is not None or self.on is not None or self.address.form in ("charter", "levels")
        self.reached_before = self.reach() if self.existed else set()

    def _find_anchor(self):
        form, reader, address = self.address.form, self.reader, self.address
        if form in ("charter", "levels"):
            return
        if form == "reference":
            if self.doc is not None:
                self.anchor = self.doc.anchor
                self.on = getattr(self.doc, self.anchor) if self.anchor else None
            return
        self.anchor = {"spec": "issue", "design": "issue", "profile": "project", "product": "project"}.get(form, form)
        if self.anchor == "issue":
            where = {"project__identifier": address.project, "sequence_id": address.number}
            self.on = reader.issues().filter(**where).select_related("project").first()
        elif self.anchor == "project":
            self.on = reader.visible_projects().filter(identifier=address.project).first()
        elif self.anchor == "feature":
            self.on = reader.features().filter(project__identifier=address.project, slug=address.name).first()
        else:
            self.on = {"repo": reader.repos, "group": reader.groups}[self.anchor]().filter(name=address.name).first()
        if self.on is None and self.anchor not in ("repo", "feature"):
            raise RevisionError(f"{address.doc}: no such {'item' if self.anchor == 'issue' else self.anchor}")

    @property
    def issue(self):
        return self.on if self.anchor == "issue" else None

    @property
    def workspace_wide(self):
        return self.anchor is None

    def reach(self):
        """The ids of the projects the doc reaches."""
        if self.anchor is None:
            found = Project.objects.filter(workspace_id=self.workspace_id)
        elif self.on is None:
            return set()
        elif self.anchor == "project":
            return {self.on.pk}
        elif self.anchor in ("issue", "feature"):
            return {self.on.project_id}
        elif self.anchor == "repo":
            found = self.on.projects.all()
        elif self.on.kind == Group.Kind.REPO:
            found = Project.objects.filter(squadron_repos__group=self.on)
        else:
            found = Project.objects.filter(squadron_group__group=self.on)
        return set(found.values_list("pk", flat=True))

    def governs(self, issue):
        """Whether the doc speaks about `issue`. What this very revision adds to its reach doesn't count,
        except on something it creates."""
        if self.anchor == "issue":
            above = self.on
            seen = set()
            while above is not None and above.pk not in seen:
                if above.pk == issue.pk:
                    return True
                seen.add(above.pk)
                above = above.parent
            return False
        if self.anchor is None:
            return True
        return issue.project_id in (self.reached_before if self.existed else self.reach())

    def state(self, name):
        """What a `doc`, `repo`, `feature`, `changes` or `levels` operation changes, as it stands; None while there
        is none."""
        if name == "levels":
            row = LevelsPolicy.objects.filter(workspace_id=self.workspace_id).first()
            return row and {"policy": row.policy}
        if name == "changes":
            links = FeatureChange.objects.filter(issue=self.on)
            named = links.values_list("feature__project__identifier", "feature__slug")
            return {"changes": sorted(str(Address("feature", project=p, name=s)) for p, s in named)}
        if name == "doc":
            return self.doc and {"summary": self.doc.summary, "status": self.doc.status, "budget": self.doc.budget}
        return self.on and {"repo": repo_state, "feature": feature_state}[name](self.on)

    def run(self, operations):
        """Write every operation; returns them with a `result` each: what they touched, and how it was."""
        check(operations)
        done = []
        for op in operations:
            name = op["op"]
            if name in ONLY_ON and self.address.form != ONLY_ON[name]:
                raise RevisionError(f"{name} goes with a {ONLY_ON[name]} address, not {self.address.doc}")
            if self.address.form == "levels" and name != "levels":
                raise RevisionError(f"'levels' takes only the levels operation, not {name}")
            self.changed.append(None)
            try:
                result = getattr(self, f"_{name}")({key: value for key, value in op.items() if key != "op"})
            except ValidationError as exc:
                raise RevisionError(f"{name}: {explain(exc)}") from None
            except AddressError as exc:
                raise RevisionError(f"{name}: {exc}") from None
            done.append({**op, "result": result})
        if any(op["op"] == "repo" for op in done):
            self._need_doc()  # last, so a `doc` operation still finds none before it
        return done

    # records

    def _save(self, row):
        adding = row._state.adding
        skip = {field.name for field in row._meta.fields if isinstance(field, ForeignKey)} | {"key"}
        if isinstance(row, Doc):
            skip.add("status")  # its clean() fills and checks it
        row.clean_fields(exclude=skip)
        options = {"created_by_id": self.author_id} if adding else {}
        if isinstance(row, Entry) and not adding:  # what confirms or cites it may write at the same time
            names = {field.name for field in row._meta.concrete_fields if not field.primary_key}
            options["update_fields"] = names - {"confirmed", "last_confirmed_at", "last_cited_at"}
        row.save(**options)

    def _levels(self, data):
        """Replace the whole policy."""
        before = self.state("levels")
        row = LevelsPolicy.objects.filter(workspace_id=self.workspace_id).first() or LevelsPolicy(
            workspace_id=self.workspace_id
        )
        row.policy = data["policy"]
        self._save(row)
        members = WorkspaceMember.objects.filter(workspace_id=self.workspace_id, is_active=True)
        known = {str(pk) for pk in members.values_list("member_id", flat=True)}
        for user_id in row.policy["reviewers"]:
            if user_id not in known:
                raise RevisionError(f"levels: reviewer {user_id} is not a member of this workspace")
        return {"before": before}

    def _projects(self, names):
        out = []
        for name in names:
            found = isinstance(name, str) and self.reader.visible_projects().filter(identifier=name).first()
            if not found:
                raise RevisionError(f"repo: no project {name!r}")
            out.append(found)
        return out

    def _repo(self, data):
        before = self.state("repo")
        repo = self.on or Repo(workspace_id=self.workspace_id, name=self.address.name)
        for field in ("kind", "github", "default_branch", "owner_merges"):
            if field in data:
                setattr(repo, field, data[field])
        if "group" in data:
            repo.group = None
            if data["group"] is not None:
                repo.group = self.reader.groups().filter(name=data["group"]).first()
                if repo.group is None:
                    raise RevisionError(f"repo: no group {data['group']!r}")
        self._save(repo)
        repo.projects.add(*self._projects(data.get("add_projects", [])))
        repo.projects.remove(*self._projects(data.get("remove_projects", [])))
        if not repo.projects.exists():
            raise RevisionError("repo: a repo serves at least one project, or nobody could read it")
        self.on = repo
        return {"before": before}

    def _feature(self, data):
        before = self.state("feature")
        feature = self.on
        if feature is None:
            project = self.reader.visible_projects().filter(identifier=self.address.project).first()
            if project is None:
                raise RevisionError(f"feature: no project {self.address.project!r}")
            if "name" not in data:
                raise RevisionError("feature: a new feature needs a name")
            feature = Feature(project=project, slug=self.address.name)
        for field in ("name", "status"):
            if field in data:
                setattr(feature, field, data[field])
        if "parent" in data:
            feature.parent = None
            if data["parent"] is not None:
                feature.parent = Feature.objects.filter(project=feature.project, slug=data["parent"]).first()
                if feature.parent is None:
                    raise RevisionError(f"feature: no feature {data['parent']!r} in {self.address.project}")
        self._save(feature)
        for repo, folder in self._folders(data.get("remove_repos", [])):
            FeatureRepo.objects.filter(feature=feature, repo=repo, folder=folder).delete()
        for repo, folder in self._folders(data.get("add_repos", [])):
            if not FeatureRepo.objects.filter(feature=feature, repo=repo, folder=folder).exists():
                FeatureRepo.objects.create(feature=feature, repo=repo, folder=folder)
        self.on = feature
        return {"before": before}

    def _folders(self, values):
        out = []
        for value in values:
            if not isinstance(value, dict) or not set(value) <= {"repo", "folder"}:
                raise RevisionError('feature: a repo is {"repo": <name>, "folder": <path>}, the folder optional')
            name, folder = value.get("repo"), value.get("folder") or ""
            repo = isinstance(name, str) and self.reader.repos().filter(name=name).first()
            if not repo:
                raise RevisionError(f"feature: no repo {name!r}")
            if not isinstance(folder, str):
                raise RevisionError("feature: a folder must be text")
            out.append((repo, _short(clean_path(folder).rstrip("/"), FeatureRepo, "folder") if folder else ""))
        return out

    def _changes(self, data):
        before = self.state("changes")
        links = FeatureChange.objects.filter(issue=self.on)
        for feature in self._features(data.get("remove", [])):
            links.filter(feature=feature).delete()
        for feature in self._features(data.get("add", [])):
            FeatureChange.objects.get_or_create(issue=self.on, feature=feature)
        return {"before": before}

    def _features(self, values):
        out = []
        for value in values:
            address = parse(value)
            found = address.form == "feature" and self.reader.features().filter(
                project__identifier=address.project, slug=address.name
            )
            feature = found.first() if found else None
            if feature is None:
                raise RevisionError(f"changes: no feature {value!r}")
            out.append(feature)
        return out

    # the doc

    def _kind(self):
        form = self.address.form
        if form == "group":
            return Doc.Kind.REPO_PROFILE if self.on.kind == Group.Kind.REPO else Doc.Kind.PROJECT_PROFILE
        return {"repo": Doc.Kind.REPO_PROFILE, "profile": Doc.Kind.PROJECT_PROFILE}.get(form, form)

    def _new_doc(self):
        if self.on is None and self.anchor is not None:
            raise RevisionError(f"{self.address.doc}: no such {self.anchor}; create it first, with a {self.anchor} op")
        doc = Doc(workspace_id=self.workspace_id, kind=self._kind())
        if self.address.form == "reference":
            doc.slug = self.address.name
        if self.anchor:
            setattr(doc, self.anchor, self.on)
        return doc

    def _need_doc(self):
        if self.doc is None:
            doc = self._new_doc()
            self._save(doc)
            self.doc = doc
        return self.doc

    def _doc(self, data):
        before = self.state("doc")
        if "anchor" in data:
            if self.address.form != "reference" or self.doc is not None:
                raise RevisionError("doc: only a new reference takes an anchor")
            self._anchor_reference(data["anchor"])
        doc = self.doc or self._new_doc()
        for field in ("summary", "status", "budget"):
            if field in data:
                setattr(doc, field, data[field])
        self._save(doc)
        self.doc = doc
        return {"before": before}

    def _anchor_reference(self, value):
        """{"project": "KEY"}, {"repo": name}, {"group": name}, {"feature": address} or {"item": "KEY-1"}."""
        forms = {"project": "project:{}/profile", "repo": "repo:{}/profile", "group": "group:{}/profile"}
        forms |= {"feature": "{}", "item": "{}/spec"}
        if len(value) != 1 or not set(value) <= set(forms) or not all(isinstance(v, str) for v in value.values()):
            raise RevisionError(f"doc: an anchor is one of {', '.join(forms)}")
        ((name, target),) = value.items()
        address = parse(forms[name].format(target))
        if address.form != {"project": "profile", "item": "spec"}.get(name, name):
            raise RevisionError(f"doc: {target!r} is not a {name}")
        at = Edit(self.workspace_id, address, self.reader, self.author_id)
        if at.on is None:
            raise RevisionError(f"doc: no {name} {target!r}")
        self.anchor, self.on = at.anchor, at.on

    # entries

    def _active(self, key):
        # locked, so it can't be confirmed between this read and the write
        entries = Entry.objects.select_for_update(of=("self",)).filter(doc=self.doc, key=key)
        entry = self.doc and isinstance(key, str) and entries.first()
        if not entry:
            raise RevisionError(f"no entry {self.address.doc}#{key}")
        if entry.status != Entry.Status.ACTIVE:
            raise RevisionError(f"{entry.address} is {entry.status}: only an active entry changes")
        return entry

    def _fill(self, entry, data):
        for field in ENTRY_COLUMNS:
            if field in data:
                setattr(entry, field, data[field])
        if "overrides" in data:
            entry.overrides = None
            if data["overrides"] is not None:
                address = parse(data["overrides"])
                entry.overrides = self.reader.entry_at(address) if address.key else None
                if entry.overrides is None:
                    raise RevisionError(f"no entry {data['overrides']!r} to override")
                if entry.overrides.status != Entry.Status.ACTIVE:
                    raise RevisionError(f"{data['overrides']} is {entry.overrides.status}: override an active rule")

    def _watch(self, entry, values):
        """Replace the watches; those on repos the caller can't see stay."""
        EntryWatch.objects.filter(entry=entry, repo__in=self.reader.repos()).delete()
        seen = set()
        for value in values:
            address = parse(value)
            if address.form != "file" or address.heading:
                raise RevisionError(f"{value!r} is not a repo path, such as repo:api:src/app.py")
            repo = self.reader.repos().filter(name=address.name).first()
            if repo is None:
                raise RevisionError(f"no repo {address.name!r} to watch")
            path = _short(address.path.rstrip("/"), EntryWatch, "path")
            if (repo.pk, path) not in seen:
                seen.add((repo.pk, path))
                EntryWatch.objects.create(entry=entry, repo=repo, path=path)

    def _create(self, entry, data, watches=()):
        """Save a new entry from `data`, with copies of `watches` unless `data` names its own."""
        self._fill(entry, data)
        if self.cause:
            entry.from_issue = self.cause.issue
            entry.from_comment, entry.from_step = self.cause.comment, self.cause.step
        self._save(entry)
        for watch in watches:
            EntryWatch.objects.create(entry=entry, repo=watch.repo, path=watch.path)
        if "watches" in data:
            self._watch(entry, data["watches"])
        self.touched.append(entry.key)

    def _add(self, data):
        doc = self._need_doc()
        last = Entry.objects.filter(doc=doc).aggregate(last=Max("sort_order"))["last"] or 0
        entry = Entry(doc=doc, kind=data["kind"], sort_order=last + GAP)
        self._create(entry, data)
        self.changed[-1] = ([], entry)
        return {"touches": [entry.key], "before": None}

    def _edit(self, data):
        entry = self._active(data["key"])
        if "body" in data and entry.kind != Entry.Kind.TEXT:
            raise RevisionError(f"edit: {entry.address} is cited by its words, so supersede it to change them")
        words = [
            field for field in ("body", "target") if data.get(field, getattr(entry, field)) != getattr(entry, field)
        ]
        if entry.confirmed and words:
            raise RevisionError(f"edit: {entry.address} is confirmed, so supersede it to change its {words[0]}")
        before, old = entry_state(entry), copy.copy(entry)
        self._fill(entry, data)
        self._save(entry)
        if "watches" in data:
            self._watch(entry, data["watches"])
        self.touched.append(entry.key)
        self.changed[-1] = ([old], entry)
        return {"touches": [entry.key], "before": {entry.key: before}}

    def _supersede(self, data):
        keys = data["keys"]
        if not keys or not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
            raise RevisionError("supersede: keys names each entry once")
        old = [self._active(key) for key in keys]
        before = {entry.key: entry_state(entry) for entry in old}
        first = old[0]
        entry = Entry(doc=self.doc, kind=data.get("kind", first.kind), sort_order=first.sort_order)
        # what isn't said stays as it was on the first one, so leaving out a floor or a watch doesn't drop it
        kept = ["section", "reason"]
        if entry.kind == first.kind:
            kept += ["floor", "target", "readable", "required", "public_docs"]
        for field in kept:
            setattr(entry, field, getattr(first, field))
        entry.overrides = first.overrides
        self._create(entry, data, first.watches.select_related("repo"))
        self.changed[-1] = (old, entry)
        for one in old:
            one.status, one.superseded_by = Entry.Status.SUPERSEDED, entry
            self._save(one)
            self.touched.append(one.key)
        return {"touches": [*keys, entry.key], "before": before}

    def _retire(self, data):
        entry = self._active(data["key"])
        before = entry_state(entry)
        entry.status = Entry.Status.RETIRED
        self._save(entry)
        self.touched.append(entry.key)
        self.changed[-1] = ([entry], entry)
        return {"touches": [entry.key], "before": {entry.key: before}}


def _short(value, model, field):
    limit = model._meta.get_field(field).max_length
    if len(value) > limit:
        raise RevisionError(f"{field} takes at most {limit} characters")
    return value
