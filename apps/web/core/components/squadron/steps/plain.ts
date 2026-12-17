/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TStep, TStepAction, TStepEffect } from "./types";

// Lines Plane or the agents act on, as the server reads them; "on main: ..." or "Wait: for Dana" is prose.
const MACHINE_LINES = [
  /^[ \t]*on[ \t]+(done|failed)[ \t]*:/,
  /^[ \t]*actions[ \t]*:/,
  /^[ \t]*kind:[ \t]*[\w-]+[ \t]*$/i,
  /^[ \t]*wait:[ \t]*[\w-]+([ \t]+[\w-]+=\S+)*[ \t]*$/,
  /^[ \t]*wait:[ \t]*(ci|children|foldback)([ \t]+[\w-]+=\S+)*[ \t]*$/i,
  /^[ \t]*ends:[ \t]*[\w-]+([ \t]+[\w-]+=\S+)*[ \t]*$/,
  /^[ \t]*ends:[ \t]*merged([ \t]+[\w-]+=\S+)*[ \t]*$/i,
];
const WAIT = /^[ \t]*(?:wait|ends):[ \t]*([\w-]+)((?:[ \t]+[\w-]+=\S+)*)[ \t]*$/i;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const isMachine = (line: string) => MACHINE_LINES.some((pattern) => pattern.test(line));

/** A step detail as a person reads it: without the lines that drive Plane and the agents. */
export const plainDetail = (detail: string): string =>
  detail
    .split(/\r?\n/)
    .filter((line) => !isMachine(line))
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();

const waitLine = (detail: string): string | undefined => {
  const line = detail.split(/\r?\n/).find((text) => isMachine(text) && WAIT.test(text));
  const [, type, params] = line?.match(WAIT) ?? [];
  if (!type) return undefined;
  if (type.toLowerCase() === "children") return "Finishes by itself when everything it waits on is closed.";
  if (type.toLowerCase() === "foldback") return "Finishes by itself when nothing is left to fold back.";
  const pr = params.match(/[ \t]pr=(\S+)/)?.[1];
  if (type.toLowerCase() === "ci" && pr) return `Finishes by itself when the checks on PR ${pr} pass.`;
  if (type.toLowerCase() === "merged" && pr) return `Finishes by itself when PR ${pr} is merged.`;
  return "Finishes by itself.";
};

type TNameOf = (id: string | null) => string | undefined;

/** Who an assign effect means; next and previous pass over skipped steps, as on the server. */
const assignee = (value: string, step: TStep, steps: TStep[], nameOf: TNameOf): string | undefined => {
  if (value !== "next" && value !== "previous") return UUID.test(value) ? (nameOf(value) ?? "a teammate") : value;
  const index = steps.findIndex((other) => other.id === step.id);
  const before = steps.slice(0, Math.max(index, 0)).filter((other) => other.status !== "skipped");
  const after = steps.slice(index + 1).find((other) => other.status !== "skipped");
  const target = value === "next" ? after : before.at(-1);
  return target?.actor ? (nameOf(target.actor) ?? "a teammate") : undefined;
};

const phrase = (
  outcome: TStepAction["outcome"],
  effects: TStepEffect[],
  who: (value: string) => string | undefined
): string | undefined => {
  // effects run in order, so the last of a kind decides
  const last = Object.fromEntries(effects.map((effect) => [effect.effect, effect.value ?? undefined]));
  const { assign, state } = last;
  const name = assign && who(assign);
  const parts: string[] = [];
  const baselines = effects.filter((effect) => effect.effect === "baseline");
  if (baselines.length > 0) {
    const docs = baselines.some((effect) => effect.value === "design") ? "the spec and the design" : "the spec";
    parts.push(`records ${docs} as agreed`);
  }
  const it = baselines.length > 0 ? "the item" : "it"; // after "the spec", "it" would be the spec
  if (effects.some((effect) => effect.effect === "comment")) parts.push("posts your note");
  if (name)
    parts.push(`${outcome === "failed" ? `sends ${it} back` : `hands ${it}`} to ${name}${state ? `, ${state}` : ""}`);
  else if (state) parts.push(`sets ${it} to ${state}`);
  const end = parts.pop();
  return parts.length > 0 ? `${parts.join(", ")} and ${end}` : end;
};

/** One quiet line for a step's card: what its buttons do, or what finishes it; undefined when nothing does. */
export const effectLine = (step: TStep, steps: TStep[], nameOf: TNameOf): string | undefined => {
  const sentences = (["done", "failed"] as const).map((outcome) => {
    const does = phrase(outcome, step.effects?.[outcome] ?? [], (value) => assignee(value, step, steps, nameOf));
    if (!does) return undefined;
    const labels = (step.actions ?? []).filter((action) => action.outcome === outcome).map((action) => action.label);
    const fallback = outcome === "done" ? "Finish" : "Failed";
    if (step.actions?.length && labels.length === 0) return undefined; // no button leads there
    return `${labels.length > 0 ? labels.join(" or ") : fallback} ${does}.`;
  });
  return [waitLine(step.detail), ...sentences].filter(Boolean).join(" ") || undefined;
};
