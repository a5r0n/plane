/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Dialog } from "@headlessui/react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { StateGroupIcon } from "@plane/propel/icons";
import type { ISearchIssueResponse } from "@plane/types";
import { Input } from "@plane/ui";
import { cn } from "@plane/utils";
// hooks
import useDebounce from "@/hooks/use-debounce";
// services
import { ProjectService } from "@/services/project";
// local imports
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
  search: (query: string) => Promise<TWaitOnTarget[]>;
  listSteps: (target: TWaitOnTarget) => Promise<TStep[]>;
  onPick: (target: TWaitOnTarget, relatedStepId: string | null) => Promise<unknown>;
  onClose: () => void;
};

const identifierOf = (item: TWaitOnTarget) => `${item.project__identifier}-${item.sequence_id}`;
const optionClass = "min-h-9 rounded-md px-2 text-left text-13 text-primary hover:bg-layer-transparent-hover";
// every row shares the list's columns, so IDs line up
const rowClass = "col-span-3 grid h-9 grid-cols-subgrid items-center gap-x-2 rounded-md px-2 text-left text-13";

function ItemCells({ item }: { item: TWaitOnTarget }) {
  return (
    <>
      <span className="whitespace-nowrap text-tertiary tabular-nums">{identifierOf(item)}</span>
      {item.state__group ? (
        <StateGroupIcon stateGroup={item.state__group} color={item.state__color} className="size-3.5" />
      ) : (
        <span />
      )}
      <span className="truncate text-primary">{item.name}</span>
    </>
  );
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

function Fade({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div
      data-testid="more-below"
      className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-surface-1 to-transparent"
    />
  );
}

/** Pick a work item of the same project, then one of its steps or the whole item, for a step to wait on. */
export function WaitOnPicker({ stepTitle, issueId, projectId, search, listSteps, onPick, onClose }: PickerProps) {
  const [query, setQuery] = useState("");
  const debounced = useDebounce(query, 300);
  const [items, setItems] = useState<TWaitOnTarget[]>([]);
  const [active, setActive] = useState(0);
  const [target, setTarget] = useState<TWaitOnTarget | null>(null);
  const [steps, setSteps] = useState<TStep[] | null>(null);
  const [saving, setSaving] = useState(false);
  const itemList = useMoreBelow(items);
  const stepList = useMoreBelow(steps);
  const rowRefs = useRef<(HTMLButtonElement | null)[]>([]);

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
    rowRefs.current[active]?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  useEffect(() => {
    if (!target) return;
    let live = true;
    setSteps(null);
    listSteps(target)
      .then((found) => live && setSteps(found))
      .catch(() => live && setSteps([]));
    return () => {
      live = false;
    };
  }, [listSteps, target]);

  const pick = (relatedStepId: string | null) => {
    if (!target || saving) return;
    setSaving(true);
    void onPick(target, relatedStepId).finally(() => setSaving(false));
  };

  const onSearchKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (items.length === 0) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((i) => Math.min(i + 1, items.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      setTarget(items[active]);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-4">
      <div className="text-14 font-medium text-primary">{stepTitle} waits on…</div>
      {!target ? (
        <>
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={onSearchKey}
            placeholder="Search work items in this project"
            aria-label="Search work items"
            aria-controls="wait-on-items"
            aria-activedescendant={items[active] ? `wait-on-${items[active].id}` : undefined}
            className="w-full"
          />
          <div className="relative flex min-h-0 flex-1 flex-col sm:flex-none">
            <div
              ref={itemList.ref}
              onScroll={itemList.measure}
              id="wait-on-items"
              role="listbox"
              aria-label="Work items"
              className="grid min-h-0 flex-1 auto-rows-min grid-cols-[max-content_max-content_minmax(0,1fr)] overflow-y-auto sm:max-h-80"
            >
              {items.map((item, index) => (
                <button
                  key={item.id}
                  ref={(el) => {
                    rowRefs.current[index] = el;
                  }}
                  id={`wait-on-${item.id}`}
                  type="button"
                  role="option"
                  aria-selected={index === active}
                  className={cn(rowClass, index === active ? "bg-layer-transparent-hover" : "")}
                  onMouseMove={() => setActive(index)}
                  onClick={() => setTarget(item)}
                >
                  <ItemCells item={item} />
                </button>
              ))}
              {items.length === 0 && (
                <div className="col-span-3 px-2 py-1 text-13 text-tertiary">No work items found</div>
              )}
            </div>
            <Fade show={itemList.moreBelow} />
          </div>
        </>
      ) : (
        <>
          <div className="grid grid-cols-[max-content_max-content_minmax(0,1fr)]">
            <div className={rowClass}>
              <ItemCells item={target} />
            </div>
          </div>
          <div className="relative flex min-h-0 flex-1 flex-col sm:flex-none">
            <div
              ref={stepList.ref}
              onScroll={stepList.measure}
              className="flex min-h-0 flex-1 flex-col overflow-y-auto sm:max-h-80"
            >
              <button type="button" className={optionClass} disabled={saving} onClick={() => pick(null)}>
                The whole item
              </button>
              {steps === null && <div className="px-2 py-1 text-13 text-tertiary">Loading steps…</div>}
              {steps?.map((step) => (
                <button
                  key={step.id}
                  type="button"
                  className={cn(optionClass, "truncate")}
                  disabled={saving}
                  onClick={() => pick(step.id)}
                >
                  {step.title}
                  {step.status !== "pending" && <span className="text-tertiary"> ({step.status})</span>}
                </button>
              ))}
            </div>
            <Fade show={stepList.moreBelow} />
          </div>
          <button
            type="button"
            className="self-start text-13 text-tertiary hover:underline"
            onClick={() => setTarget(null)}
          >
            ← Another item
          </button>
        </>
      )}
      <button type="button" className="self-end text-13 text-tertiary hover:underline" onClick={onClose}>
        Cancel
      </button>
    </div>
  );
}

const projectService = new ProjectService();
const stepsService = new StepsService();

type ModalProps = Pick<PickerProps, "stepTitle" | "issueId" | "projectId" | "onPick" | "onClose"> & {
  workspaceSlug: string;
};

/** WaitOnPicker in a dialog, searching the waiting item's project; a full-screen sheet on a narrow screen. */
export function WaitOnModal({ workspaceSlug, ...props }: ModalProps) {
  const { projectId } = props;
  const [search] = useState(
    () => (query: string) =>
      projectService.projectIssuesSearch(workspaceSlug, projectId, { search: query, workspace_search: false })
  );
  const [listSteps] = useState(
    () => (target: TWaitOnTarget) => stepsService.list(workspaceSlug, target.project_id, target.id)
  );
  return (
    <Dialog open onClose={props.onClose} className="relative z-30">
      <div className="fixed inset-0 bg-backdrop" aria-hidden="true" />
      <div className="fixed inset-0 z-30 flex sm:items-start sm:justify-center sm:px-4 sm:py-20">
        <Dialog.Panel className="flex h-full w-full flex-col bg-surface-1 sm:h-auto sm:max-h-full sm:max-w-xl sm:rounded-lg sm:shadow-raised-200">
          <WaitOnPicker {...props} search={search} listSteps={listSteps} />
        </Dialog.Panel>
      </div>
    </Dialog>
  );
}
