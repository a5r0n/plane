# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Propose, accept and reject revisions: the only way knowledge changes. See FORK.md, Knowledge."""

import json
import logging
import re
import uuid

from django.db import transaction
from django.utils import timezone

from plane.db.models import Issue, IssueActivity, Project
from plane.ext.knowledge import approvals, causes, confirming, identities, levels, notify, operations, standing
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError, parse
from plane.ext.knowledge.models import Entry, Revision
from plane.ext.knowledge.operations import RevisionError
from plane.ext.models import ActivityProvenance, WorkItemStep
from plane.ext.provenance import from_request, record_provenance
from plane.ext.waits.foldback import recheck
from plane.utils.exception_logger import log_exception

log = logging.getLogger("plane.ext.knowledge")

FIELDS = ("address", "reason", "operations", "cause", "challenge", "item", "plan", "replaces")
CHALLENGE = ("rule", "why", "alternative", "improves")
JUDGED = {"planned", "challenge"}  # level 1 only if the proposer's claim is true, so somebody judges it
REVIEWED = JUDGED | {"feature_forward"}  # never applied by a merge alone: a reviewer or an owner decides these


class Conflict(Exception):
    """What the revision changes is no longer as it was."""


class Denied(Exception):
    """This account may not decide this revision."""


def doc_address(text):
    address = parse(text)
    if address.form == "file":
        raise RevisionError(f"{str(address)!r} is a file: change it in its repo")
    if address.key:
        raise RevisionError(f"{str(address)!r} is an entry: name its doc, {address.doc}, and the key in an operation")
    return address


def read_challenge(reader, data):
    """(the rule challenged, {"why", "alternative", "improves"})."""
    if data is None:
        return None, None
    if not isinstance(data, dict) or set(data) - set(CHALLENGE):
        raise RevisionError(f"a challenge takes {', '.join(CHALLENGE)}")
    missing = [name for name in CHALLENGE if not isinstance(data.get(name), str) or not data[name].strip()]
    if missing:
        raise RevisionError(f"a challenge must say its {', '.join(missing)}")
    address = parse(data["rule"])
    rule = reader.entry_at(address) if address.key else None
    if rule is None or rule.kind != Entry.Kind.RULE or rule.status != Entry.Status.ACTIVE:
        raise RevisionError(f"{data['rule']!r} is not an active rule you can read")
    return rule, {name: data[name].strip() for name in CHALLENGE[1:]}


def find_item(reader, text):
    found = re.fullmatch(r"(.+)-([1-9][0-9]{0,8})", text) if isinstance(text, str) else None
    where = {"project__identifier": found[1], "sequence_id": int(found[2])} if found else None
    item = where and reader.issues().filter(**where).select_related("state", "project").first()
    if not item:
        raise RevisionError(f"no item {text!r} that you can read")
    return item


def read_item(reader, text):
    """The work item whose review decides the revision, or None when none is named."""
    if text is None:
        return None
    item = find_item(reader, text)
    if item.state and item.state.group in ("completed", "cancelled"):
        raise RevisionError(f"{text} is closed, so no review is left to decide this")
    return item


def find_replaced(reader, pk):
    """The waiting proposal a new one names as its earlier version, locked, or None when it names none."""
    if pk is None:
        return None
    try:
        found = reader.revisions().filter(pk=uuid.UUID(pk)).values_list("pk", flat=True).first()
    except (TypeError, ValueError, AttributeError):
        found = None
    if found is None:
        raise RevisionError(f"replaces: no revision {pk!r} that you can read")
    old = Revision.objects.select_for_update(of=("self",)).get(pk=found)
    if old.status == Revision.Status.REPLACED:
        latest = old
        while latest.status == Revision.Status.REPLACED:
            latest = _successor(latest)
        raise Conflict(f"that revision was already replaced: the latest one is {latest.pk}, which is {latest.status}")
    if old.status != Revision.Status.PROPOSED:
        raise Conflict(f"only a waiting revision can be replaced: that one is {old.status}")
    return old


def _successor(revision):
    gone = (Revision.Status.REJECTED, Revision.Status.WITHDRAWN)
    return revision.successors.exclude(status__in=gone).get()


def _replace(old, revision, proposer_id):
    """Take `old` out of what waits, as `revision` is its later version."""
    if old.address != revision.address and (old.doc_id is None or old.doc_id != revision.doc_id):
        raise RevisionError(f"replaces: that revision changes {old.address}, not {revision.address}")
    # an agent can't settle another's proposal, or one that waits behind its own, past who decides it
    behind = old if revision.decided_by_id is None else None
    while behind:
        if behind.created_by_id != proposer_id and _rank(revision) < _rank(behind):
            decider = "review" if behind.level == 1 else "owner"
            raise RevisionError(
                f"replaces: {behind.pk} waits on the {decider}, and this one wouldn't: propose it without replaces"
            )
        behind = behind.replaces
    Revision.objects.filter(pk=old.pk).update(
        status=Revision.Status.REPLACED, decided_by=proposer_id, decided_at=timezone.now()
    )


def _rank(revision):
    return 2 if revision.level is None else revision.level


def _wait_again(revision):
    """What this proposal replaced waits again, now that this one never applies."""
    Revision.objects.filter(pk=revision.replaces_id, status=Revision.Status.REPLACED).update(
        status=Revision.Status.PROPOSED, decided_by=None, decided_at=None
    )


def propose(request, reader, writer, workspace, body):
    """Store a revision, applied when it is the owner's word or at L0. `reader` is what the caller reads,
    `writer` what they may change."""
    if not isinstance(body, dict):
        raise RevisionError("send an object")
    unknown = sorted(set(body) - set(FIELDS))
    if unknown:
        raise RevisionError(f"a revision takes no {', '.join(unknown)}; it takes {', '.join(FIELDS)}")
    if not isinstance(body.get("reason"), str) or not body["reason"].strip():
        raise RevisionError("a revision needs a reason")
    if not writer.projects:
        raise RevisionError("only a member of a project may propose")
    address = doc_address(body.get("address"))
    rule, challenge = read_challenge(reader, body.get("challenge"))
    cause = causes.find(reader, body["cause"]) if body.get("cause") is not None else None
    named, plan = read_item(reader, body.get("item")), body.get("plan")
    decider = request.user.id if identities.is_owner(request.user.id) else None

    with transaction.atomic():
        old = find_replaced(reader, body.get("replaces"))  # locked before the doc, in the order an accept takes them
        operations.lock(workspace.pk, address)
        edit = operations.Edit(workspace.pk, address, writer, request.user.id, cause)
        item = named or edit.issue
        if plan is not None:
            if item is None:
                raise RevisionError("a plan goes with the item it plans: name the item")
            approvals.check(reader, item, plan)
        # both as they were before the edit, which may change them
        doc, free, policy = edit.doc, levels.is_free(edit), levels.load(workspace.pk)
        trial = transaction.savepoint()
        done = edit.run(body.get("operations"))
        if named:
            _is_about(named, edit)
        judge = levels.Judge(edit, free, item, plan is not None, rule, policy)
        rules = judge.rules(done)
        level = levels.level(rules, policy, judge.reworded)
        if decider is None:
            if cause:
                _came_from(cause, edit)
            elif judge.unproven:
                raise RevisionError("a new fact needs its evidence: say where it's from, in from_source or a cause")
            # quoting the owner isn't enough to change what agents are held to, or what the owner confirmed
            if cause and address.form != "levels" and not judge.reworded and causes.is_owners_word(cause):
                decider = cause.writer()
        reached = edit.reached_before | edit.reach()
        revision = Revision(
            workspace=workspace,
            reason=body["reason"].strip(),
            address=address.doc,
            issue=edit.issue,
            workspace_wide=edit.workspace_wide,
            challenge=challenge,
            challenged=rule,
            cause_comment=cause.comment if cause else None,
            cause_step=cause.step if cause else None,
            quote=cause.quote if cause else "",
            level=level,
            rules=rules,
            item=item,
            plan=plan,
            replaces=old,
            **_proposer(request),
        )
        applies = decider is not None or (level == 0 and identities.readable())
        if applies:
            transaction.savepoint_commit(trial)
            _applied(revision, edit, done, decider)
            if identities.is_owner(request.user.id):
                confirming.touched(edit)
            elif decider is not None:
                confirming.written(edit, done)
        else:
            transaction.savepoint_rollback(trial)
            for op in done:
                op["result"].pop("touches", None)
                if op["op"] in ("edit", "supersede", "retire"):
                    op["result"]["touches"] = list(op["result"]["before"])
            revision.doc, revision.operations = doc, done
        if old:
            _replace(old, revision, request.user.id)
        revision.save(created_by_id=request.user.id)
        revision.projects.set(reached)
        if applies:
            write_rows(revision, edit, reached, request.user.id, request)
        elif revision.waits_on == "owner":
            notify.waits(revision)
        recheck(workspace.pk, request.user.id)
    return revision


def _is_about(item, edit):
    """Refuse an item the doc says nothing about: its review would judge what it never touched."""
    # a spec or design is its own item's, or that of an item below it or building it
    about = edit.governs(item) if edit.issue is None else edit.issue.pk in approvals.lineage(item)
    if not about:
        name = f"{item.project.identifier}-{item.sequence_id}"
        raise RevisionError(f"{edit.address.doc} doesn't govern {name}, so its review can't decide this")


def _came_from(cause, edit):
    """Refuse a cause this change can't have come from. An agent's word for it isn't enough."""
    if not edit.governs(cause.issue):
        name = f"{cause.issue.project.identifier}-{cause.issue.sequence_id}"
        raise RevisionError(f"{edit.address.doc} doesn't govern {name}, so nothing said there can be its cause")
    if not cause.quote:
        raise RevisionError("a cause needs a quote: the words this change comes from")
    if cause.short_quote():
        raise RevisionError(f"quote at least {causes.MIN_WORDS} words of the cause, or all of it")
    if not cause.holds_quote():
        raise RevisionError("the cause doesn't hold those words: quote it exactly")


def _proposer(request):
    provenance = from_request(request) or {}
    return {
        "channel": provenance.get("channel") or "",
        "api_token_id": provenance.get("token"),
        "client_session": provenance.get("session") or "",
        "client_agent": provenance.get("agent") or "",
    }


def _applied(revision, edit, done, decider):
    revision.status = Revision.Status.APPLIED
    revision.doc, revision.operations = edit.doc, done
    revision.decided_by_id, revision.decided_at = decider, timezone.now()


def _pending(pk):
    """The revision, locked, so two decisions can't both land."""
    revision = Revision.objects.select_for_update(of=("self",)).get(pk=pk)
    if revision.status != Revision.Status.PROPOSED:
        raise Conflict(f"this revision is already {revision.status}")
    return revision


def accept(request, writer, pk, as_owner, leave_out=None, note=None):
    """Apply a proposed revision as it was proposed, or raise and leave it proposed. `leave_out` names operations,
    by index, that go back to the proposer as a rejected revision with `note`; the rest apply."""
    left = _left_out(leave_out, note)
    with transaction.atomic():
        revision = _pending(pk)
        if not as_owner:
            _reviewable(revision, request.user.id)
        if left:
            _split(revision, left, note.strip(), request.user.id)
        applied = _apply(revision, writer, request.user.id, as_owner, request.user.id, request)
        if left and not applied:
            transaction.set_rollback(True)  # leave it whole, as it was proposed
    if not applied:
        raise Denied("this now needs the owner: what it changes has changed level since it was proposed")
    return revision


def _left_out(leave_out, note):
    """The operation indexes to leave out, checked against nothing but their shape."""
    if leave_out is None or leave_out == []:
        return set()
    if not isinstance(leave_out, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in leave_out):
        raise RevisionError("leave_out is a list of operation indexes")
    if len(set(leave_out)) != len(leave_out):
        raise RevisionError("leave_out names an operation twice")
    if not isinstance(note, str) or not note.strip():
        raise RevisionError("leaving lines out needs a note, which goes back with them")
    return set(leave_out)


def _split(revision, left, note, decider):
    """Keep the operations not left out on `revision`; save the rest as a rejected revision of the same proposal."""
    count = len(revision.operations)
    if any(i < 0 or i >= count for i in left):
        raise RevisionError(f"leave_out names an operation it doesn't have: it has {count}")
    if len(left) == count:
        raise RevisionError("that leaves out every operation: reject it instead")
    kept = [op for i, op in enumerate(revision.operations) if i not in left]
    rest = Revision.objects.get(pk=revision.pk)
    projects = list(revision.projects.all())
    rest.pk, rest.id = None, None
    rest.operations = [op for i, op in enumerate(revision.operations) if i in left]
    rest.status, rest.note = Revision.Status.REJECTED, note
    rest.decided_by_id, rest.decided_at = decider, timezone.now()
    rest.save(disable_auto_set_user=True)  # still the proposer's
    rest.projects.set(projects)
    revision.operations = kept


def _apply(revision, writer, decider, as_owner, actor_id, request=None):
    """Apply a locked revision. False, with its new level kept, when only the owner may now."""
    address = parse(revision.address)
    operations.lock(revision.workspace_id, address)
    if held := standing.held_by(revision):
        raise Conflict(f"a newer proposal, {held.pk}, changes the same thing: decide that one first")
    asked = [{key: value for key, value in op.items() if key != "result"} for op in revision.operations]
    trial = transaction.savepoint()
    try:
        edit = operations.Edit(revision.workspace_id, address, writer, revision.created_by_id, _cause_of(revision))
        free, policy = levels.is_free(edit), levels.load(revision.workspace_id)
        done = edit.run(asked)
    except RevisionError as exc:
        raise Conflict(f"this can't be applied as it was proposed: {exc}") from None
    shown = [op["result"]["before"] for op in revision.operations]
    if [op["result"]["before"] for op in done] != shown:
        raise Conflict("what this revision changes has changed since it was proposed: propose it again")
    if not as_owner:
        judge = levels.Judge(edit, free, revision.item, _still_planned(revision), revision.challenged, policy)
        rules = judge.rules(done)
        level = levels.level(rules, policy, judge.reworded)
        if level not in (0, 1):
            transaction.savepoint_rollback(trial)
            revision.rules, revision.level = rules, level
            revision.save(disable_auto_set_user=request is None)  # a merge has no user: keep the proposer
            notify.waits(revision)
            return False
    transaction.savepoint_commit(trial)
    _applied(revision, edit, done, decider)
    if as_owner:
        confirming.touched(edit)
    reached = edit.reached_before | edit.reach()
    revision.save(disable_auto_set_user=request is None)
    revision.projects.set(reached)
    write_rows(revision, edit, reached, actor_id, request)
    recheck(revision.workspace_id, actor_id)
    return True


def _reviewable(revision, user_id):
    if revision.level != 1:
        raise Denied("only an owner account decides this revision: a reviewer decides level 1")
    if revision.created_by_id == user_id:
        raise Denied("a reviewer can't decide a revision it proposed")


def _still_planned(revision):
    if revision.plan is None or revision.item is None:
        return False
    try:
        approvals.check(Reader(revision.created_by, revision.workspace.slug), revision.item, revision.plan)
    except (RevisionError, AddressError):
        return False
    return True


def apply_with_merge(issue_id, actor_id):
    """Apply the L1 revisions of an item whose PR merged with no review: its path names no reviewer.
    Those that rest on the proposer's claim stay for a reviewer or an owner."""
    if not identities.readable():
        return
    item = Issue.all_objects.filter(pk=issue_id).first()
    reviewers = levels.reviewers(levels.load(item.workspace_id)) if item else set()
    steps = list(WorkItemStep.objects.filter(issue_id=issue_id).values_list("actor_id", "status"))
    reviewed = any(str(actor) in reviewers and status != "skipped" for actor, status in steps)
    if not reviewers or not steps or reviewed:  # with no path or no reviewers, nobody can tell
        return
    waiting = Revision.objects.filter(item_id=issue_id, status=Revision.Status.PROPOSED, level=1)
    for pk in list(waiting.values_list("pk", flat=True)):
        try:
            with transaction.atomic():
                revision = _pending(pk)
                if REVIEWED & set(revision.rules):
                    continue
                writer = Reader(revision.created_by, revision.workspace.slug, writing=True)
                _apply(revision, writer, None, False, actor_id)
        except Conflict as exc:
            log.warning("revision %s not applied with the merge: %s", pk, exc)
        except Exception as exc:  # one bad revision must not hold back the others, or the merge's own row
            log_exception(exc)


def _cause_of(revision):
    comment, step = revision.cause_comment, revision.cause_step
    if comment is None and step is None:
        return None
    return causes.Cause((comment or step).issue, comment=comment, step=step, quote=revision.quote)


def withdraw(request, pk, note=None):
    """The proposer takes its own waiting proposal back."""
    if note is not None and not isinstance(note, str):
        raise RevisionError("a note is text")
    if not Revision.objects.filter(pk=pk, created_by=request.user).exists():
        raise Denied("only the account that proposed a revision can withdraw it")
    with transaction.atomic():
        return _close(request, _pending(pk), Revision.Status.WITHDRAWN, note or "")


def _close(request, revision, status, note):
    revision.status, revision.note = status, note.strip()
    revision.decided_by_id, revision.decided_at = request.user.id, timezone.now()
    revision.save()
    _wait_again(revision)
    return revision


def reject(request, pk, note, as_owner):
    if not isinstance(note, str) or not note.strip():
        raise RevisionError("a rejection needs a note")
    with transaction.atomic():
        revision = _pending(pk)
        if not as_owner:
            _reviewable(revision, request.user.id)
        return _close(request, revision, Revision.Status.REJECTED, note)


def write_rows(revision, edit, reached, actor_id, request=None):
    """The feed's `knowledge` rows: on its item for a spec, else one with no item per project reached."""
    doc = revision.address
    keys = dict.fromkeys(key for op in revision.operations for key in op["result"].get("touches", ()))
    value = json.dumps({"revision": str(revision.pk), "address": doc, "entries": [f"{doc}#{key}" for key in keys]})
    now = timezone.now()
    if edit.address.form == "spec":
        places = [(edit.issue.project_id, edit.issue.pk)]
    else:
        alive = Project.objects.filter(pk__in=reached, archived_at__isnull=True)
        places = [(project_id, None) for project_id in alive.order_by("pk").values_list("pk", flat=True)]
    rows = [
        IssueActivity.objects.create(
            workspace_id=revision.workspace_id,
            project_id=project_id,
            issue_id=issue_id,
            actor_id=actor_id,
            verb="updated",
            field="knowledge",
            new_value=value,
            new_identifier=revision.pk,
            comment=f"changed {doc}",
            epoch=int(now.timestamp()),
        )
        for project_id, issue_id in places
    ]
    record_provenance(rows, request)
    if request is None:
        api = ActivityProvenance.Channel.API
        ActivityProvenance.objects.bulk_create(
            ActivityProvenance(activity=row, channel=api, client_agent="knowledge:merge") for row in rows
        )
