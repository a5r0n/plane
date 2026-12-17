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
  /** The agent's session, on a row an agent wrote over the API. */
  session?: string;
  /** Finished by a wait step's event. */
  byWait?: boolean;
  /** Finished by its PR landing. */
  byMerge?: boolean;
};

export const parseSteps = (value?: string | null): TParsed => {
  if (!value) return null;
  try {
    return JSON.parse(value) as TParsed;
  } catch {
    return null;
  }
};

const CAUSES = ["button:", "wait:", "effect:"];

/** The session of a row an agent wrote over the API; a press, a wait or an effect names its own cause. */
const sessionOf = (row: TRow) => {
  const agent = row.provenance?.agent ?? "";
  if (row.provenance?.channel !== "api" || !agent || CAUSES.some((prefix) => agent.startsWith(prefix))) return {};
  return row.provenance.session ? { session: row.provenance.session } : {};
};

const describe = (row: TRow): TStepText => {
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
    if (old.status !== next.status) {
      const note = next.note || undefined;
      const agent = row.provenance?.agent ?? "";
      const finished = next.status === "done" || next.status === "failed";
      if (finished && agent.startsWith("button:")) {
        // a note left from before the press isn't the press's
        const said = note && note !== old.note ? `"${note}"` : undefined;
        return { text: "pressed", title: next.title, note: said, label: agent.slice("button:".length) };
      }
      const byPlane = agent === "wait:merged" ? { byMerge: true } : { byWait: true };
      const why = agent.startsWith("wait:") ? byPlane : {};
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

/** One `field: step` activity row as text: what the write did, named by step title, and what caused it. */
export const describeStepActivity = (row: TRow): TStepText => ({ ...describe(row), ...sessionOf(row) });
