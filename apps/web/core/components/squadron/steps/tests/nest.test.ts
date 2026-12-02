/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { nestEffects } from "../nest";
import type { TNestRow } from "../nest";

const step = (id: string, at: string, from: string, to: string, agent: string | null = null): TNestRow => ({
  id,
  field: "step",
  created_at: at,
  old_value: JSON.stringify({ id: "s1", title: "Build", status: from }),
  new_value: JSON.stringify({ id: "s1", title: "Build", status: to }),
  provenance: { channel: "app", session: null, agent },
});
const effect = (id: string, at: string, cause: string): TNestRow => ({
  id,
  field: "state",
  created_at: at,
  provenance: { channel: "app", session: null, agent: `effect:${cause}` },
});

describe("nestEffects", () => {
  it("puts effects under the step that finished before them, in either order", () => {
    const rows = [step("a", "T1", "pending", "done"), effect("e1", "T2", "app"), effect("e2", "T2", "app")];
    const want = { children: { a: ["e1", "e2"] }, nested: new Set(["e1", "e2"]) };
    expect(nestEffects(rows)).toEqual(want);
    expect(nestEffects([rows[2], rows[1], rows[0]]).children).toEqual({ a: ["e2", "e1"] });
  });

  it("nests on an equal timestamp", () => {
    expect(nestEffects([step("a", "T1", "pending", "done"), effect("e", "T1", "app")]).children).toEqual({ a: ["e"] });
    expect(nestEffects([effect("e", "T1", "app"), step("a", "T1", "pending", "done")]).children).toEqual({ a: ["e"] });
  });

  it("prefers the step whose cause matches the effect", () => {
    const rows = [
      step("press", "T1", "pending", "done", "button:Approve"),
      step("plain", "T2", "pending", "done"),
      effect("e", "T3", "button:Approve"),
    ];
    expect(nestEffects(rows).children).toEqual({ press: ["e"] });
  });

  it("leaves a block's rows top-level, since another item's change caused them", () => {
    const rows = [step("a", "T1", "pending", "done"), effect("closed", "T2", "blocks"), effect("e", "T2", "app")];
    expect(nestEffects(rows)).toEqual({ children: { a: ["e"] }, nested: new Set(["e"]) });
  });

  it("leaves an effect with no earlier finish, or after only a reopen, top-level", () => {
    expect(nestEffects([effect("e", "T1", "app"), step("a", "T2", "pending", "done")]).nested.size).toBe(0);
    expect(nestEffects([step("r", "T1", "done", "pending"), effect("e", "T2", "app")]).nested.size).toBe(0);
  });

  it("ignores rows without provenance", () => {
    const plain = { id: "x", field: "state", created_at: "T2" };
    expect(nestEffects([step("a", "T1", "pending", "done"), plain]).nested.size).toBe(0);
  });
});
