/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TStep } from "../types";

export type TStepMenuAction =
  | "done"
  | "failed"
  | "skip"
  | "pending"
  | "wait-on"
  | "edit"
  | "insert-above"
  | "insert-below"
  | "move-up"
  | "move-down"
  | "delete";

export const ACTION_LABELS: Record<TStepMenuAction, string> = {
  done: "Mark done",
  failed: "Mark failed…",
  skip: "Skip",
  pending: "Back to pending",
  "wait-on": "Waits on…",
  edit: "Edit (title, detail, actor)",
  "insert-above": "Insert step above",
  "insert-below": "Insert step below",
  "move-up": "Move up",
  "move-down": "Move down",
  delete: "Delete",
};

/** The row menu for a step at index of count. */
export const stepActions = (step: Pick<TStep, "status">, index: number, count: number): TStepMenuAction[] => {
  const statuses: TStepMenuAction[] =
    step.status === "pending"
      ? ["done", "failed", "skip"]
      : step.status === "failed"
        ? ["pending", "skip"]
        : ["pending"];
  const moves: TStepMenuAction[] = [];
  if (index > 0) moves.push("move-up");
  if (index < count - 1) moves.push("move-down");
  // a done or skipped step can't start waiting
  const waits: TStepMenuAction[] = step.status === "done" || step.status === "skipped" ? [] : ["wait-on"];
  return [...statuses, ...waits, "edit", "insert-above", "insert-below", ...moves, "delete"];
};
