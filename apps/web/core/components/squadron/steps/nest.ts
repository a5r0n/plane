/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { sortBy } from "lodash-es";
import { parseSteps } from "./activity";
import type { TProvenance, TStep } from "./types";

export type TNestRow = {
  id: string;
  field?: string | null;
  old_value?: string | null;
  new_value?: string | null;
  created_at: string;
  provenance?: TProvenance | null;
};

const OPEN = new Set(["pending", "failed"]);
const OUTCOMES = new Set(["done", "failed"]);
const EFFECT = "effect:";
// a block's reactions come from another item's change, so no step row here caused them
const BLOCKS = "effect:blocks";

const asList = (value: ReturnType<typeof parseSteps>): Partial<TStep>[] =>
  Array.isArray(value) ? value : value ? [value] : [];

/** True when a step row moved any step from open to done or failed, as the server's effects read it. */
export const finishes = (row: TNestRow): boolean => {
  if (row.field !== "step") return false;
  const before = new Map(asList(parseSteps(row.old_value)).map((step) => [String(step.id), step]));
  return asList(parseSteps(row.new_value)).some((step) => {
    const prior = step.id ? before.get(String(step.id)) : undefined;
    return !!prior && OPEN.has(prior.status ?? "") && OUTCOMES.has(step.status ?? "") && step.status !== prior.status;
  });
};

const isEffect = (row: TNestRow) => (row.provenance?.agent ?? "").startsWith(EFFECT);

/** The cause a step row hands its effects: its agent, else its channel. */
const causeOf = (row: TNestRow) => row.provenance?.agent || row.provenance?.channel || "";

/**
 * Effect rows (agent `effect:<cause>`) go under the latest step row at or before them that finished a
 * step, preferring one whose cause matches; with none, and for blocks', they stay top-level.
 */
export const nestEffects = (rows: TNestRow[]): { children: Record<string, string[]>; nested: Set<string> } => {
  // on the same time an effect goes after its step, whichever way the list is sorted
  const ordered = sortBy(rows, [(row) => row.created_at, (row) => isEffect(row)]);
  const children: Record<string, string[]> = {};
  const nested = new Set<string>();
  const parents: TNestRow[] = [];
  for (const row of ordered) {
    const agent = row.provenance?.agent ?? "";
    if (agent === BLOCKS) continue;
    if (agent.startsWith(EFFECT)) {
      const wanted = agent.slice(EFFECT.length);
      const matching = parents.filter((p) => causeOf(p) === wanted);
      const parent = matching[matching.length - 1] ?? parents[parents.length - 1];
      if (parent) {
        (children[parent.id] ??= []).push(row.id);
        nested.add(row.id);
      }
    } else if (finishes(row)) parents.push(row);
  }
  return { children, nested };
};
