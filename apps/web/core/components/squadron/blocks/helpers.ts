/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { TOAST_TYPE, setToast } from "@plane/propel/toast";
// local imports
import type { TStepRef } from "../steps/types";

/** "KEY-1 › Build", or just "KEY-1" for the whole item. */
export const endLabel = (identifier: string, step: TStepRef | null | undefined) =>
  step ? `${identifier} › ${step.title}` : identifier;

/** The API's own words for a refused write (a loop, a done step), else a generic line. */
export const errorText = (error: unknown) => {
  const body = error as { error?: string; detail?: string } | undefined;
  return body?.error ?? body?.detail ?? "Something went wrong. Please try again.";
};

export const toastNotSaved = (title: string, error: unknown) =>
  setToast({ type: TOAST_TYPE.ERROR, title, message: errorText(error) });

// Rows the server writes for blocks; upstream's whole-item rows say "added blocked_by relation".
const BLOCK_COMMENT = /^(added a block|removed a block|removed a closed block|block closed|set [^:]+: )/;

/** True for a block's activity row (added, removed, closed, or the state it set). */
export const isBlockActivity = (row?: { field?: string | null; comment?: string | null }) =>
  !!row && (row.field === "blocked_by" || row.field === "blocking") && BLOCK_COMMENT.test(row.comment ?? "");
