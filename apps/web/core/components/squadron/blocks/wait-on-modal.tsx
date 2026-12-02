/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import type { ISearchIssueResponse } from "@plane/types";
import { EModalPosition, EModalWidth, Input, ModalCore } from "@plane/ui";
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
>;

type PickerProps = {
  stepTitle: string;
  issueId: string;
  search: (query: string) => Promise<TWaitOnTarget[]>;
  listSteps: (target: TWaitOnTarget) => Promise<TStep[]>;
  onPick: (target: TWaitOnTarget, relatedStepId: string | null) => Promise<unknown>;
  onClose: () => void;
};

const identifierOf = (item: TWaitOnTarget) => `${item.project__identifier}-${item.sequence_id}`;
const optionClass = "min-h-9 rounded-md px-2 text-left text-13 text-primary hover:bg-layer-transparent-hover";

/** Pick a work item, then one of its steps or the whole item, for a step to wait on. */
export function WaitOnPicker({ stepTitle, issueId, search, listSteps, onPick, onClose }: PickerProps) {
  const [query, setQuery] = useState("");
  const debounced = useDebounce(query, 300);
  const [items, setItems] = useState<TWaitOnTarget[]>([]);
  const [target, setTarget] = useState<TWaitOnTarget | null>(null);
  const [steps, setSteps] = useState<TStep[] | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    search(debounced)
      .then((found) => live && setItems(found.filter((item) => item.id !== issueId)))
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [search, debounced, issueId]);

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

  return (
    <div className="flex flex-col gap-2 p-4">
      <div className="text-14 font-medium text-primary">{stepTitle} waits on…</div>
      {!target ? (
        <>
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search work items"
            aria-label="Search work items"
            className="w-full"
          />
          <div className="flex max-h-80 flex-col overflow-y-auto">
            {items.map((item) => (
              <button key={item.id} type="button" className={optionClass} onClick={() => setTarget(item)}>
                <span className="text-tertiary">{identifierOf(item)}</span> {item.name}
              </button>
            ))}
            {items.length === 0 && <div className="px-2 py-1 text-13 text-tertiary">No work items found</div>}
          </div>
        </>
      ) : (
        <>
          <div className="text-13 text-secondary">
            <span className="text-tertiary">{identifierOf(target)}</span> {target.name}
          </div>
          <div className="flex max-h-80 flex-col overflow-y-auto">
            <button type="button" className={optionClass} disabled={saving} onClick={() => pick(null)}>
              The whole item
            </button>
            {steps === null && <div className="px-2 py-1 text-13 text-tertiary">Loading steps…</div>}
            {steps?.map((step) => (
              <button
                key={step.id}
                type="button"
                className={optionClass}
                disabled={saving}
                onClick={() => pick(step.id)}
              >
                {step.title}
                {step.status !== "pending" && <span className="text-tertiary"> ({step.status})</span>}
              </button>
            ))}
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

type ModalProps = Pick<PickerProps, "stepTitle" | "issueId" | "onPick" | "onClose"> & {
  workspaceSlug: string;
  projectId: string;
};

/** WaitOnPicker in a modal, searching the whole workspace. */
export function WaitOnModal({ workspaceSlug, projectId, ...props }: ModalProps) {
  const [search] = useState(
    () => (query: string) =>
      projectService.projectIssuesSearch(workspaceSlug, projectId, { search: query, workspace_search: true })
  );
  const [listSteps] = useState(
    () => (target: TWaitOnTarget) => stepsService.list(workspaceSlug, target.project_id, target.id)
  );
  return (
    <ModalCore isOpen handleClose={props.onClose} position={EModalPosition.TOP} width={EModalWidth.XL}>
      <WaitOnPicker {...props} search={search} listSteps={listSteps} />
    </ModalCore>
  );
}
