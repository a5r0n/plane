/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TOperation } from "./types";

/** `retire` shows struck through and `status` as one line from the old status to the new one. */
export type TChange = {
  label: string;
  address?: string;
  before: string | null;
  after: string | null;
  shape?: "retire" | "status";
  /** The values are an entry's text or reason. */
  words?: boolean;
};

const named = (value: string) => value.replaceAll("_", " ");

/** A stored value as text; null for what isn't set. */
const show = (value: unknown): string | null => {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (Array.isArray(value)) return value.map(show).filter(Boolean).join(", ") || null;
  if (typeof value === "object") {
    const link = value as { repo?: string; folder?: string };
    if (link.repo) return link.folder ? `${link.repo}/${link.folder}` : link.repo;
    return Object.entries(value)
      .map(([key, inner]) => `${named(key)}: ${show(inner) ?? "none"}`)
      .join(", ");
  }
  return String(value);
};

/** The policy as one line per value, so only the lines that differ are shown. */
const flatten = (value: unknown, at = ""): Record<string, string | null> => {
  if (Array.isArray(value) && value.every((one) => typeof one === "object" && one?.id))
    return Object.assign({}, ...value.map(({ id, ...rest }) => flatten(rest, `${at} › ${id}`)));
  if (value && typeof value === "object" && !Array.isArray(value))
    return Object.assign({}, ...Object.entries(value).map(([key, one]) => flatten(one, at ? `${at} › ${key}` : key)));
  return { [named(at)]: show(value) };
};

const ENTRY_OPS = new Set(["add", "edit", "supersede", "retire"]);
const FIRST = ["body", "reason"];
const isWords = (name: string) => FIRST.includes(name) || undefined;

type TState = Record<string, unknown>;

/** What an operation changes, as before and after. `doc` is the revision's address. */
export const changesOf = ({ op, before, touches: _touches, ...fields }: TOperation, doc: string): TChange[] => {
  if (op === "levels") {
    const old = flatten(before?.policy ?? {});
    const now = flatten(fields.policy);
    return [...new Set([...Object.keys(old), ...Object.keys(now)])]
      .filter((label) => old[label] !== now[label])
      .map((label) => ({ label, before: old[label] ?? null, after: now[label] ?? null }));
  }
  if (!ENTRY_OPS.has(op))
    return Object.entries(fields).map(([name, value]): TChange => {
      if ((op === "doc" || op === "feature") && name === "status")
        return { label: `${named(op)}: status`, before: show(before?.status), after: show(value), shape: "status" };
      // add_projects changes `projects`; a spec's add and remove change its `changes`
      const held = op === "changes" ? "changes" : name.replace(/^(add|remove)_/, "");
      return { label: `${named(op)}: ${named(name)}`, before: show(before?.[held]), after: show(value) };
    });

  const states = Object.entries((before ?? {}) as Record<string, TState>);
  if (op === "retire")
    return states.map(([key, state]) => ({
      label: "Retire",
      address: `${doc}#${key}`,
      before: show(state.body),
      after: null,
      shape: "retire" as const,
    }));

  const { key: _key, keys: _keys, kind, section, ...values } = fields;
  const names = [
    ...FIRST.filter((name) => name in values),
    ...Object.keys(values).filter((name) => !FIRST.includes(name)),
  ];
  if (op === "add")
    return names.map((name, index) => ({
      label: index ? named(name) : `New ${named(String(kind))} in ${String(section)}`,
      before: null,
      after: show(values[name]),
      words: isWords(name),
    }));

  const extra = { ...(kind === undefined ? {} : { kind }), ...(section === undefined ? {} : { section }) };
  if (op === "edit") {
    const [[key, state] = ["", {} as TState]] = states;
    return Object.entries({ ...values, ...extra }).map(([name, value]) => ({
      label: `Edit ${named(name)}`,
      address: `${doc}#${key}`,
      before: show(state[name]),
      after: show(value),
      words: isWords(name),
    }));
  }
  // supersede: each replaced entry as it reads, then the one that replaces them
  const [[, first] = ["", {} as TState]] = states;
  const replaced = states.map(([key, state], index) => ({
    label: "Replace",
    address: `${doc}#${key}`,
    before: show(state.body),
    after: index === states.length - 1 ? show(values.body) : null,
    words: true,
  }));
  const { body: _body, ...others } = values;
  const rest = Object.entries({ ...others, ...extra })
    .filter(([name, value]) => show(value) !== show(first[name]))
    .map(([name, value]) => ({
      label: named(name),
      before: show(first[name]),
      after: show(value),
      words: isWords(name),
    }));
  return [...replaced, ...rest];
};
