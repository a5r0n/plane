/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TProvenance, TStep } from "./types";

type TRow = {
  verb?: string;
  old_value?: string | null;
  new_value?: string | null;
  comment?: string;
  provenance?: TProvenance | null;
};
type TParsed = Partial<TStep> | Partial<TStep>[] | null;

export type TStepText = {
  text: string;
  title?: string;
  note?: string;
  /** The pressed button's label: the row reads "pressed <label> on <title>". */
  label?: string;
  /** Written by an agent over the API: the actor gets an "(agent)" mark. */
  byAgent?: boolean;
  session?: string;
  /** Finished by a wait step's event. */
  byWait?: boolean;
};

export const parseSteps = (value?: string | null): TParsed => {
  if (!value) return null;
  try {
    return JSON.parse(value) as TParsed;
  } catch {
    return null;
  }
};

const cause = (row: TRow, finished: boolean): Partial<TStepText> => {
  const agent = row.provenance?.agent ?? "";
  if (finished && agent.startsWith("button:")) return { label: agent.slice("button:".length) };
  if (agent.startsWith("wait:")) return { byWait: true };
  if (row.provenance?.channel === "api" && agent && !agent.startsWith("effect:"))
    return { byAgent: true, session: row.provenance.session ?? undefined };
  return {};
};

/** One `field: step` activity row as text: what the write did, named by step title, and what caused it. */
export const describeStepActivity = (row: TRow): TStepText => {
  const old = parseSteps(row.old_value);
  const next = parseSteps(row.new_value);
  if (Array.isArray(old) || Array.isArray(next)) {
    if (row.comment?.startsWith("reordered")) return { text: "reordered the path" };
    if (row.comment?.startsWith("applied template ")) return { text: row.comment };
    return { text: `replaced the path (${Array.isArray(next) ? next.length : 0} steps)` };
  }
  if (row.verb === "created" && next) return { text: "added step", title: next.title };
  if (row.verb === "deleted" && old) return { text: "removed step", title: old.title };
  if (old && next) {
    const note = next.note || undefined;
    if (old.status !== next.status) {
      const finished = next.status === "done" || next.status === "failed";
      const why = cause(row, finished);
      if (why.label) return { text: "pressed", title: next.title, note: note && `"${note}"`, label: why.label };
      if (next.status === "done") return { text: "finished", title: next.title, note, ...why };
      if (next.status === "failed") return { text: "marked failed", title: next.title, note, ...why };
      if (next.status === "skipped") return { text: "skipped", title: next.title, note, ...why };
      return { text: "reopened", title: next.title, ...why };
    }
    if (old.not_before && !next.not_before) return { text: "started now", title: next.title };
    return { text: "edited step", title: next.title };
  }
  return { text: row.comment ?? "updated steps" };
};
