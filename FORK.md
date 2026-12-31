# FORK.md

`a5r0n/plane` is a thin-hook fork of `makeplane/plane`. Our base branch is `squadron`: an upstream
release tag (now `v1.4.3`) plus our code. All fork work targets it. `preview` only tracks upstream.

## Rules

- Our code lives in our own dirs: backend `apps/api/plane/ext/` (Django app `plane.ext`, label
  `squadron_ext`), frontend `apps/web/core/components/squadron/` plus route modules under
  `apps/web/app/(all)/...` (registered in `app/routes/extended.ts`), because web code needs the `@/`
  stores, which a separate package can't reach, and live server `apps/live/src/squadron/`. The
  backend dir sits inside `plane/` so the prod image (which copies only `plane/`) needs no
  `Dockerfile.api` hook.
- Upstream files get only minimal hook edits: an import, a registration line, a render site.
  Edit upstream directly where a hook won't do.
- Keep frontend render sites few, each in the least-churned upstream file that works: upstream
  keeps moving and rewriting web components, and render sites are where merges conflict.
- Every hook line carries a `squadron` marker comment where the file format allows one, so
  `git grep -n squadron` lists them. Dockerfiles take only whole-line comments: put `# squadron`
  on the line above. JSON (`package.json`, the lockfile) takes none: the hook log is the record.
- Every hook edit is logged in `fork/hooks/` (below).

## Hook log

Each hooked upstream file has its own log file at `fork/hooks/<upstream path>.md`, for example
`fork/hooks/apps/api/plane/urls.py.md` for `apps/api/plane/urls.py`. It says what the edit is
(**Edit:**) and why it's there (**Why:**). One file per hook keeps fork PRs from conflicting: two
PRs that hook different files add different log files. A second hook in a file already logged adds
a line to that file's log.

[`fork/hooks/`](fork/hooks/) is the log. `fork/check-hooks.sh` fails if a file outside our own dirs
has a `squadron` marker comment but no log file, or if a log file names a file that no longer
exists. The `Hook log` check (`.github/workflows/squadron-fork.yml`) runs it on every non-draft PR
to `squadron`. Files that take no marker (JSON) are logged by hand; the script can't see them.

## Pages API

`plane.ext` serves project pages on the v1 API (API key) at the paths `plane_sdk` calls:

- `workspaces/<slug>/projects/<id>/pages/`: list (paginated, child and archived pages included)
  and create (`name` and `description_html` required, optional `parent_id`);
- `.../pages/<page_id>/`: retrieve, update (PUT or PATCH) and delete (archived pages only);
- `.../pages/<page_id>/archive/`: POST archives, DELETE restores.

Permissions are the web app's (`ProjectPagePermission`; guests see only their own pages unless the
project lets guests view everything). Archive, restore and delete reuse upstream's `PageViewSet`.

The live server owns a page's document, so an update that changes `description_html` or `name`
goes through it: the API posts the new content and the stored document to
`<LIVE_URL>/squadron/pages/<page_id>/content/` (`apps/live/src/squadron/`). Live edits the
loaded document in place, so open editors see the change, or the stored state if nobody has the
page open, and returns the formats the API stores. If live can't be reached, the update answers
502 and writes nothing. Locked and archived pages refuse updates.

Needs on the API: `LIVE_BASE_URL` (and `LIVE_BASE_PATH` if not `/live/`) pointing at the live
server, and the same `LIVE_SERVER_SECRET_KEY` as live. Known limits: with several live replicas,
a page open only on another replica is written from the stored state, so its editors don't see the
change and their next save overwrites it; and an editor save already in flight when the API writes
can land after it.

## Search API

`plane.ext` shadows the v1 work item search (`workspaces/<slug>/work-items/search/` and the legacy
`.../issues/search/`) with `plane/ext/search.py`. On top of upstream's matches (name, project
identifier, whole-number sequence id) it also matches the description, the active entries of the
item's spec and non-deleted comments, case-insensitively. Results rank title matches first, then
description, then spec, then comment, newest first within each, and each carries `matched`: `title`,
`description`, `spec` or `comment`. Parameters and membership rules are upstream's; a spec matches
only for who may read it. The matching is an unindexed `icontains` scan. Session search
and the web app's search are unchanged.

## Relations API

`plane.ext` adds the route `plane_sdk`'s `work_items.relations.delete` calls, which upstream's v1 API
lacks: `POST workspaces/<slug>/projects/<id>/work-items/<id>/relations/remove/` with
`{"related_issue": "<work item id>"}`. It subclasses upstream's `IssueRelationViewSet`, keeping its
permissions (`ProjectEntityPermission`: project members and admins) with API-key auth. A pair of work
items holds one stored relation, so removing it from either item removes it from both, and the
activity on both items records the removal. The relation type is read from the stored relation, so
callers send only `related_issue`. It answers 204, 400 without a valid `related_issue`, and 404 when
the work item isn't in the project or the pair has no relation. A `blocked_by` / `blocking` can also
name steps, stored apart from the pair's relation (Step blocks, below).

The fork turns on upstream's dormant `implemented_by` / `implements` pair: an idea (or any item) is
`implemented_by` the items that build it, and each of those `implements` it. It's stored as one
`issue_relations` row (`implemented_by`, from the idea to the build item), so it needs no migration.
`POST .../work-items/<id>/relations/` takes either type, `GET .../relations/` returns
`implemented_by` and `implements` keys next to the other eight, the remove route above clears it from
either side, and the activity on both items names it from that item's side. The item page's
Relations widget shows "Implemented by" and "Implements", and you can add either from it.

## Step blocks

A `blocked_by` (or `blocking`) relation can name steps (`plane/ext/blocks.py`, table
`squadron_ext_step_blocks`): `step` is always the waiter's step and `related_step` the target's, and
either may be left out to mean the whole item. A block with no ends stays upstream's whole-item
relation in `issue_relations`, one per pair; several step blocks may join one pair.

- `POST .../work-items/<id>/relations/` with `step` and/or `related_step` (and the web app's
  `issue-relation/`) needs `relation_type` `blocked_by` or `blocking` and exactly one item in
  `issues`, else 400. Both items must be in the same project, each step must be a step of its own
  item, and the waiting step must not be `done` or `skipped` already. Whole-item relations may still
  cross projects. It answers 201 with the block, its ends (`{id, title}` or `null`)
  and `open`; sending an existing block again answers it unchanged.
- `GET .../relations/` adds `step`, `related_step` and `open` to every `blocked_by` and `blocking`
  entry, and lists step blocks after the whole-item ones. The web app's list adds the same keys.
- `POST .../relations/remove/` (and `remove-relation/`) with `step` and/or `related_step` removes
  the one block with exactly those ends, from either item; 404 when there's none. Without ends it
  removes the whole-item relation as before.
- Step reads (`steps/`, a step, the item read's `steps`) carry `blocked_by` (what the step waits
  on) and `blocks` (what waits on it): `[{item: {id, identifier, name}, step, open}]`.

**Open and closed.** A step block closes once its target step is `done` or `skipped`, or its target
item is in a `completed` or `cancelled` state or deleted; `failed` doesn't close it. It stays closed
(`closed_at`) when the step is reopened. A whole-item block is open while its target is.

**Loops** are refused with 400 naming the loop, on every block create (whole-item ones too, on v1
and in the web app) and on every path write that could close one (add, reorder, set-path,
apply-template). A step waits on the step before it and on its blocks' targets; a whole-item waiter
end counts as its first step, a whole-item target end as its last, and an item with no path is one
node. Only open blocks count. Loop checks in a workspace run one at a time, so two concurrent creates
can't both close a loop.

**Deleting steps.** A step that ends an open block can't be deleted (DELETE or set-path leaving it
out): 409 naming the blocks. A step that ends only closed blocks is deleted with them, and the
activity on both items records it.

**Blocked.** When an open step block holds an `In Progress` item's current step (or holds the
whole item), Plane sets the item `Blocked` and records that it did (`squadron_ext_block_holds`).
When nothing open holds it any more, and it's still the `Blocked` Plane set, Plane sets it back to
`In Progress` and assigns the current step's actor. Any other state change ends Plane's claim, so a
`Blocked` set by a person is never touched. A whole-item `blocked_by` changes no state. The state
names are `blocks` in `effects/defaults.json` (`{"blocked": "Blocked", "unblocked": "In
Progress"}`), overridable through `SQUADRON_STEP_EFFECTS`; a project without those states gets no
state change. Plane's own rows (block closed, set Blocked, unblocked) carry provenance agent
`effect:blocks`; adding and removing a block are rows of the caller's.

**Web.** A step's menu has "Waits on…": pick a work item of the same project (one row each: ID,
state icon, title; arrow keys and Enter pick; a full-screen sheet on a narrow screen), then one of
its steps or the whole item.
Each step shows its blocks as chips ("waiting on KEY-2 › Release", "KEY-3 › Build waits on this"),
struck through once closed. The item's Relations panel lists step blocks under Blocked by and
Blocking as "waiter ← target" rows, each with its own remove, and shows for an item with only step
blocks (`squadron/blocks/`, hooked into `relation.store.ts` and the panel's `content.tsx`). The
activity feed shows a block's rows by their text and keeps Plane's `effect:blocks` rows top-level. A
refused block or relation (a loop, a done step) toasts the API's message.

## PQL filtering

`plane.ext` shadows the v1 project work item list (`workspaces/<slug>/projects/<id>/work-items/` and
the legacy `.../issues/`) with `plane/ext/work_items.py`, so `?pql=` filters on the server. Upstream
CE refuses any `pql`. The query is compiled by `plane/ext/pql.py`, a subset of Plane's PQL:

- fields: `priority`, `stateGroup`, `state`, `assignee`, `label`, `createdBy`, `project`, `parent`,
  `stepActor` (the current step's actor; see Steps) (UUIDs where Plane takes ids), `title` (`~`
  only), the dates `dueDate`, `startDate`, `createdAt`, `updatedAt`, and `prop.<key>` (a custom
  property of the listed project; see Custom properties);
- operators: `=`, `!=`, `IN (...)`, `NOT IN (...)`, `~` (contains, case-insensitive),
  `<`, `<=`, `>`, `>=` (dates only), `IS NULL`, `IS NOT NULL`, with `AND`, `OR`, `NOT` and
  parentheses. Keywords are case-insensitive; strings take either quote;
- functions: `currentUser()` (assignee, createdBy, stepActor), `openStates()`, `closedStates()`, `activeStates()`, `today()`,
  `daysAgo(n)`, `daysFromNow(n)`, and the predicates `hasNoAssignee()`, `hasNoLabel()`,
  `isTopLevel()` and `childOf("KEY-N")` (or a UUID).

Anything else (other fields, `BETWEEN`, cycles, relation and other functions) answers 400 with
`{"pql": "Invalid PQL: <what>"}`; nothing is silently ignored. Paging, ordering, `fields`,
permissions and epic hiding are upstream's, and `total_count` counts the filtered set. Assignee and
label match current links only (soft-deleted ones don't count). Structured `filters=` is still
refused. There is no workspace-wide list or count on CE, so those still fail.

## Steps

A work item can carry an ordered path of steps (`plane/ext/steps.py`, table
`squadron_ext_work_item_steps`). A step has `title`, `detail`, `actor` (optional; an active workspace
member), `status` (`pending`, `done`, `failed`, `skipped`), `note` and `not_before`. The current step
is the first `pending` or `failed` one in path order: a failed step stays current until it's set back
to `pending` or `skipped`. No permission rules beyond the project's: members and admins can change any
step.

v1 routes, API key, under `workspaces/<slug>/projects/<id>/work-items/<item id>/` (and `issues/`):

- `steps/`: GET the path; POST adds a step, at `position` (0-based) or at the end;
- `steps/<step id>/`: GET, PATCH (finishing is `{"status": "done", "note": ...}`), DELETE;
- `steps/set-path/`: POST `{"steps": [...]}` replaces the path: an entry with `id` updates that step,
  one without creates a step, steps left out are deleted; all entries validate before any write;
- `steps/reorder/`: POST `{"step_ids": [...]}`, naming every step of the item once.

DELETE and set-path remove steps for good (a hard delete, not upstream's soft delete); the
removed step survives only in the activity row. A step that ends an open step block can't be
removed (409, Step blocks below).

Every write that changes something adds one `IssueActivity` row (`field` `step`; old and new values
are the step, or the whole path for set-path and reorder, as JSON), bumps the item's `updated_at`,
and after commit sends the issue webhook as an `updated` with `field` `step`. A step write changes
state, assignees or comments only through its outcome effects (below). The item read (`work-items/<id>/` and `work-items/<KEY-N>/`) returns `steps` and
`current_step` when `fields` asks for them. PQL `stepActor` matches the current step's actor:
`!=` and `NOT IN` include items with no current step, `IS NULL` is a current step without an actor.

**Wait steps** (`plane/ext/waits/`): a line `wait: <type> k=v ...` (on one line; `Wait:` or `WAIT:`
count only before a known type, so other capitalised lines stay prose) in a step's detail makes Plane finish the step when its event lands in the activity log. A write that
changes the detail to name an unknown type, a missing or unknown parameter, or a value its `match`
refuses gets 400; a detail resent unchanged is never refused. Only the current step is ever finished (a done
wait may reopen, below), through the same
update as a PATCH (one `step` row with provenance `api` / `wait:<type>`, the `updated_at` bump and
the webhook, sent as the step's last writer when the row has no actor; then the step's outcome
effects). Step writes answer with the step as it stands after any wait they finished. Two triggers: an activity row is written (the hook runs
in `record_provenance` and the GitHub webhook's row writer, and a failure there is logged, never
breaking the write), or a wait step becomes current, when the newest matching row decides at once.
`wait: foldback` is done once the item's foldback list is empty. Most writes that empty it leave no row on the item, so
`waits/foldback.py` also looks again, once the write is committed, at every item in the workspace whose current step is one.
A failed wait moves only on a push (back to pending) or on a verdict that decides it, so a manual
failure stays.

A step's read-only `result` holds what Plane found when it finished a wait: `{"head": <full sha>}` for `ci`.
It's null on every other step, and cleared when the step's status changes. For a type with `same`:

- **Reopen:** a done wait goes back to pending when the newest head isn't its `result.head` and the next
  step that isn't skipped is still open. It's checked on a push and on every step write, so a push after
  delivery leaves it alone and setting the delivery back to pending checks it again. A skipped wait, or one
  finished by hand (no `result`), never reopens.
- **The step after it** can't be finished as done with a `head: <sha>` line in its note (7 to 40 digits) when
  the wait passed on another commit, or is still open: 409, naming both commits. A note with no such line, a
  skipped wait and one finished by hand are never refused.

- Configured types: `waits/types.json`, extended or overridden by the JSON file at
  `SQUADRON_WAIT_TYPES` (names lowercased; note templates tried at load; a plug-in's name is never a configured type). A type names `params`,
  an optional `match` (param → regex the value must fully match), a `field`, and `done`, `failed` and `reset`
  matchers: a `verb` plus `fnmatch` patterns on `new_value` or its JSON keys, with `{param}` filled
  in (glob characters escaped); `note` is a template over the row's JSON keys (lists joined with
  `, `). With `same: <key>`, a verdict counts only when its key equals the newest reset row's. A repeated
  reset is ignored, and so is a late one: with `prior: <key>` one for the head the newest replaced, and with
  `order: <key>` (when the event came) any that came before the newest, such as pushes parked until the PR
  was linked; one starting from the newest head at most 10 s "before" it counts as the next. With `order`,
  a verdict counts by whether its row is later than the previous reset came, and a reset that came before a
  head's verdict leaves that verdict standing unless a reset has started from that head. `optional` lists
  params a step may leave out, and `since: <param>` names the one whose head must be seen before any verdict counts.
- `ci pr=<n> [head=<sha>]` (digits; 7 to 40 hex digits): the `github` `ci` row of PR number `<n>` in any repo linked to the
  workspace, so two linked repos with the same PR number share it; `passed` → done, `failed` → failed with the failing
  checks in the note, `didn't run` → no change; a `pushed` row sets a failed wait back to pending,
  and a verdict for a head pushed over is ignored. Name the commit just pushed as `head` when setting the wait:
  its events may not be in yet, and without it the wait can pass on the commit before until the push lands.
- `children` (plug-in): done once the item has at least one block and every one is closed: a
  whole-item `blocked_by` once its blocker is in a `completed` or `cancelled` state, a step block once
  it closed (Step blocks, below); judged on blocker state changes, relation changes and a blocker's
  deletion.

**Ends lines:** `ends: <type> k=v ...` uses the same engine for a step that stays its actor's: the buttons stay, and
finishing it by hand works. It's parsed and refused like `wait:`, with its own types (`wait: merged` and `ends: ci`
get 400); two `ends:` lines, or one beside a `wait:` line, get 400. Only a pending current step is finished, so one
marked failed stays so until it's set back to pending, and an earlier event then finishes it. The finish's provenance
is `wait:<type>` too, so it never counts as its actor's act or words.

- `merged pr=<n>`: done when PR number `<n>` lands on its repo's default branch, whoever merged it, with the PR and
  merge commit in the note. An approval, a close without merging and a merge into another branch do nothing. As with
  `ci`, two linked repos with the same PR number share it.
- In the types file, `"line": "ends"` puts a type on this line; it takes only a `done` matcher. In any type's pattern,
  `{row[key]}` is another value of the same row, and a blank or missing one matches nothing.

**Buttons and outcome effects** (`plane/ext/effects/`): in a step's detail, `actions: Label=outcome[+note], ...`
names buttons (`done` or `failed`; `failed` always needs a note), and `on done: ...` / `on failed: ...`
name effects: `state=<state name>`, `assign=next|previous|<member>` (the actor of the next or previous
step, passing over skipped steps, or a project member or admin by id or display name, never a guest;
it replaces the assignees), `baseline` or `baseline=design` (what was agreed, under Knowledge) and
`comment` (the note the finishing write set, as a comment: the note a
PATCH or press sends, or for set-path and waits a note the write changed; a note kept from before is
never posted). Only lowercase `on done`/`on failed` count; another `on <word>:`
line is prose unless it reads like effects, then 400. A write with a malformed line, an unknown state or a
non-member gets 400; a detail resent unchanged is never refused. On read, a bad line kept from
before is ignored on its own; the step's other lines still count.

- Every step read has `actions` (`[{label, outcome, note}]`, `[]` when none) and `effects`
  (`{done: [{effect, value}], failed: [...]}`), defaults applied.
  `PATCH steps/<id>/ {"action": <label>, "note": ...}` presses one: it finishes the step as that
  outcome; an unknown label, a step that isn't `pending`, or a missing note gets 400
  (`{"action": [...]}` / `{"note": [...]}`).
- Effects run on every finish from `pending` or `failed` to `done` or `failed` (a button, a PATCH, a
  set-path, a wait), as the finishing user (a wait: the step's last writer), after the step's row.
  Each change is a normal activity row and webhook, with provenance agent `effect:<cause>`
  (`button:<label>`, the request's agent, the channel, or `wait:<type>`).
- A press stores `button:<label>` as the step row's own provenance agent, in place of the request's.
- An item in a `completed` or `cancelled` state, or a state named in `hold`, is never changed; the
  step still finishes. A failing effect is logged and skipped: the finish and the other effects stay.
  A state or member gone since the write is skipped, and so is `next`/`previous` naming someone
  outside the project or a guest.
- Effects may finish waits whose effects run too, up to `max_hops` (5) deep: the provenance header
  carries `hop`, and a finish at the cap runs no effects.
- Defaults: `effects/defaults.json` (`people`, `roles`, `hold`, `max_hops`, `blocks`, and the `person` lines), its
  top-level keys overridden by the JSON file at `SQUADRON_STEP_EFFECTS`. A step whose actor is in
  `people` gets the `person` lines under its own (a line of its own wins). `people` is empty by
  default, so the defaults do nothing until configured. A bad override file is logged and ignored.
  The same file names the owner and Tower accounts (Knowledge, Identities).
- Web: the card and an opened row leave out the lines that drive Plane or the agents (`on done`/`on failed`,
  `actions`, `wait`, `ends`, `kind`); under the buttons one line says what they do, with names, and what
  finishes the step by itself. The editor and the template preview show the whole detail.
- Web: on the current step, buttons replace Finish / Failed (Skip stays; Retry stays on a failed
  step); a `note` button opens the note form. After a press, an add, a delete, a reorder, or an
  edit that ends the step (a finish, failure or skip, or a detail that makes it a decided wait) the
  item is fetched again, since effects (or a wait they start) may have changed it.

The web app uses the same routes with session auth, under
`/api/workspaces/<slug>/projects/<id>/issues/<item id>/steps/` (`set-path/`, `reorder/`,
`<step id>/`). Its work item list rows carry `step_summary`: `{done, total, current}` (done counts
`done` and `skipped`; `current` has `id`, `title`, `status`, `not_before`, `actor`), or `null` for
an item with no steps, read in one query for the page.

Web (`apps/web/core/components/squadron/steps/`):

- Item page and peek: a steps panel under the description with a progress header
  ("n/m done · next: X"). Done steps fold to one line, the current step opens as a card (Finish,
  Failed, Skip; Retry once failed), later steps one line each, behind a failed step "held". An item
  with no steps shows no panel, only an "Add steps" button. Failed needs a note (the UI enforces it;
  the API doesn't). A current step whose `not_before` is in the future waits ("Start now" clears it).
- Colours: amber when the current step's actor is the viewer, red when it failed (beats amber),
  grey while waiting. Bots get square avatars.
- Phone widths: a bottom "Your turn" bar for the viewer's step, and row menus open a bottom sheet
  with Move up / Move down instead of drag.
- List and board: a `Steps` display property (on by default) shows "n/m · current title" + actor.
- Activity: `field` `step` rows read as "added step X", "marked failed X", "reordered the path",
  "applied template 'X' (n steps)".
- Unit tests: `pnpm --filter=web test` (vitest, `apps/web/vitest.config.ts`); the `Web tests`
  check runs them.

## Step templates

A project keeps named step lists (`plane/ext/templates.py`, table `squadron_ext_step_templates`):
`name` (unique in the project), `description` and `steps`, a non-empty list of
`{title, detail, actor}`. Any project member may write them.

- `actor` is a member id, `null`, or a role: `owner` (the project lead), `pilot` or `wingman` (the
  `roles` key of the `SQUADRON_STEP_EFFECTS` file, `{"pilot": <user id>, "wingman": <user id>}`).
- Each step is checked like a new step on write (member, waits, buttons and effects; a role
  passes as the actor) and again when applied, since a state or member may be gone by then.
- v1 routes, API key, under `workspaces/<slug>/projects/<id>/`: `step-templates/` (GET, POST) and
  `step-templates/<template id>/` (GET, PATCH, DELETE, a hard delete).
- `work-items/<item id>/steps/apply-template/` (and `issues/`): POST `{"template": <id>,
"position"?}` copies the steps into the path as ordinary `pending` steps at `position` (default
  the end) and answers with the path. Roles resolve then; an unset role gets 400 naming it. The
  copies never point back: editing them leaves the template alone. One `step` activity row with
  the whole path and the comment `applied template 'X' (n steps)`; waits and effects then work as
  on any step.
- Session twins under `/api/workspaces/<slug>/projects/<id>/` (`step-templates/`,
  `issues/<item id>/steps/apply-template/`).
- Web: "Apply template" beside "Add steps" on an item without steps and under the path in the
  panel, hidden while the project has none. It opens a picker previewing each step's title, actor
  and the lines that drive it, and applies to the end of the path. No editor: templates are
  written through the API.

## Custom properties

Typed custom fields per project (`plane/ext/properties.py`, tables `squadron_ext_custom_properties`
and `squadron_ext_custom_values`).

Definitions, v1, API key, under `workspaces/<slug>/projects/<id>/`:

- `properties/`: GET lists them (any project member); POST creates one;
- `properties/<property id>/`: GET, PATCH, DELETE (a soft delete; its values stop showing).

A property has `name`, `key` (`^[a-z][a-z0-9_]{0,63}$`, unique in the project for good, even after
a delete), `type` (`text`, `number`, `boolean`, `date`, `datetime`, `choice`, `member`, `url`),
`description`, `options` (choice only: `[{id, label, disabled}]`, `id` derived from `label` when
left out), `multiple` (choice and member only), `visible`, `write_role` (20 admin, 15 member, 5
guest, which acts as member while upstream refuses guest writes; default 15) and `sort_order`. Only
project admins write definitions. `type` and `key` never change; an option some item holds can't be
removed (disable it), and `multiple` can't turn off while an item holds several values.

Values ride on the v1 work item routes (`work-items/` and `issues/`: list, create, detail, PATCH,
and `<KEY-N>`; `epics/`: list, create, detail and children) as `custom_fields`, an object of
`key: value` for every live property (unset is `null`, or `[]` when `multiple`). `fields=custom_fields` selects it like any field. A write sends
only the keys it changes; `null` clears, a list replaces. The whole request is all-or-nothing: an
unknown key, a role below the property's `write_role` (admins always pass), or a bad value answers
400 with `{"custom_fields": {key: reason}}` and changes nothing, upstream fields included. Upstream
saves first; the values follow in their own transaction, re-checked under the item's lock. If a
property or option changed in between, the rest is saved and 409 names the unwritten keys in the
same body. `custom_fields` must be sent as JSON; a form or multipart write with it answers 400.
Choice values are option ids (enabled ones; a held disabled option may be resent), members are
active project members (a held one who left may be resent), numbers are finite, below 1e20 and
rounded to 10 decimal places, datetimes carry a time zone and are stored in UTC, text is one line
up to 255, URLs are http(s).

Each changed property adds one `IssueActivity` row (`field` `custom_fields`, comment `updated
<name>`, old and new values as display text), and the write bumps `updated_at` and sends one issue
webhook after commit (`field` `custom_fields`, old and new objects of the changed keys). Upstream's
own webhook payloads don't carry `custom_fields`. Values belong to the property, so an item moved
to another project shows that project's properties; its old values stay hidden.

PQL `prop.<key>` filters the project list (`=`, `!=`, `IN`, `NOT IN`, `IS [NOT] NULL` on every type;
`~` on text and url; `<`, `<=`, `>`, `>=` on number, date and datetime). Values are quoted except
numbers and `TRUE`/`FALSE`; choice takes option ids (disabled ones too), member takes a user id or
`currentUser()`, date takes `today()` and `daysAgo(n)` too. On a multiple property `=` means
"holds". `!=` and `NOT IN` include items with no value. An unknown or deleted key answers 400.

The web app uses session twins under `/api/workspaces/<slug>/projects/<id>/`: `properties/` and
`properties/<property id>/` (same views and rules), and `issues/<item id>/custom-fields/`: GET
`{values, can_write}` (`can_write` says per key whether the viewer may write it), PATCH
`{key: value}` with the v1 all-or-nothing rules, activity and webhook.

Web (`apps/web/core/components/squadron/properties/`):

- Item page and peek: one row per visible property in the Properties list, after Labels, edited in
  place (text, number and url inline; toggle; date picker; choice and member dropdowns, chips when
  `multiple`). A key the viewer can't write shows read-only with a lock. Saves are optimistic and roll
  back with the server's reason in a toast.
- Project settings → Properties (Work structure, after Labels; admins only): list with drag to
  reorder, create/edit modal (key and type fixed after create; options rename, disable, remove),
  delete confirm.
- Activity: `field` `custom_fields` rows read as "set X to …", "changed X from … to …", "cleared X".
- Hooks: `issue-detail/sidebar.tsx`, `peek-overview/properties.tsx`, `activity-list.tsx`, the
  settings nav (`packages/types` and `packages/constants` settings, `item-icon.tsx`) and
  `routes/extended.ts`.

## Activity API

`plane/ext/activity.py` shadows upstream's v1 `activities/` and `activities/<id>/` under both
`work-items/` and `issues/`. Same rows and filters as upstream, except comment rows are kept (vote,
reaction and draft rows stay hidden). Each row adds `provenance`: `null` when unknown, else
`{channel, token, session, agent}`.

- `channel` is `api` (an `X-Api-Key` request) or `app` (a session).
- `token` is `{id, label}` of the API key, `null` once that key is deleted; the key itself is never shown.
- `session` and `agent` come from the optional `X-Client-Session` and `X-Client-Agent` request
  headers (up to 255 characters each), `null` when absent.

How it's recorded (`plane/ext/provenance.py`): a `before_task_publish` handler stamps the
`squadron_provenance` header on each `issue_activity` message sent during a request (a header already
set, as outcome effects set theirs, wins). The task's
hooks (see Hook log) write one row per activity into `squadron_ext_activity_provenance` (migration
`0003`): for the rows of its bulk insert and for the "created the issue" row. Step and custom
property rows are written inline in the request, so they record the request's provenance directly
(`record_provenance(activities, request)`). A provenance failure is logged and never loses the
activity.

The web app's item history (`plane/ext/history.py`, the session `issues/<id>/history/` and its epic
twin) adds the same `provenance` to each activity row, without `token`: `{channel, session, agent}`
or `null`. Comment rows are unchanged.

## Web Push

A user turns push on per device in Profile > Notifications ("Push on this device"), and picks the
kinds for all their devices. Each kind is on until switched off (`squadron_ext_push_settings`):

- **Needs you** (`needs_you`): someone else assigned you (also when the item is created already
  assigned), mentioned you in the description or a comment, or commented on an item assigned to you.
  For an owner account, also knowledge revisions that wait on it (below).
- **Finished** (`finished`): an item you created or follow (assigned, commented, watching) moved to
  a `completed` or `cancelled` state.
- **Finished in projects I lead** (`lead_finished`): the same move on any other item in a project
  you lead, one you neither created nor follow. Shown only to a project lead. Items you created or
  follow stay under the Finished switch alone.

No one gets a push for their own change, and a receiver gets at most one push per change, under
the first of its kinds they have on, from an active project member's view.

What a push shows, so it reads from a lock screen: the title is the item name; the body starts with
the identifier (Windows shows only one body line) and then one line per event:

| Event              | Body                                                                                            | Icon                             |
| ------------------ | ----------------------------------------------------------------------------------------------- | -------------------------------- |
| Assigned you       | `PU-1 · Needs you: <your current step>`, or `Needs you: Ana assigned you`                       | `push/needs-you.png`, with sound |
| Comment or mention | `PU-1 · Ana: <first sentence of the comment>`, or `Ana commented` / `Ana mentioned you`         | `push/comment.png`, with sound   |
| Finished           | `PU-1 · Done: <first line of the actor's comment from the 10 minutes before>`, or `Done by Ana` | `push/done.png`, silent          |

Title and body are cut at a word at 200 characters, a ` (agent)` suffix is dropped from names, and a
mention in a comment reads `@name`.
A push never carries the description. The badge is `push/badge.png` (the white Plane logo, for
Android's status bar). Its tag is the item, so a new push replaces the item's last one, and tapping
it opens the item.

How it's sent (`plane/ext/push.py`): after `notifications` saves the inbox rows, a hook (see Hook
log) calls `enqueue`, which only queues `send_push` and never raises. `send_push` works out the
receivers from the change's activities and the mention rows, then sends with `pywebpush` to each of
their subscriptions (`squadron_ext_push_subscriptions`, migration `0004`). A `404` or `410` from the
push service deletes that subscription; a redirect is not followed and counts as a failure. Logs
name only the push service host.

The routes (`plane/ext/push_views.py`, session only): `GET /api/users/me/push/config/` (enabled and
the public key), `GET`/`POST`/`DELETE /api/users/me/push/subscriptions/` (a GET lists the caller's
endpoints, so the page shows On only when the server holds this browser's for the signed-in user; a
POST moves an endpoint to the caller, a DELETE removes only the caller's),
`GET`/`PATCH /api/users/me/push/settings/`. Only `https` endpoints on browser push services
(`fcm.googleapis.com`, `jmt17.google.com` for Chrome Beta, Dev, Canary and Linux Chromium,
`*.push.services.mozilla.com`, `*.notify.windows.com`, `*.push.apple.com`)
with no port, userinfo, backslash or whitespace are accepted, since the server POSTs to them; the
sender checks again before each send.

The browser side is `public/push-sw.js`, registered at scope `/`. It handles only `push` and
`notificationclick` and has no `fetch` handler, so it never serves a page: showing a push needs no
login session, and a failed update check (say, redirected to a login proxy) leaves the installed
worker running. It loads `icon` and `badge` only from addresses on its own origin (the icons are
same-origin static files in `public/push/`) and keeps the app icon otherwise. nginx serves it with
`Cache-Control: no-cache`, and the app calls `registration.update()` on every load, so a changed
worker reaches devices without turning push off and on.

**Knowledge revisions** (`plane/ext/knowledge/notify.py`). A revision that starts to wait on the owner,
when it's proposed or when its level rises at an accept or a merge, joins its batch: one workspace,
proposing account and `X-Client-Session` (none counts as one session). The batch's first revision
opens a 10-minute window, held in Redis, and one push goes out when it closes, so the owner hears up
to 10 minutes late. It covers what still waits by then, or isn't sent. It goes to each active owner account
(see Identities) that can read the revisions, has Needs you on and didn't propose them. The title is
`Knowledge inbox` and the body `Needs you: Ana proposes 3 changes: charter, repo:api/profile`, with no
text of theirs. Its tag is the batch, and tapping it opens `/<slug>/knowledge/inbox/`. Redis or the
queue being down never fails a proposal: with the queue down, the revision waits for the session's next
window; with Redis down, its push is lost.

Configuration: `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` (raw P-256 keys, base64url) and
`VAPID_SUBJECT` (`mailto:` or `https:` contact) in the API and worker env. With any of them unset,
the block is hidden and nothing is sent. Make a key pair with:

```bash
python -c "import base64; from cryptography.hazmat.primitives.asymmetric import ec; from cryptography.hazmat.primitives import serialization as s; k = ec.generate_private_key(ec.SECP256R1()); b = lambda x: base64.urlsafe_b64encode(x).rstrip(b'=').decode(); print('VAPID_PRIVATE_KEY=' + b(k.private_numbers().private_value.to_bytes(32, 'big'))); print('VAPID_PUBLIC_KEY=' + b(k.public_key().public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)))"
```

Changing the key pair makes every existing subscription fail; each device re-enables push once.

## GitHub webhook

`POST /api/github/webhook/` (`plane/ext/github/`) takes a GitHub App's webhooks and writes them as
activity rows (field `github`) on the item of the PR they're about. The fork holds no GitHub key and
calls no GitHub API: everything comes from the payloads.

Env (see `apps/api/.env.example`):

- `GITHUB_WEBHOOK_SECRET`: the App's webhook secret. Unset, the endpoint answers 404.
- `GITHUB_WEBHOOK_REPOS`: `owner/repo=<project id>,...`. Events from other repos write nothing.
- `GITHUB_WEBHOOK_ACTOR`: optional user id the rows are written as; null otherwise.
- `GITHUB_WEBHOOK_CLIENT_AGENT`: the rows' provenance agent (default `github`); channel is `api`.

The endpoint checks `X-Hub-Signature-256` (401 when bad or missing), answers a ping with 200 and
queues anything else for celery with 202. Its body cap is 25 MB (GitHub's own limit), not
`FILE_SIZE_LIMIT`; larger bodies get 413. The stock proxy still caps every body at its own
`FILE_SIZE_LIMIT`, so behind it a default-branch push over that size loses `base-moved`.

- **PR → item:** the item in the repo's project whose Links hold the exact PR url (the newest
  link wins); only when no Link holds it, the item whose newest `deliver —` comment names it.
- **Rows:** written directly, so no notifications. `old_value` is the delivery id: a redelivery
  is skipped under an advisory lock. `new_value` is JSON with `pr`, `head_sha`, `login`, `repo`
  and the verb's own keys; `comment` is a short line.
- **Verbs:** pull_request closed → `merged` or `closed`, reopened → `reopened`, synchronize →
  `pushed`, ready_for_review and converted_to_draft → `draft` (`draft` false or true); a
  submitted review → `review`; a new PR comment or review comment → `comment`; a push to the
  default branch → `base-moved`, with no item. Anything else writes nothing.
- **CI:** workflow_run (requested, in_progress, completed), workflow_job (completed) and status write hidden
  `checks` rows; a head sha finds its PR through the run's `pull_requests`, the heads seen in
  pull_request events (kept in Redis for a day) or earlier rows. Once nothing is pending and 30 s
  have passed since the last completion (or since the PR was marked ready), one `ci` row says
  `passed`, `failed` (with the red job and context names, one per red check; the row's text and wait notes show each name once) or `didn't run`, with `passed`: the
  number of green checks, at the same latest attempts. Checks count apart: a job within its run,
  a run with no green job of its own, a status by context, so same-named jobs in two workflows
  are two checks. A new row is written only when the verdict or the failed names change, so
  `passed` is the count as of that verdict. Only the newest run of each workflow and trigger counts, and only its latest
  attempt; a re-run seen through its jobs keeps the verdict pending until the run completes. A
  draft holds every verdict, by the latest draft event received; a PR with no row showing it
  ready holds only `didn't run`. A head the PR moved past whose only reds are cancellations gets
  no verdict. CI on the default branch is ignored.
- **Before the link:** an event whose PR has no item yet waits in Redis, retried every minute.
  It's written once the PR is linked, or dropped an hour after it arrived.

The v1 activity API and the workspace feed hide `checks` rows.

The web item history (`components/squadron/github/`) shows `merged`, `closed`, `reopened`, `review`
and `ci` rows; the other verbs, and any it doesn't know, show nothing. Review rows carry `has_body`;
a `commented` review shows only when it's true.

## Activity feed

`plane/ext/feed.py` serves `GET /api/v1/workspaces/{slug}/activities/`: activity rows across the
workspace, from projects where the caller is an active member and that aren't archived. Rows have
the Activity API's shape and hidden fields, plus `issue_identifier` (`EP-12`, `null` for a row with
no item), oldest first. Epics' rows are included, as the per-item activity routes serve them.
Read-only, no new tables or indexes.

- `reader=new` starts a reader, bound to the API token that asked; another token gets 403
  `READER_FORBIDDEN`. A reader lasts 10 minutes after its last call, then 410 `READER_GONE`.
- A reader gets the rows from the last 10 minutes it hasn't acked: `{reader, batch, more, results}`.
  `ack=<batch>` marks that batch delivered; an unacked batch is sent again, a stale ack is
  ignored. A row is keyed by id and `created_at`, so a re-dated description row comes again.
- A call overtaken by a newer call on the same reader returns empty (`batch` null) and records
  nothing, even with rows waiting and possibly before its wait ends.
- Each call updates its reader under a short per-reader lock (never across the wait). If the lock
  stays busy for 3 seconds the call gets 409 `READER_BUSY`; retry it.
- `since=<ISO datetime>` without a reader returns `{more, results}` from that time on.
- `wait=0..25` holds the request until rows come, checking about once a second. Under the ASGI
  worker a held request takes a thread, not the worker.
- Filters, each a comma list: `project`, `field`, `exclude_field`, `agent` (provenance's agent).
  `per_page` up to 100.

Readers live in Django's cache (Redis), so losing Redis loses readers: clients start a new one and
get the 10-minute window again. Rows committed more than 10 minutes after their `created_at` are
never delivered.

## Epics

An epic is a work item whose type has `is_epic` set. `plane.ext` creates one `Epic` type per
project on first use, and children point at the epic through `parent`, as sub-work-items do. No
migration: the type and parent columns are upstream's.

Session routes, `workspaces/<slug>/projects/<id>/`:

- `epics/` lists and creates epics; `epics/<id>/` and the `epics/<id>/...` sub-routes (`issues/`
  for children, `links/`, `comments/`, `history/`, `archive/` and the rest) reuse upstream's work
  item views (`plane/ext/epics/routes.py` lists them);
- history, comments and activity on an epic come back with `epic` in place of `issue` in the
  activity names.

v1 routes (API key), same prefix:

- `epics/`: GET lists epics in upstream's paginated shape, POST creates one (any parent allowed);
  `external_id` lookups find epics only;
- `epics/<id>/`: GET only, 404 for a work item that isn't an epic. Updates and deletes go through
  `work-items/<id>/`, where `parent` may be an epic;
- `epics/<id>/issues/`: GET lists children (paginated); POST `{"work_item_ids": [...]}` makes
  them children and answers the list of them. It checks every id before writing any: an id that is
  the epic, one of its parents, not a UUID or not a work item in the project answers 400 naming it.

Hiding works only on GET and only on the routes `HIDE` in `routes.py` names; every other route
shows epics as upstream would. The named list routes (work item lists, boards, cycle and module
issues, search) drop epics, and the named count routes (analytics, cycle and module totals and
progress, project and user stats, the v1 project summary) leave them out of every number.
`entity-search/` keeps showing them, for mentions. Session list responses carry `type_id`.

An epic spans cycles, so it can't be put in a cycle or module. The routes `REFUSE` in `routes.py`
names (session and v1 cycle issues, module issues, and an item's module list) answer 400
`{"error": "An epic can't be added to a cycle.", "ids": [...]}` (or `module`) when a POST would add
an epic, before writing anything (`plane/ext/epics/refuse.py`). Taking an epic out still works.

How the hiding works, for anyone merging upstream:

- the `issue_objects` manager filters by a request scope (`exclude`, `only`, `all`); outside a
  scope, which includes background tasks, it shows everything. `objects` is never filtered;
- in `exclude`, joins from cycle and module links and from projects skip epics
  (`plane/ext/epics/joins.py`, installed at app start), since upstream counts over those joins;
- the v1 project summary is replaced by a subclass that subtracts epics from `issues`;
- `plane/ext/tests/test_epic_sweep.py` requests every GET route with and without an epic and fails
  on any route that shows it or whose numbers move, unless the tables in `routes.py` name it. Run it
  after moving to a new base: new upstream routes land there.

Web: an Epics entry in the project sidebar opens `projects/<id>/epics`, which renders upstream's
five layouts against the `projectEpics` store (`apps/web/core/components/squadron/epics/`). "Add
epic" and the empty state open a name-only create form. An epic opens on the normal
`/browse/KEY-N` page, which picks the epic view from `is_epic`. Layout labels on the epics page
read "epic" from the store type (`EPIC`) rather than upstream's `isEpic` prop, which would also move
peek to an epic view CE doesn't have. An epic's detail shows an "Epic" mark, a Project › Epics
breadcrumb, "Work items" for its children, and no Cycle or Module; a child shows `EpicIcon` before
its parent's identifier. On `/browse/KEY-N` the item's project stays open in the sidebar.

Notifications, exports and webhooks treat an epic as a work item: subscribers are notified, exports
include it as a row, and `issue` webhooks fire with `type` set to the epic type's id.

Known limits:

- archived epics have no list of their own;
- session `epics/<id>/` and `epics/list/` accept any work item id, epic or not;
- the project detail routes (`projects/<id>/`, `projects/details/`) count epics in
  `next_work_item_sequence`, since epics take sequence numbers;
- exports have no type column, so an epic can't be told from a work item there.
- the epics page shares its layout and display filters with the work items page, so changing one
  changes the other;
- "Add existing" on an epic offers other epics, so epics can nest.

## Knowledge

Docs of short entries, each doc anchored to the one thing it governs (`plane/ext/knowledge/`). This
part stores them, reads them, and changes them by revision, the only way they change.

**Docs** (`Doc`). The kinds, and what each is anchored to: `charter` (the workspace), `product` (a
project), `project_profile` (a project or a project group), `repo_profile` (a repo or a repo group),
`feature` (a feature), `design` and `spec` (a work item or epic), and `reference` (any of these, or
the workspace). A kind's statuses, sections and soft budget are in code, on `Doc`; `budget` on a doc
replaces its kind's.

**Entries** (`Entry`). A statement is at most 400 characters; only a `text` block may be longer. A
rule, decision or must hold needs a reason. These are database constraints, so no write path skips
them. The rules that need another row (a section fits its doc, an override names a charter rule that
isn't a floor) run in the model's `save()`, so write entries through it, never with `update()`. An
entry's key (`M3`: a prefix per kind and a number) comes from a counter kept per doc, so a key is
never used twice, even after its entry is deleted. A `floor` rule in the charter can't be
overridden; `overrides` names the charter rule an entry overrides.

**What they hang on.** `Repo` (per workspace, serving any number of its projects, and the same thing
as the `repo:<name>` label there), `Group` (repos or projects sharing one profile; a repo or project
is in one at most), `Feature` (a tree per project, with the repos or folders that implement it) and
`FeatureChange` (the features a work item changes). Deleted names stay reserved. Nothing creates a
group over the API yet.

**Addresses** (`addresses.py`, the one parser):

| Address                                                  | Names                                     |
| -------------------------------------------------------- | ----------------------------------------- |
| `charter`                                                | the charter                               |
| `KEY-12/spec`, `KEY-12/design`                           | a work item's spec or design              |
| `feature:<project>/<slug>`                               | a feature doc                             |
| `repo:<name>/profile`, `group:<name>/profile`            | a profile                                 |
| `project:<project>/profile`, `project:<project>/product` | a project's profile or product doc        |
| `ref:<slug>`                                             | a reference                               |
| any of these, then `#<key>`                              | one entry                                 |
| `levels`                                                 | the levels policy, which is not a doc     |
| `repo:<name>:<path>`, then maybe `#<heading>`            | a file in a repo, which isn't stored here |

`<project>` is the project's identifier. Addresses are case-sensitive, and in a URL `#` must be sent
as `%23`.

**Reads**, under `v1/workspaces/<slug>/knowledge/` (API key) and `workspaces/<slug>/knowledge/` (the
web app's session):

- `docs/?address=<doc>`: the doc, its anchor and its active entries.
- `entries/?address=<entry>`: one entry, whatever its status, so an old citation still resolves.
- `entries/?search=<text>`: active entries whose body or reason holds the text, ignoring case.
- `entries/?watches=repo:<name>:<path>`: active entries watching the path or a folder above it.
  Repeat `watches` to ask about several paths. Neither list holds a closed spec's entries.
- `cited-by/?address=<entry or doc>`: the comments and step notes that name it (Citations, below).
- `levels/`: the workspace's levels policy, for any of its members. 404 when there is none, 503 when
  it can't be trusted.
- `context/`: what applies to an item, a feature, a repo or a project (Context, below).

The lists are paginated, 100 at most. A bad address or question answers 400 saying what's wrong.

**Who reads what** (`access.py`). Every caller must be a member of the workspace, and then:

- the charter and references on the workspace go to all of them;
- a doc on a project, feature or work item goes to that project's members;
- a repo's or group's doc goes to the members of any project it reaches, and to nobody when it
  reaches none;
- a guest in a project that doesn't let guests view everything reads only the docs of work items
  they created;
- being a workspace admin adds nothing.

A doc the caller may not read answers the same 404 as one that doesn't exist. Addresses, projects,
repos and work items the caller can't see are left out of what they can. Archiving a work item
or a project keeps its docs readable to the same people, so old citations still resolve.

**Specs** (`specs.py`). Every work item and epic has a spec, `KEY-12/spec`. `record_provenance` hands
over the item's created row, so this needs no upstream edit. A path that writes no such row (the seeds),
an item older than this, and a read that comes before its row are covered by the next read or proposal:
whatever looks the spec up creates it, once the caller is known to read the item.

- The v1 item reads (detail, by identifier, list) take `fields=spec` and give what `docs/` gives, or
  null when the caller may not read it. They then read the primary, as a spec may be created.
- **Baseline.** The item's first move into a state of the group `started` sets `baseline` to the revision
  applied last by then, and `baselined_at` to the time of the move, not the time its row was handled. No
  later move changes either. A spec nobody has written in gets an opening revision with no operations.
  Being created in such a state, or accepted into one from intake, counts as the first move.
- **Approvals.** The `baseline` effect sets both to the current revision and the time of the finish, each time,
  but only for an owner's approval: the step's actor is an owner (also when an agent finishes it to record what the
  owner said), or an owner finishes it. Any other finish, and one set off by a wait or a merge, changes nothing, and
  the item is `not_baselined`. An `on failed:` line can't name it (400). An item's start then leaves them alone. If an approval came first and recorded nothing,
  the start sets `baseline`, which keeps the spec from being free to edit, but leaves `baselined_at` null.
- **What set it.** `baselined_via` says which of these set the baseline: `approval`, `start`, or `import` (the
  spec import of a started item). `baselined_by` is the owner whose approval it was: the step's actor when
  that's an owner, else whoever finished it. It is null for the others. Both are null on a baseline from before they
  existed, and an older approval may name an agent, or nobody.
- **Closing.** A spec is `closed` while its item's state is completed or cancelled. It leaves the lists
  above, but opens by address, with `fields=spec` and in item search. Reopening the item makes it a
  `draft` again with the baseline it had.

A failure here is logged and never breaks the write it follows.

**Context** (`context.py`), at `knowledge/context/`: the server, not the agent, says what applies to a piece
of work. Ask with `?item=KEY-12`, or, for work with no item, `?address=` a feature's, repo's or project's. A
repo that serves several projects takes `&project=KEY` too; without it, no project's docs apply, even if the
caller reads only one of them.

The walk (`scope.py`) collects docs in this order, the most specific first, and says why each applies:

1. the item's spec, and the Goal and Must hold of those above it;
2. designs on the item, on those above it, and on any idea one of them implements, a Done idea's too;
3. the features it changes, then those above them;
4. its repo's profile, then the repo group's. The repo is the item's `repo:` label, when its Repo record serves
   the item's project. A feature asked for by address counts every repo that implements it;
5. the project's profile and product doc, then the project group's profile;
6. the charter;
7. references on anything above.

It starts at the matching step for an address, climbs 10 levels of items and of features, and names in
`stopped` where it was cut. Specs of closed items, settled designs, retired docs and empty specs above the item are out of it.

The answer:

- `start`, `version`, and `binding`: every rule, decision, must hold, out of scope, done and open question, with
  its address and reason, in the order above, so the first of two that disagree wins. An entry binds by its
  kind, or by standing in a section of rules or under Open questions. A charter rule has the active entries in
  scope that override it in `overridden_by` (never a floor rule), and `challenges` holds the pending ones. A row
  leaves out what is empty: `reason`, `overrides`, `overridden_by` or `challenges`.
- `available`: `docs` (summary, status, `why`, and any `goal`), `incidents`, `sources`, `related` (open items
  that block this one or share its parent, by title and Goal, 100 at most) and `pending` (proposals against a
  doc in scope).
- `over_budget`: docs with more statements than their budget.

An agent's client may refuse or set aside a very long answer, so a text longer than a statement may be (400
characters) comes as its first line with `cut: true`, wherever it shows. Reading its address gives all of it. Every
other kind of entry is whole, and so is a text under Must hold, Out of scope, Done or Open questions, where it is
itself the statement.

`sources` are the docs' source entries and the item's own links, each with `readable` and `required`, so an
agent knows what it can't open. GitHub PR links and `https://claude.ai/code/session_...` links are left out. A
link counts as required. It is readable when it points at this workspace, at the GitHub repo of a Repo record,
or at the host of a source the charter marks readable.

`version` is a hash of all the rest, before anything is cut or left out, with no times or citations in it. Of the
order, only the docs' counts, since it says whose rule wins. It also moves when no knowledge changed: a sibling renamed, a link added, a proposal made. Callers who may read
different things get different versions. `&fields=version` answers with it alone.

**Readiness** (`readiness.py`): the v1 item reads take `fields=readiness`, and the web app reads
`issues/<item id>/readiness/`. It is `{"ok", "reasons", "warnings"}`, and each reason or warning is
`{"code", "text", "address"}`. Within an item no two share both code and address.

| Code                  | Address        | Holds the item when                                                       |
| --------------------- | -------------- | ------------------------------------------------------------------------- |
| `no_goal`, `no_done`  | null           | its spec has none, by kind or as prose in that section                    |
| `must_hold_no_reason` | the entry's    | an entry in its spec's Must hold section gives no reason                  |
| `no_repo`             | null           | none of its `repo:` labels has a Repo record that serves its project      |
| `unreadable_source`   | entry's or URL | agents can't open a required source in scope, or a link of its own        |
| `open_question`       | the entry's    | a design in scope has an open question                                    |
| `not_baselined`       | null           | it has started and its spec has no baseline, or an approval recorded none |
| `not_baselined`       | the design's   | an approval of its design recorded none                                   |
| `no_changes`          | null           | never: it only warns that the item names no feature it changes            |

An approval is a done step titled `Approve plan` or `Design session`, with a line `kind: design`, or with `baseline` on
its `on done:` line. It recorded none when it finished after the doc's `baselined_at`: the item was on hold or closed,
the approval wasn't an owner's, the effect failed or hit the hop cap, or the step has no such line (`baselines.py`). However many of these hold, the spec gets
one row. Finishing the step again, with the effect, clears it. A step's finish time is `finished_at`, which no read
shows; a step finished before it was kept has none and doesn't count. Readiness
covers only what the caller may read: a question in a design they can't open doesn't show, so whoever
dispatches on it must be in every project its items build on.

**Foldback** (`foldback.py`): what an item learned that no doc records yet. The v1 item reads take
`fields=foldback`, and the web app reads `issues/<item id>/foldback/`. It is `{"since", "empty", "problem",
"answers", "sources", "docs", "designs"}`. Each row of the first three lists has a `mark`: the route under
`knowledge/` and the body to `POST` there when nothing else takes the row off.

| List      | Holds                                                                                      | A row leaves when                                                                   |
| --------- | ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------- |
| `answers` | every comment and step note an owner account wrote since the item first started            | a proposed or applied revision names it as its `cause`, or it is marked             |
| `sources` | sources of the docs of the features it changes, in a repo that isn't its `repo:` label's   | it is marked: nothing to change, or the URL of what deals with it                   |
| `docs`    | each feature it changes whose doc has a `public_docs` source                               | it is marked: no user-visible change, or the docs PR's URL                          |
| `designs` | the unsettled design of an idea it implements, while it is the last open item that does so | a revision that settles the design is proposed or applied, or it's not the last one |

- **Since.** The item's first move into a `started` state, from its activity rows. A later baseline never moves
  it, and one recorded before it starts nothing. An item closed with no move on record counts as started when its spec
  has a baseline: the row of its move is still on the way. Until that row is written, an item created in a `started` state
  that never moved lists no answers in two cases, so a `wait: foldback` right after the move can finish too early: a
  step moves it to a state that is neither started nor closed, or closes it while its spec has no baseline. An item that had started before its first known move counts from
  its creation. One that never started has
  no `since` and no answers.
- **Nothing else clears the owner's words**, except that their own delete of a comment takes it off, and nothing
  of it is kept. Other words put a row back, and so does rejecting, withdrawing or replacing the revision. A comment
  that someone else edits or deletes stays, as does one deleted with no sign of who did it (`_taken_back`), a replaced note, and a
  note whose step was deleted; `changed` says which (`edited`, `deleted`, `purged`, `replaced`). A note stays when
  its owner deletes only the comment it posted. Deleting a step takes its citations and local mark along, so its
  note comes back.
- **What it shows.** A comment that others edited shows what its owner had written, from the item's history. Until
  the worker has written that history, it shows the text as it stands. A revision's `cause` is still checked
  against the text as it stands, so it can't quote words that an edit replaced: record them in a revision with no
  cause, saying where they're from in `from_source` when a new fact needs that, then mark the comment local.
- **The purge.** When the nightly purge erases an owner's deleted comment that is still listed, `keep` first copies
  it to `KeptComment`. Once it's dealt with, only a hash of its words is left, to know a step note that says the
  same. If the copy fails, that run of the purge stops there. Plane's own activity rows hold a comment's text
  whatever this does.
- An edit can't pass the owner's comment off as anyone else's: its `description` row keeps who sent it, and no
  request can swap that row. A comment marked as a wait's counts as that only when the history holds the wait's
  note.
- A note that its step also posted as a comment is listed once, as the comment; citing or marking either counts.
- While the identity config can't be read, `problem` says so and `empty` is false.
- A reader gets only the rows they may read, but `empty` covers all of them, so it can be false with no row shown.
- A design can appear after the item was folded back: the last open implementer lists it only once the others
  are closed. Read the list again right before closing an item.

`foldback.is_empty(item id)` answers for the server, with no reader. These writes can change its answer, and
`wait: foldback` looks again after each, except those in the last row, which it sees at the next one:

| Write                                                                       | Activity row on the item          |
| --------------------------------------------------------------------------- | --------------------------------- |
| a comment or step note; the item's own state, relation or label             | yes                               |
| an applied revision of the item's own spec, such as its `changes`           | yes                               |
| a foldback mark or a local mark, set or taken back                          | none                              |
| a proposed, rejected, withdrawn or replaced revision, whatever its doc      | none                              |
| an applied revision of any other doc: a feature's sources, a design settled | one with no item, in each project |
| another implementer closed, reopened, deleted, or its relation changed      | on that item, or on the idea      |
| the identity config, a Repo record's `github`                               | none, or one with no item         |

**A design's status** (`baselines.py`). `baseline=design` also baselines the design on the item, and takes it from
`drafting` to `approved`, but only on an owner's own finish: not an agent's, and not a wait's, even one the owner set
off. Otherwise the design stays as it is and the item is `not_baselined`. An approved design is `building` once an item
that implements the idea starts, or at once when one has; a drafting one isn't, as that would skip the approval. The
revision that settles it makes it `settled`, and no later approval changes a settled one.

**Foldback marks** (`FoldbackMark`), at `knowledge/foldback-marks/`. `POST`, from any member who may propose,
takes `item` (`"KEY-12"`), one of those below, and maybe `url`. `"done": false` takes the mark back, except on
`purged`, as its words are dropped with the mark. `GET
?item=KEY-12` lists an item's marks.

| Names the row                              | `url`                          |
| ------------------------------------------ | ------------------------------ |
| `"source": <entry address>`                | any web address, or none       |
| `"feature": <feature address>`             | a GitHub pull request, or none |
| `"note": <activity id>, "step": <step id>` | not taken                      |
| `"purged": <the id the comment had>`       | not taken                      |

An owner's comment is marked through `local-marks/` (Local marks, below), and so can a step's current note be.

**Importing specs** (`importing.py`) from the descriptions of a project's open items, epics included:

```bash
python manage.py import_specs --workspace acme --project KEY --as member@example.com --dry-run
```

Under the headings Goal, Behaviour, Must hold, Out of scope and Done, each paragraph and top bullet
becomes an entry, word for word, unconfirmed, in one applied revision by the `--as` account. A heading is
an `h1` to `h6`, a paragraph that starts with the name in bold and a colon, or one that holds only the
name, bold or not. That account needs to be in the project. The
output lists every open item with what was found, and:

- any other heading, whose text is not copied, up to the next one it knows. So is a paragraph that starts
  bold when it is all bold, when a colon ends the bold or comes right after it or after a bracketed note,
  or when the paragraph ends with a colon, such as "**Done** (after deploy):";
- any other paragraph that ends with a colon or opens with a section's name, such as "Behaviour: it
  opens." It is copied into the section it stands in, but may be a heading;
- a statement stored as `text`: a must hold that gives no reason, or one over 400 characters. The reason
  is the statement's own words from "because" or ", so" on.

The description keeps all its text, under a new first line that points at the spec. An item that has
already started gets the import as its baseline, but one whose approval recorded none stays `not_baselined`. An item whose spec has any entry is skipped, so it can
run again. Each item is imported whole or not at all. A dry run does the same work and undoes it. It
writes no activity rows, so nobody is notified.

**Revisions** (`revisions.py`, `operations.py`), under `knowledge/revisions/` on the same two roots.
`POST` proposes a change to one doc:

```json
{
  "address": "repo:api/profile",
  "reason": "Why it should change",
  "operations": [
    { "op": "repo", "kind": "code", "github": "acme/api", "default_branch": "main", "add_projects": ["KEY"] },
    { "op": "add", "kind": "fact", "section": "Deploy", "body": "Ships by tag." }
  ],
  "cause": { "comment": "<comment id>", "quote": "the words it came from" }
}
```

| Operation   | Takes                                                                                          |
| ----------- | ---------------------------------------------------------------------------------------------- |
| `add`       | `kind`, `section`, `body`, and the entry fields below                                          |
| `edit`      | `key`, and any of the entry fields; only a `text` entry's `body`, and no confirmed one's       |
| `supersede` | `keys` (one or more), `body`; what isn't given is kept from the first one                      |
| `retire`    | `key`                                                                                          |
| `doc`       | `summary`, `status`, `budget`; `anchor` on a new reference, such as `{"project": "KEY"}`       |
| `repo`      | `kind`, `github`, `default_branch`, `owner_merges`, `group`, `add_projects`, `remove_projects` |
| `feature`   | `name`, `status`, `parent` (a slug), `add_repos`, `remove_repos` (`{"repo", "folder"}`)        |
| `changes`   | on a spec's address: `add`, `remove`, the features its item changes                            |
| `levels`    | on the address `levels`: `policy`, the whole of it                                             |

The entry fields are `section`, `reason`, `floor`, `overrides` (an address), `watches` (replaces them),
`from_source`, and a source's `target`, `readable`, `required` and `public_docs`. The doc, Repo record
or feature at the address is created when it isn't there. A `repo` operation leaves the repo with its profile
doc, empty when nothing else fills it. Proposing takes a member or admin of a
project, guests aside, and only what the caller can read can be named.

A proposal is applied and rolled back, so one that can't apply answers 400 with the reason. Each
operation keeps `before`, what it changes as it stood. The answer's `status` is `applied`, or
`proposed` with `waits_on`: `"review"` at level 1, else `"owner"`, who gets a push (see Web Push). `POST <id>/decide/` takes
`{"decision": "accept"}` or `{"decision": "reject", "note": ...}`, from an owner account, or at level 1
a reviewer account (below). When what a revision changes has changed since, accepting answers 409 and
it stays proposed. An accept may add `"leave_out"`, the indexes of operations to leave out, and a
`"note"`, which it then needs. The rest apply as the revision, and those left out are saved as a new rejected
revision with the same proposer, reason, cause and item, and the note. It can't leave out every operation. When
the rest can't apply on their own, it answers 409 and the revision stays proposed, whole.

**Withdrawing.** `{"decision": "withdraw"}`, with or without a `note`, takes a waiting revision back. Only the account
that proposed it may, so not an owner or a reviewer either: they reject. It becomes `withdrawn` and stays in the history.

**Replacing.** A proposal may name the waiting one it is a later version of: `"replaces": <revision id>`. Both change the
same doc, and the caller can read the old one, whoever proposed it. The old one becomes `replaced`, its `replaced_by`
names the new one, and it can't be decided. When the new one is rejected or withdrawn, the old one is `proposed` again.
Naming one that is replaced already answers 409 with the latest one. The new one waits on whoever decides the old one, or
on the owner when its own changes need that: it takes the higher `level`, the old one's `rules` and, naming no item, its
`item`. So a version that would apply at once waits, unless it is an owner's word.

**Two on one thing** (`standing.py`). While a newer waiting revision changes the same entry, or the same doc, record,
`changes` or policy, accepting the older one answers 409, and a merge doesn't apply it. `leave_out` counts: what is left
of the older one may touch nothing the newer does.

Two more fields place a revision, both optional. `item` (`"KEY-12"`) is the open work item whose code
causes the change and whose review decides it. For a spec or design it is the doc's own item (the
default), one below it, or one that implements either; for any other doc, an item the doc governs.
`plan` is where an owner approved it: `{"comment", "quote"}`, or `{"entry": <address>}`.

A `challenge` marks a revision as one to a rule: `{"rule": <address>, "why", "alternative",
"improves"}`, all needed.

`GET` lists the revisions the caller can read, newest first: `address` (a doc's or an entry's
history), `item`, `since` and `until` (proposed or decided in that window), `status`,
`challenge=true|false`.
`GET <id>/` reads one. A revision goes to those who read its doc, or the target it would create one for.

**Levels** (`levels.py`). The server works out each revision's level from what it changes. `rules` on a
revision names the rules it falls under, and the highest level of them holds. Code says which rules
apply; the policy says their levels. Those below are the ones while there is no policy:

| Rule              | Level | What it covers                                                                                                                       |
| ----------------- | ----- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `free`            | 0     | entries and `changes` of a draft spec with no baseline whose item never started, and of a drafting design                            |
| `note`            | 0     | adding an entry that binds nobody, or replacing an unconfirmed one; a doc's summary                                                  |
| `tighten`         | 0     | a new must hold, done or out of scope entry in a spec                                                                                |
| `settle_done`     | 0     | a design's status set to settled and nothing else, while every item that builds it is Done                                           |
| `item_change`     | 1     | with an `item`: a `note` change in a feature, product or profile doc, a feature's name, parent or repos, settling an approved design |
| `planned`         | 1     | a binding change whose `plan` an owner approved                                                                                      |
| `feature_forward` | 1     | with an `item`: a feature's status moving forward, through planned, alpha, beta and live                                             |
| `challenge`       | 1     | with an `item`: replacing the confirmed profile rule the revision challenges                                                         |
| `charter`         | 2     | the charter's rules                                                                                                                  |
| `override`        | 2     | an entry with `overrides`, in any doc                                                                                                |
| `rule`            | 2     | any other binding change                                                                                                             |
| `unconfirmed`     | 2     | changing an unconfirmed binding entry                                                                                                |
| `confirmed`       | 2     | with no `item`: changing another entry an owner confirmed; with one too, or in a draft: editing what it says                         |
| `feature_status`  | 2     | a feature's status                                                                                                                   |
| `retire`          | 2     | retiring or merging entries, retiring a doc, replacing a binding entry with one that isn't                                           |
| `record`          | 2     | a Repo record, a doc's status or budget, a feature with no `item`, removing from `changes`, and whatever no other rule names         |
| `policy`          | 2     | the policy                                                                                                                           |

A design's builders are the items its item is implemented by and its item's sub-items. `settle_done` needs at
least one Done and every other closed, cancelled ones aside. A feature moving back, or to deprecated or removed,
stays `feature_status`, as does a feature made at a later status in the same revision. A policy may leave out `settle_done` and `feature_forward` (`OPTIONAL`): until it names
one, a change falls under the rule it fell under before, so adding a rule to the code lowers nothing until an
owner accepts it. Both are judged when the change is proposed, so a proposal keeps the level it was given.

An entry binds unless its kind is behaviour, fact, question, incident, text or source, and any entry
binds in a section of rules (`BINDING_SECTIONS`). An agent that replaces a fact says where the new one
is from, in `from_source` or a `cause`.

- **Level 0** applies at once. `decided_by` stays null.
- **Level 1** waits for a reviewer account the policy names, never the one that proposed it. The level
  is worked out again at accept: when it rose, the reviewer gets 403 and the revision waits on the
  owner. When GitHub reports a linked PR of its `item` merged into the repo's default branch, it
  applies by itself if the item has steps and none of them, skipped ones aside, is a reviewer's. Not
  under `planned`, `challenge` or `feature_forward`: the first two rest on what the proposer claims, and a
  feature's status is a reviewer's call, so they stay for a reviewer or an owner, as does one that can't apply.
- **Level 2** waits for the owner.

**An approved plan** (`approvals.py`) is the item's newest comment starting `plan —`, with an owner
finishing a step titled `Approve plan` after the comment was last edited. An entry is an active rule,
decision or must hold of an approved design. Either may be on the item, one above it, or an idea one of
them implements. The server can't tell whether the plan means the change: that's the reviewer's.

**The levels policy** (`policy.py`, one `LevelsPolicy` per workspace) is data:

```json
{
  "merge": [{ "id": "production", "text": "...", "enforced_by": "agent" }],
  "l0": { "repos": ["docs"], "paths": ["docs/", "*.md"], "max_lines": 99, "rules": [] },
  "reviewers": ["<user id>"],
  "knowledge": [{ "id": "charter", "text": "...", "enforced_by": "code", "level": 2 }]
}
```

`merge` holds the reasons a merge is the owner's (all of `MERGE`), `l0` what may merge with no review,
and `knowledge` every rule of the table with its level. Nothing here applies `merge` or `l0`: they are
for whoever merges. `enforced_by` says whether code or an agent's judgment applies a rule. `override`
and `policy` can't be below 2. A policy changes only by an owner account's own proposal or accept;
quoting the owner isn't enough for it. With no policy, or one that fails its check, only level 0 and
the owner's word apply: any other level is null and waits on the owner, and nobody is a reviewer.

**Identities** (`identities.py`). The `SQUADRON_STEP_EFFECTS` file names the owner and Tower accounts:
`{"owners": [<user id>, ...], "tower": <user id>}`. Everyone else is an agent, workspace admins too.
When the file is missing or bad, names no owner, or names one account as an owner and as `tower` or
in `roles`, nobody counts as the owner: every revision stays proposed, level 0 included, and deciding
answers 503.

**The owner's word** (`causes.py`) applies at once: an owner account's own proposal, or one whose
`cause` is a comment or step note (`{"step": <step id>, "quote"}`) an owner wrote. A quote isn't enough to
edit what a confirmed entry says.

- A comment is the owner's when its `actor` is an owner and nobody else edited it last. `created_by`
  doesn't count, since v1 takes it from the request. A step note is its owner's when the activity
  row that wrote it is. What a wait step wrote is nobody's word; a wait's comments carry
  `external_source: "squadron:wait"`.
- From anyone but an owner, a cause is refused unless the caller can read its item, the doc governs
  that item, and `quote` is in the text (three words or more, or all of it; what a comment holds in a
  blockquote isn't its writer's). A spec or design takes its causes from its item and those above it;
  a feature, product or project profile from its project; a repo or group from the projects it served
  before the change; the charter from anywhere. The server can't tell whether the words mean what the
  revision says: the quote is kept on it for the history.

**Citations** (`citations.py`). A comment or step note that names an entry's address, such as
`charter#R1`, cites it. `record_provenance` hands over every activity row, so this needs no upstream edit.
The citations follow the text: an edit adds and removes them, a deleted comment has none. Only entries
its writer can read are cited. A new citation sets the entry's `last_cited_at`. A doc's address without a
key cites nothing. The row of a comment created over v1 has no comment id, so it is found by its item and
text.

**Confirming** (`confirming.py`). An entry is `confirmed` only by an act of an owner account:

- their own revision, or their accept, confirms every active entry it touches;
- a revision applied on their quoted comment or step note confirms the entries it adds or supersedes with.
  It doesn't confirm one it only edits, and the server can't tell whether the new words match the quote;
- finishing a step as done confirms the entries its detail lists: those a line starts with, after an
  optional bullet, and any more after a comma. The line then ends, or a description follows a colon or a
  spaced dash. A sentence lists none, also one that starts with an address;
- `POST knowledge/confirm/` with `{"address": <entry>}`.

A comment that only names an address cites it and confirms nothing, the owner's too: it may say the entry
is wrong. A reviewer's accept, level 0 and a merge confirm nothing. `POST knowledge/unconfirm/` takes a
confirmation back, from the `tower` account only, so no owner either. A confirmed text's `body` and a
confirmed source's `target` change by `supersede`, never `edit`, or new words would keep the old
confirmation. Any other edit of a confirmed entry, its watches aside, is level 2 whatever the policy says,
also in a draft spec and on the owner's quoted words: it waits for an owner account, whose accept confirms
it again. A failure while citing or confirming is logged and never breaks the comment or step write.

**Local marks** (`LocalMark`), at `knowledge/local-marks/`: an owner's comment or step note that matters
only to its item. `POST` takes `{"comment": <id>}` or `{"step": <id>}`, from any member who may propose, and
`"local": false` takes the mark back. A comment someone else edited, or that was deleted, can be marked too. A
mark keeps the text it was put on and stops counting (`LocalMark.stands`) once that changes. `GET ?item=KEY-12`
lists those that stand.

**Feed rows.** An applied revision writes activity rows with field `knowledge`: on the item for a
spec, else one with no item in each project the doc reaches, archived ones aside. `new_value` holds
the revision's id and the addresses it touched, never the text. The item's activity shows a spec's row as
"changed <address>", with the reason read from `knowledge/revisions/<id>/` by whoever may read it.

**In the web app** (`components/squadron/knowledge/`). Three pages, read from session-only routes in
`browse.py`, which follow the same access rules:

- `/<slug>/projects/<id>/knowledge/`, the Knowledge entry in the project sidebar: the owner's Waits on you box
  (the inbox counted by group, and the product doc's unconfirmed entries with Go through them, which walks them
  one at a time), the product doc, the feature
  tree, then the charter, profiles, active designs and references. Specs, and docs that are settled or retired,
  aren't listed. A guest who can't read the project's docs doesn't get the entry. Read from
  `knowledge/index/?project=<id>`.
- `/<slug>/knowledge/?address=<any address>` opens every form. It marks the entry named and opens it, also
  one that was replaced (with a link to its successor) or retired. Its top goes to the top
  of the page, or as near as the page scrolls, once the long
  entries around it are folded, and again when its link is followed again. An entry shows with an open dot when it isn't confirmed and its key at the side: whole when it fits in three lines, else as its bold title (or its first
  two lines) and a hint of what's inside. The fold is measured on screen. A tap opens all of it, with its address, kind,
  reason and source, and Confirm (an owner account), Suggest a fix (sent as a `supersede`), Copy address and History.
  Open all does it for the whole doc. An owner also gets
  Go through them for the doc's unconfirmed entries; nothing confirms more than one at a time. Below are the doc's revisions, and on a feature the open items changing it. `levels` shows
  the policy, and a file links to GitHub. A feature with no doc yet has a page too. Read from
  `knowledge/page/?address=`.
- `/<slug>/knowledge/inbox/`: what waits on the owner, then what waits on a review, newest first and at most 100
  of each. What waits on the owner is grouped by each card's `group` (`browse.group_of`): `status` (it only moves
  doc or feature statuses), then `retire` (it only retires entries), each with one Accept and Reject for the ticked
  cards, then `read`, where each operation is a ticked line and Accept leaves out the unticked ones with a note.
  Every card says when it is `out_of_date` (the comparison an accept makes, against how things stand now), and names in
  `overlaps` the other waiting proposals that change the same thing, each `newer` or not. One that is out of date or has
  a newer one shows no Accept, only Reject, and a group's Accept skips it. The Spec panel's proposals say the same.
  A retirement shows struck through and a status change as one line, old → new. Each list's `groups` counts every
  waiting row, not only those shown, as the index's `waiting.groups` does. Accept and Reject show only to an
  account that may decide that one; the decide route still checks. Read from `knowledge/inbox/`. The push opens this path, so `INBOX` in `notify.py` and the web route change together.

**The Spec panel** (`components/squadron/spec/`), above the steps on the item page and in peek, read from the
session-only `projects/<id>/issues/<id>/spec-panel/` (`panel.py`). That read never creates a spec, and an item
whose spec has no entries and nothing proposed shows no panel. It gives:

- the spec and its active entries;
- the baseline with what set it, and the applied revisions decided after the baseline revision was. A proposal
  made before the baseline and accepted after it counts as a change;
- the proposals, each with `can_decide` as the inbox sets it;
- the item's readiness.

The panel reads it again whenever one of the item's steps changes in the steps panel, because finishing a step
can set the baseline or change the readiness.

Sections fold to one line with a count, and entries to one line. A tap opens an entry's sheet (a bottom sheet
on a phone, in place on a wider screen) with its reason, whether it's confirmed, and the owner's Confirm and
Edit. New words in an edit are sent as a `supersede`, which gives the entry a new key. The change line says
"since you approved" only when the viewer is the owner whose finish set the baseline, "since <name> approved"
for another owner, "since work started" for a start, and "since its baseline" otherwise. Every control in it is
44px or more on a phone (`LINK` in `linked-text.tsx` does this for links in text).

**The Features panel** (`components/squadron/features/`), above the Spec panel, is read-only and comes from the
session-only `projects/<id>/issues/<id>/features-panel/` (`features_panel.py`). An item's lists the features its spec
names in `changes`. An epic's lists those that it or any item below it changes, cancelled items aside, with the items
behind each and the open items that name none. It gives a reader only the features and items they can open, and no
feature means no panel. An epic's agent context doesn't take in what its items change.

**An entry's words are Markdown** (`markdown.tsx`, with its tree plugins in `markdown-tree.ts`): its text, its reason
and a quote, wherever they show. Edit boxes and the API keep the raw text. Three rules go beyond the library's:

- HTML shows as text and an image as a link, so an entry never loads anything;
- every address stays a link, in code and tables too, and a single line break stays one;
- an entry that Markdown would cut (footnotes, a row with too many cells) shows as plain text.

A table of three or more columns shows each row as a block on a phone. A doc's summary, sources and a revision's own
reason aren't Markdown.

Addresses in entries, inbox cards and item comments are links to the address page. In running text that takes an
entry's address or a doc's; a bare `charter` or `levels` stays text. In a comment the link is drawn by an editor
decoration (`comment-links.ts`) and the stored text doesn't change, because citations and local marks compare it.
`addresses.ts` repeats the running-text part of `addresses.py`; both are tested against
`ext/tests/address_samples.json`, so add a new form there too.

## Images

`.github/workflows/squadron-images.yml` builds `backend`, `frontend`, `admin`, `space` and `live`
for amd64. PRs to `squadron` only build, and skip while draft (marking one ready builds it); there
the E2E job builds `backend`, `live` and `frontend`. Pushes publish to `ghcr.io/a5r0n/plane/<image>`:

- a push to `squadron` as `squadron` and `sha-<short>`;
- a release tag as that same tag and `sha-<short>`.

The packages are public, so pulling them needs no login.

The proxy has no fork changes, so it stays upstream's image. Upstream's Branch Build CE needs
Docker Hub secrets the fork doesn't have, so disable it in the repo's Actions settings rather than
in the file.

## Backend tests

`.github/workflows/squadron-tests.yml` runs the full Django suite from `docker-compose-test.yml` on
non-draft PRs to `squadron`, as the `Backend tests` check. It and `Migrations` run only when the PR
touches `apps/api/`, `docker-compose-test.yml`, the workflow or `fork/api-changed.sh`, the script that
decides; on other PRs both report green without running anything. When they run, no test is skipped.

The tests run in parallel, one worker per logical core and at most 8 (`pytest -n logical
--maxprocesses 8`, the compose file's default command): 4 on a GitHub runner, the fastest of 2, 3, 4
and 6 there. A worker gets its own test database from pytest-django and its own
Redis database from `plane/settings/test.py` (Valkey has 16), which `apps/api/conftest.py` empties
before each test, because the order of tests on a worker varies. RabbitMQ and MinIO are shared. The
test settings also use a fast password hasher, because nearly every test creates a user.

The image is `Dockerfile.api`, the one the E2E job builds. CI reads E2E's layer cache and never writes
to it; `requirements/test.txt` is installed when the container starts. Both jobs also check for a file
the container writes when it's done, because Compose can exit 0 when a service dies before the tests
start.

`docker-compose-test.yml` sets `API_KEY_RATE_LIMIT` to `100000/minute` under the `api-tests`
service's `environment:`, which overrides the value from `apps/api/.env`, so local runs and CI get
the same limit and `.env` needs no edit. The default (`60/minute`) fails these tests at `v1.4.3`
with a 429:

- `plane/tests/contract/api/test_projects.py::TestProjectListCreateAPIEndpoint::test_list_relational_order_by_injection_does_not_500`
- `plane/tests/contract/api/test_projects_lite.py::TestProjectsLite::test_returns_paginated_results`
- `plane/tests/contract/api/test_projects_lite.py::TestProjectsLite::test_returns_only_lite_fields`
- `plane/tests/contract/api/test_projects_lite.py::TestProjectsLite::test_archived_excluded_by_default`
- `plane/tests/contract/api/test_projects_lite.py::TestProjectsLite::test_include_archived_returns_all`

Every `api_key_client` test uses the same token, so they share one throttle bucket in Redis, and
which tests go over depends on how fast the run is. A run under the default limit (outside this
compose file) can fail others.

## E2E

The `E2E` job in `squadron-images.yml` brings up `docker-compose-e2e.yml` on every non-draft
PR to `squadron` from the images it just built (db, valkey, rabbitmq, api, live, the web app,
a GitHub worker; the db on tmpfs, migrations once) and runs the TypeScript suite in `tests/e2e`. It skips the stack, but still
builds, when a PR touches none of `apps/api`, `apps/live`, `apps/web`, `packages`, `tests/e2e`, the compose
file, the lockfile or the workflow.

The suite sets the stack up over HTTP as a new user would (instance admin, sign-in, workspace,
API token, project), then checks cross-service flows:

- `tests/pages.test.ts`: project pages between the v1 API and an editor-like Hocuspocus client
  (same URL, token and cookie as the web editor).
- `tests/mcp.test.ts`: a smoke run of `plane-mcp-server`, pinned by SHA in `src/mcp.ts`, over
  stdio.
- `tests/epics.test.ts`: the v1 API refusing an epic in a cycle or module.
- `tests/activity.test.ts`: the fork's activity routes, their `provenance` key and the provenance
  recorded on a step row. The stack's worker doesn't run that task, so comment rows and the
  provenance it records are covered in pytest.
- `tests/github.test.ts`: the GitHub webhook's signature check, ping and queueing, and a merge finishing
  the step whose `ends:` line names its PR.
- `tests/step-blocks.test.ts`: two items waiting on each other's steps: a loop refused, the waiter
  held Blocked after its first step's effect starts it, then both run through.
- `tests/knowledge.test.ts`: the knowledge reads with nothing stored: an empty search, a doc that
  isn't there, a bad address. Then an agent's revision waits, the owner accepts it, and the entry
  and its feed row are there. Setup names the owner in `tests/e2e/.config/step-effects.json`, which
  the compose file mounts into the API. Then an agent's Approve on a step listing three entries confirms
  none of them, and the owner's confirms all three. A new item's spec reads empty, then shows a proposed
  entry in `fields=spec` and in search; creating it by the hook, its baseline at the start and its closing need tasks
  the stack's worker doesn't run, so pytest covers them. The owner's Approve on a plan baselines a spec that never
  started, an agent's change to a must hold then waits, and a second Approve records the newer revision. Next, the
  context and readiness of an item that implements an idea with a
  design, changes a feature and links a page agents can't open; of a feature with no item; and of an ops item.
  Then the foldback list of an item created already started: the owner's comment is on it until an agent's
  revision cites it. A step with `wait: foldback` finishes at once on an empty list, and else when the last answer is
  marked. The stack's worker writes no state history; pytest covers that. One proposal replaces another, and its
  proposer withdraws first the one and then the other, which nobody else may.
- `tests/knowledge-pages.test.ts`: the knowledge pages in a real browser, in a workspace of its own. Every form of
  entry address but `group:` (nothing creates one over the API; component tests cover it) is tapped in a doc page,
  an inbox card and an item comment, and opens its entry, in view. An entry below long ones
  shows from its title on, at desktop and phone size, whether it fits the page or is taller. The owner accepts two
  proposals and rejects one, then accepts an agent's system repo. The four pages fit a phone's width, and so do long entries with tables,
  code, links and endless words, closed, open one at a time and all open, with 44px for everything to tap. An image
  in an entry is never asked for.
- `tests/features-panel.test.ts`: the Features panel of an item and of an epic at a phone's width, closed and open,
  each measured the same way; its links; and no panel for an item that names no feature.
- `tests/spec-panel.test.ts`: the Spec panel at a phone's width, on a spec the owner's Approve baselined. Folded,
  with an entry open, editing it, with the changes open and with a Reject note open, nothing scrolls sideways
  and every button, link and field in the panel measures 44px or more each way. The owner accepts the
  agent's proposal there, confirms an entry and edits another, each read back over the API, and the item's
  activity shows the edit's revision with its reason.
- `tests/activity-feed.test.ts`: the workspace feed: a new reader, ack then an empty wait, a step
  waking a held request, and a plain request served while more feed requests are held than there
  are workers.

The stack's one celery worker (`tests/e2e/worker/github_worker.py`) runs only GitHub deliveries; every
other task does nothing. It reads which project the repo `e2e/app` belongs to from a file setup writes.

Add a flow as a new `tests/<area>.test.ts`; `inject("stack")` gives it the user, workspace,
project and API key. The files run side by side in that workspace: one whose flows need an empty workspace makes
its own with `createWorkspace`.

**In a browser.** `useBrowser()` (`src/browser.ts`) opens the web app signed in, at desktop or `PHONE` size, in the
Chromium that `playwright-core` pins. A small proxy puts the web app and the API on one origin. A browser test is slow, so
keep it for flows that need the real page, and cover the rest in the web app's component tests or over HTTP.

To run it locally (needs Node, pnpm and `uv`):

```bash
docker compose -f docker-compose-e2e.yml up -d --build --wait
pnpm install && pnpm --filter @plane/e2e browser && pnpm --filter @plane/e2e test
docker compose -f docker-compose-e2e.yml down
```

`E2E_API_PORT`, `E2E_LIVE_PORT` and `E2E_WEB_PORT` move the published ports (18000, 13100, 13000); point the suite
at them with `E2E_API_URL`, `E2E_LIVE_URL` and `E2E_WEB_URL`.

## look

[`tests/look`](tests/look/README.md) lets agents see the web app: it opens the fork's screens in a throwaway stack built
from the checkout and leaves screenshots at phone and desktop size. It asserts no flows and never runs in CI. The tool it
uses isn't a dependency of the repo.

## Migrations

Fork tables come from the fork's own migration graph in `apps/api/plane/ext/migrations/`, under
the `squadron_ext` label, so its numbers never collide with upstream's `db` ones.

- The first fork migration depends on the latest `db` migration at the base it's written on, and
  that dependency never moves. Later ones depend on the previous fork migration (plus any newer
  `db` migration they need).
- Additive only: a fork migration creates `squadron_ext_*` tables, with FKs into upstream tables.
  It never alters, drops or adds columns to an upstream table. The previous image then still runs
  against the new schema, so rolling back is deploying the previous image.
- Every `RunPython` has a `reverse_code`.

`plane/ext/tests/test_migrations_additive.py` reads the SQL of every fork migration and fails on one
that touches an upstream table or takes anything away from ours. It can't read `RunPython`, so it
fails on that too: one that's needed gets named in the test, with its reason.

The `Migrations` check (`.github/workflows/squadron-tests.yml`) runs on non-draft PRs to `squadron`
that touch the API (Backend tests, above): it applies all migrations, fails if
`makemigrations --check --dry-run` finds a model change without a migration in `db` or
`squadron_ext`, then undoes the fork migrations (`migrate squadron_ext zero`) and applies them again.

## Versions

Versions are `vBASE-squadron.FEATURE.FIX`, for example `v1.4.3-squadron.1.0`. A git tag on
`squadron` is a release.

- `FEATURE`: a new feature, a migration or a breaking change to fork routes.
- `FIX`: bug fixes. A fix release never contains a migration.
- A release with a migration bumps `FEATURE`; dump the database before deploying it.
- A new upstream base resets both numbers.
- `package.json` stays upstream's.

## Moving to a new upstream base

We don't follow `preview`. We stay on one release tag and move once, when the next upstream
release is out:

```bash
git fetch upstream --tags && git merge <new-release-tag>
# Never hand-merge the lockfile: take the tag's and regenerate it.
git checkout <new-release-tag> -- pnpm-lock.yaml && pnpm install
pnpm install --frozen-lockfile   # must pass
```

Then re-apply any hook whose upstream file moved (`git status` shows modify/delete), run the
checks, and update the hook log (`fork/check-hooks.sh` flags logs whose file moved).
Check the fork migrations still apply on the new base (the `Migrations` check). Their `db`
dependencies stay as they are.
