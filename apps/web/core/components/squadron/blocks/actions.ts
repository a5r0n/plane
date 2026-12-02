/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// local imports
import type { TBlockEnds, TBlocksApi } from "./service";
import type { TBlockRow, TRef } from "./types";

/** Block writes; each refreshes the item afterwards, since a block can set it Blocked or In Progress. */
export const blockActions = (api: TBlocksApi, refresh: (ref: TRef) => Promise<unknown> | void) => {
  const refreshLater = (ref: TRef) =>
    void Promise.resolve()
      .then(() => refresh(ref))
      .catch(() => undefined);
  return {
    /** This item's step waits on another item's step, or on that whole item when relatedStepId is null. */
    waitOn: async (ref: TRef, stepId: string, other: string, relatedStepId: string | null) => {
      const ends: TBlockEnds = relatedStepId ? { step: stepId, related_step: relatedStepId } : { step: stepId };
      const rows = await api.create(ref.slug, ref.projectId, ref.issueId, other, ends);
      refreshLater(ref);
      return rows;
    },
    /** Removes the one block a relations row stands for, by its exact ends. */
    remove: async (ref: TRef, row: TBlockRow) => {
      const ends = { step: row.step?.id ?? null, related_step: row.related_step?.id ?? null };
      await api.remove(ref.slug, ref.projectId, ref.issueId, row.id, ends);
      refreshLater(ref);
    },
  };
};

export type TBlockActions = ReturnType<typeof blockActions>;
