/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable } from "mobx";
// local imports
import { BLOCK_KEYS } from "./types";
import type { TBlockKey, TBlockRow } from "./types";

type TRow = Partial<TBlockRow> & Record<string, unknown>;

export const isStepBlock = (row: TRow) => !!(row.step || row.related_step);

/** Each item's step blocks, kept apart from upstream's relation ids (one item can hold several). */
export class BlocksStore {
  rowsByIssue: Record<string, Record<TBlockKey, TBlockRow[]>> = {};

  constructor() {
    makeObservable(this, { rowsByIssue: observable, take: action });
  }

  rows = (issueId: string, key: TBlockKey): TBlockRow[] => this.rowsByIssue[issueId]?.[key] ?? [];

  count = (issueId: string) => this.rows(issueId, "blocked_by").length + this.rows(issueId, "blocking").length;

  /** Keeps the step blocks of a relations list and returns the rest as upstream knows it. */
  take = <T extends object>(issueId: string, response: T): T => {
    const lists = response as unknown as Record<string, TRow[] | undefined>;
    const rest: Record<string, unknown> = { ...lists };
    const kept = { blocked_by: [], blocking: [] } as Record<TBlockKey, TBlockRow[]>;
    for (const key of BLOCK_KEYS) {
      const rows = lists[key];
      if (!Array.isArray(rows)) continue;
      kept[key] = rows.filter(isStepBlock) as TBlockRow[];
      rest[key] = rows
        .filter((row) => !isStepBlock(row))
        .map(({ step: _step, related_step: _related, open: _open, ...row }) => row);
    }
    this.rowsByIssue[issueId] = kept;
    return rest as T;
  };
}

export const blocksStore = new BlocksStore();
