/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TStepRef } from "../steps/types";

export type TBlockKey = "blocked_by" | "blocking";
export const BLOCK_KEYS: TBlockKey[] = ["blocked_by", "blocking"];

// A relations-list row for a step block: the other item, the waiter's step and the target's step.
export type TBlockRow = {
  id: string;
  project_id: string;
  sequence_id: number;
  name: string;
  relation_type: TBlockKey;
  step: TStepRef | null;
  related_step: TStepRef | null;
  open: boolean;
};

export type TRef = { slug: string; projectId: string; issueId: string };
