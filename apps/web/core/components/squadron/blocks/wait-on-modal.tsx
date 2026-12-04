/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Dialog } from "@headlessui/react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent, Ref } from "react";
import { observer } from "mobx-react";
import { ChevronRight, Search, X } from "lucide-react";
import { Button } from "@plane/propel/button";
import { StateGroupIcon } from "@plane/propel/icons";
import type { ISearchIssueResponse } from "@plane/types";
import { cn } from "@plane/utils";
// hooks
import { useProject } from "@/hooks/store/use-project";
import useDebounce from "@/hooks/use-debounce";
// services
import { ProjectService } from "@/services/project";
// local imports
import { KEEP_PEEK } from "../keep-peek";
import { StepsService } from "../steps/service";
import type { TStep } from "../steps/types";

export type TWaitOnTarget = Pick<
  ISearchIssueResponse,
  "id" | "name" | "project_id" | "project__identifier" | "sequence_id"
> &
  Partial<Pick<ISearchIssueResponse, "state__group" | "state__color">>;

type PickerProps = {
  stepTitle: string;
  issueId: string;
  projectId: string;
  projectName?: string;
  search: (query: string) => Promise<TWaitOnTarget[]>;
  listSteps: (target: TWaitOnTarget) => Promise<TStep[]>;
  onPick: (target: TWaitOnTarget, relatedStepId: string | null) => Promise<unknown>;
  onClose: () => void;
  searchRef?: Ref<HTMLInputElement>;
};

// What is picked: an item, and one of its steps or (step null) the whole item.
type TPick = { target: TWaitOnTarget; step: TStep | null };

// One keyboard stop in the list: an item row, or an option under the expanded item.
type TRow = { kind: "item"; item: TWaitOnTarget } | { kind: "option"; step: TStep | null };

const identifierOf = (item: TWaitOnTarget) => `${item.project__identifier}-${item.sequence_id}`;

/** How a step reads in the list: the current step is "Next step". */
function stepNote(step: TStep, current: TStep | undefined) {
  if (step === current) return { text: "Next step", dot: "bg-accent-primary" };
  if (step.status === "done") return { text: "Done", dot: "bg-success-primary" };
  if (step.status === "skipped") return { text: "Skipped", dot: "bg-layer-3" };
  return { text: "Not started", dot: "border border-strong" };
}

/** True while a scrolled list has rows below what it shows; re-measured when `content` changes. */
function useMoreBelow(content: unknown) {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [moreBelow, setMoreBelow] = useState(false);
  const measure = useCallback(() => {
    setMoreBelow(!!el && el.scrollTop + el.clientHeight < el.scrollHeight - 1);
  }, [el]);
  useLayoutEffect(measure, [measure, content]);
  return { ref: setEl, moreBelow, measure };
}

function Radio({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid size-4 flex-shrink-0 place-items-center rounded-full border",
        on ? "border-accent-strong" : "border-strong"
      )}
    >
      {on && <span className="size-2 rounded-full bg-accent-primary" />}
    </span>
  );
}

/** Pick a work item of the same project, then one of its steps or the whole item, for a step to wait on. */
export function WaitOnPicker(props: PickerProps) {
  const { stepTitle, issueId, projectId, projectName, search, listSteps, onPick, onClose, searchRef } = props;
  const [query, setQuery] = useState("");
  const debounced = useDebounce(query, 300);
  const [items, setItems] = useState<TWaitOnTarget[]>([]);
  const [open, setOpen] = useState<TWaitOnTarget | null>(null);
  const [steps, setSteps] = useState<TStep[] | null>(null);
  const [picked, setPicked] = useState<TPick | null>(null);
  const [active, setActive] = useState(0);
  const [saving, setSaving] = useState(false);
  const list = useMoreBelow([items, open, steps]);
  const rowRefs = useRef<(HTMLElement | null)[]>([]);

  useEffect(() => {
    let live = true;
    search(debounced)
      .then((found) => live && setItems(found.filter((item) => item.id !== issueId && item.project_id === projectId)))
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [search, debounced, issueId, projectId]);

  useEffect(() => setActive(0), [items]);

  useEffect(() => {
    if (!open) return;
    let live = true;
    setSteps(null);
    listSteps(open)
      .then((found) => live && setSteps(found))
      .catch(() => live && setSteps([]));
    return () => {
      live = false;
    };
  }, [listSteps, open]);

  // the flat order the arrow keys walk: each item, with the expanded one's options right after it
  const rows: TRow[] = items.flatMap((item): TRow[] =>
    item.id === open?.id
      ? [
          { kind: "item", item },
          { kind: "option", step: null },
          ...(steps ?? []).map((step) => ({ kind: "option" as const, step })),
        ]
      : [{ kind: "item", item }]
  );
  const current = steps?.find((step) => step.status === "pending" || step.status === "failed");

  useEffect(() => {
    rowRefs.current[active]?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  const toggle = (item: TWaitOnTarget) => setOpen((was) => (was?.id === item.id ? null : item));

  const choose = (row: TRow, index: number) => {
    setActive(index);
    if (row.kind === "item") toggle(row.item);
    else if (open) setPicked({ target: open, step: row.step });
  };

  const save = () => {
    if (!picked || saving) return;
    setSaving(true);
    void onPick(picked.target, picked.step?.id ?? null).finally(() => setSaving(false));
  };

  const onListKey = (event: KeyboardEvent<HTMLElement>) => {
    if (rows.length === 0) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((i) => Math.min(i + 1, rows.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      const row = rows[active];
      if (row) choose(row, active);
    }
  };

  const isPicked = (step: TStep | null) =>
    !!picked && picked.target.id === open?.id && (picked.step?.id ?? null) === (step?.id ?? null);
  const rowId = (row: TRow) =>
    row.kind === "item" ? `wait-on-${row.item.id}` : `wait-on-${open?.id}-${row.step?.id ?? "whole"}`;

  const summary = picked
    ? `${stepTitle} will wait on ${identifierOf(picked.target)}${picked.step ? ` · ${picked.step.title}` : ""}.`
    : "Nothing picked yet.";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-shrink-0 items-start gap-2 pt-3 pr-2 pl-4">
        <div className="min-w-0 flex-1 pt-2">
          <h2 id="wait-on-title" className="truncate text-16 font-medium text-primary">
            {stepTitle} waits on…
          </h2>
          <p className="text-13 text-tertiary">Pick a work item, or one of its steps.</p>
        </div>
        <button
          type="button"
          aria-label="Close"
          className="grid size-11 flex-shrink-0 place-items-center rounded-md text-tertiary hover:bg-layer-transparent-hover"
          onClick={onClose}
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="flex-shrink-0 px-4 pt-2 pb-3">
        <label className="flex h-11 items-center gap-2 rounded-md border border-subtle px-3 focus-within:border-accent-strong">
          <Search className="size-4 flex-shrink-0 text-tertiary" aria-hidden="true" />
          <input
            ref={searchRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={onListKey}
            placeholder={`Search work items in ${projectName ?? "this project"}`}
            aria-label="Search work items"
            aria-controls="wait-on-items"
            aria-activedescendant={rows[active] ? rowId(rows[active]) : undefined}
            className="min-w-0 flex-1 bg-transparent text-14 text-primary outline-none placeholder:text-placeholder"
          />
        </label>
      </div>
      <div className="relative flex min-h-0 flex-1 flex-col border-t border-subtle">
        <div
          ref={list.ref}
          onScroll={list.measure}
          id="wait-on-items"
          role="tree"
          aria-label="Work items"
          className="min-h-0 flex-1 overflow-y-auto px-2 py-2"
        >
          {rows.map((row, index) => {
            const ref = (el: HTMLElement | null) => {
              rowRefs.current[index] = el;
            };
            const hot = index === active;
            if (row.kind === "item") {
              const expanded = row.item.id === open?.id;
              return (
                <div
                  key={row.item.id}
                  ref={ref}
                  id={rowId(row)}
                  role="treeitem"
                  aria-level={1}
                  aria-expanded={expanded}
                  data-active={hot || undefined}
                  className={cn(
                    "flex min-h-11 cursor-pointer items-center gap-2 rounded-md px-2 text-13",
                    hot && "bg-layer-transparent-hover"
                  )}
                  onMouseMove={() => setActive(index)}
                  onClick={() => choose(row, index)}
                  onKeyDown={onListKey}
                >
                  <span className="w-16 flex-shrink-0 whitespace-nowrap text-tertiary tabular-nums">
                    {identifierOf(row.item)}
                  </span>
                  <span className="grid size-3.5 flex-shrink-0 place-items-center">
                    {row.item.state__group && (
                      <StateGroupIcon
                        stateGroup={row.item.state__group}
                        color={row.item.state__color}
                        className="size-3.5"
                      />
                    )}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-primary">{row.item.name}</span>
                  <ChevronRight
                    aria-hidden="true"
                    className={cn("size-4 flex-shrink-0 text-tertiary transition-transform", expanded && "rotate-90")}
                  />
                </div>
              );
            }
            const on = isPicked(row.step);
            const note = row.step
              ? stepNote(row.step, current)
              : { text: open ? `Waits until ${identifierOf(open)} is done` : "", dot: "" };
            return (
              <div
                key={rowId(row)}
                ref={ref}
                id={rowId(row)}
                role="treeitem"
                aria-level={2}
                aria-selected={on}
                data-active={hot || undefined}
                className={cn(
                  "ml-6 flex min-h-11 cursor-pointer items-center gap-3 rounded-md border-l border-subtle px-3 text-13",
                  on ? "bg-accent-subtle" : hot && "bg-layer-transparent-hover"
                )}
                onMouseMove={() => setActive(index)}
                onClick={() => choose(row, index)}
                onKeyDown={onListKey}
              >
                {row.step && <span aria-hidden="true" className={cn("size-2 flex-shrink-0 rounded-full", note.dot)} />}
                <span className="flex min-w-0 flex-1 flex-col py-1">
                  <span className="truncate text-primary">{row.step ? row.step.title : "Whole item"}</span>
                  <span className="truncate text-12 text-tertiary">{note.text}</span>
                </span>
                <Radio on={on} />
              </div>
            );
          })}
          {open && steps === null && <div className="ml-6 px-3 py-2 text-13 text-tertiary">Loading steps…</div>}
          {items.length === 0 && <div className="px-2 py-2 text-13 text-tertiary">No work items found</div>}
        </div>
        {list.moreBelow && (
          <div
            data-testid="more-below"
            className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-surface-1 to-transparent"
          />
        )}
      </div>
      <div className="flex flex-shrink-0 flex-col gap-3 border-t border-subtle px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:flex-row sm:items-center">
        <p className="min-w-0 flex-1 truncate text-13 text-secondary" data-testid="wait-on-summary">
          {summary}
        </p>
        <div className="flex gap-2">
          <Button size="xl" variant="secondary" className="h-11 flex-1 sm:flex-none" onClick={onClose}>
            Cancel
          </Button>
          <Button size="xl" className="h-11 flex-1 sm:flex-none" disabled={!picked || saving} onClick={save}>
            Wait on this
          </Button>
        </div>
      </div>
    </div>
  );
}

const projectService = new ProjectService();
const stepsService = new StepsService();

type ModalProps = Pick<PickerProps, "stepTitle" | "issueId" | "projectId" | "onPick" | "onClose"> & {
  workspaceSlug: string;
};

/** WaitOnPicker in a dialog over the waiting item's project: a full-screen sheet on a phone, centred on desktop. */
export const WaitOnModal = observer(function WaitOnModal({ workspaceSlug, ...props }: ModalProps) {
  const { projectId } = props;
  const { getProjectById } = useProject();
  const [search] = useState(
    () => (query: string) =>
      projectService.projectIssuesSearch(workspaceSlug, projectId, { search: query, workspace_search: false })
  );
  const [listSteps] = useState(
    () => (target: TWaitOnTarget) => stepsService.list(workspaceSlug, target.project_id, target.id)
  );
  const searchRef = useRef<HTMLInputElement>(null);
  // on touch, leave the keyboard down until the search field is tapped
  const [touch] = useState(() => window.matchMedia?.("(pointer: coarse)").matches ?? false);
  return (
    <Dialog
      open
      onClose={props.onClose}
      initialFocus={touch ? undefined : searchRef}
      aria-labelledby="wait-on-title"
      className="relative z-30"
    >
      <div className="fixed inset-0 bg-backdrop" aria-hidden="true" />
      <div className="fixed inset-0 z-30 flex sm:items-center sm:justify-center sm:p-4">
        <Dialog.Panel
          {...{ [KEEP_PEEK]: "" }}
          className="flex h-full w-full flex-col bg-surface-1 sm:h-auto sm:max-h-[min(600px,100%)] sm:max-w-[560px] sm:rounded-lg sm:shadow-raised-200"
        >
          <WaitOnPicker
            {...props}
            projectName={getProjectById(projectId)?.name}
            search={search}
            listSteps={listSteps}
            searchRef={searchRef}
          />
        </Dialog.Panel>
      </div>
    </Dialog>
  );
});
