/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { changesOf } from "../changes";
import { add } from "./fixtures";

const was = { body: "Old.", reason: "Once.", section: "Rules", kind: "rule", floor: false };

const policy = (level: number) => ({
  knowledge: [
    { id: "note", level },
    { id: "free", level: 0 },
  ],
  reviewers: [],
});

describe("changesOf", () => {
  it("shows a new entry against nothing, its words first", () => {
    expect(changesOf({ ...add("New."), floor: true, reason: "Why." }, "charter")).toEqual([
      { label: "New rule in Rules", before: null, after: "New.", words: true },
      { label: "reason", before: null, after: "Why.", words: true },
      { label: "floor", before: null, after: "yes" },
    ]);
  });

  it("shows each edited field against what it was", () => {
    const op = { op: "edit", key: "R1", reason: "Now.", before: { R1: was }, touches: ["R1"] };
    expect(changesOf(op, "charter")).toEqual([
      { label: "Edit reason", address: "charter#R1", before: "Once.", after: "Now.", words: true },
    ]);
  });

  it("shows every replaced entry, the new words, and only the fields that changed", () => {
    const before = { R1: was, R2: { ...was, body: "Older." } };
    const op = { op: "supersede", keys: ["R1", "R2"], body: "One.", reason: "Once.", floor: true, before, touches: [] };
    expect(changesOf(op, "charter")).toEqual([
      { label: "Replace", address: "charter#R1", before: "Old.", after: null, words: true },
      { label: "Replace", address: "charter#R2", before: "Older.", after: "One.", words: true },
      { label: "floor", before: "no", after: "yes" },
    ]);
  });

  it("shows what a retirement takes away", () => {
    const op = { op: "retire", key: "R1", before: { R1: was }, touches: ["R1"] };
    expect(changesOf(op, "charter")).toEqual([
      { label: "Retire", address: "charter#R1", before: "Old.", after: null, shape: "retire" },
    ]);
  });

  it("shows a status change as one line from the old status to the new one", () => {
    const op = { op: "feature", status: "live", before: { status: "planned" }, touches: [] };
    expect(changesOf(op, "feature:EP/steps")).toEqual([
      { label: "feature: status", before: "planned", after: "live", shape: "status" },
    ]);
    const settle = { op: "doc", status: "settled", before: { status: "drafting", summary: "" }, touches: [] };
    expect(changesOf(settle, "EP-1/design")[0]).toMatchObject({
      before: "drafting",
      after: "settled",
      shape: "status",
    });
  });

  it("shows a record's fields, its added projects against those it has", () => {
    const op = {
      op: "repo",
      kind: "system",
      add_projects: ["OT"],
      before: { kind: "code", projects: ["EP"] },
      touches: [],
    };
    expect(changesOf(op, "repo:db/profile")).toEqual([
      { label: "repo: kind", before: "code", after: "system" },
      { label: "repo: add projects", before: "EP", after: "OT" },
    ]);
    expect(changesOf({ ...op, before: null }, "repo:db/profile")[0].before).toBeNull();
  });

  it("shows only the policy lines that differ", () => {
    const op = { op: "levels", policy: policy(2), before: { policy: policy(1) }, touches: [] };
    expect(changesOf(op, "levels")).toEqual([{ label: "knowledge › note › level", before: "1", after: "2" }]);
  });
});
