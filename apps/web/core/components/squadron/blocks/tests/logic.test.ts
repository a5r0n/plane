/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it, vi } from "vitest";
import { blockActions } from "../actions";
import { endLabel, errorText, isBlockActivity } from "../helpers";
import { BlocksStore } from "../store";
import { BUILD, ITEM, RELEASE, row, wholeRow } from "./fixtures";

vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { ERROR: "error" }, setToast: vi.fn() }));

describe("BlocksStore.take", () => {
  it("keeps step blocks apart and hands upstream the whole-item rows without the step keys", () => {
    const store = new BlocksStore();
    const held = row({ relation_type: "blocking", step: RELEASE, related_step: BUILD });
    const rest = store.take("i1", {
      blocked_by: [wholeRow(), row(), row({ related_step: null })],
      blocking: [held],
      relates_to: [{ id: "i4" }],
    });
    expect(rest).toEqual({
      blocked_by: [{ ...ITEM, id: "i3", relation_type: "blocked_by" }],
      blocking: [],
      relates_to: [{ id: "i4" }],
    });
    expect(store.rows("i1", "blocked_by")).toEqual([row(), row({ related_step: null })]);
    expect(store.rows("i1", "blocking")).toEqual([held]);
    expect(store.count("i1")).toBe(3);
  });

  it("replaces an item's rows on the next fetch, so a removed block goes away", () => {
    const store = new BlocksStore();
    store.take("i1", { blocked_by: [row()], blocking: [] });
    store.take("i1", { blocked_by: [], blocking: [] });
    expect(store.count("i1")).toBe(0);
    expect(store.rows("other", "blocking")).toEqual([]);
  });
});

describe("blockActions", () => {
  const ref = { slug: "ws", projectId: "p1", issueId: "i1" };
  const api = () => ({ create: vi.fn().mockResolvedValue([]), remove: vi.fn().mockResolvedValue(undefined) });

  it("waits on a step, or on the whole item when no step is picked", async () => {
    const a = api();
    const refresh = vi.fn();
    const actions = blockActions(a, refresh);
    await actions.waitOn(ref, "s1", "i2", "s9");
    await actions.waitOn(ref, "s1", "i2", null);
    expect(a.create.mock.calls).toEqual([
      ["ws", "p1", "i1", "i2", { step: "s1", related_step: "s9" }],
      ["ws", "p1", "i1", "i2", { step: "s1" }],
    ]);
    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(2));
  });

  it("removes exactly the row's ends, null for a whole-item end", async () => {
    const a = api();
    const actions = blockActions(a, vi.fn());
    await actions.remove(ref, row({ related_step: null }));
    await actions.remove(ref, row({ relation_type: "blocking", step: null, related_step: BUILD }));
    expect(a.remove.mock.calls).toEqual([
      ["ws", "p1", "i1", "i2", { step: "s1", related_step: null }],
      ["ws", "p1", "i1", "i2", { step: null, related_step: "s1" }],
    ]);
  });

  it("passes a refused write's error on and doesn't refresh", async () => {
    const a = api();
    a.create.mockRejectedValue({ error: "That block would make a loop: KEY-1 › Build" });
    const refresh = vi.fn();
    await expect(blockActions(a, refresh).waitOn(ref, "s1", "i2", null)).rejects.toEqual({
      error: "That block would make a loop: KEY-1 › Build",
    });
    expect(refresh).not.toHaveBeenCalled();
  });
});

describe("helpers", () => {
  it("labels an end by its step, or the item alone", () => {
    expect(endLabel("KEY-2", RELEASE)).toBe("KEY-2 › Release");
    expect(endLabel("KEY-2", null)).toBe("KEY-2");
  });

  it("reads the API's message, else a generic one", () => {
    expect(errorText({ error: "Step Build is already done" })).toBe("Step Build is already done");
    expect(errorText({ detail: "Not found." })).toBe("Not found.");
    expect(errorText(undefined)).toMatch(/went wrong/);
  });

  it("tells a block's rows from upstream's whole-item relation rows", () => {
    const blocks = [
      "added a block: KEY-1 › Build waits on KEY-2 › Release",
      "removed a block: KEY-1 › Build waits on KEY-2",
      "removed a closed block with its step: KEY-1 › Build waits on KEY-2 › Release",
      "block closed: KEY-2 › Release is done",
      "set Blocked: KEY-1 › Build waits on KEY-2 › Release",
      "set In Progress: no open block holds it",
    ];
    for (const comment of blocks) {
      expect(isBlockActivity({ field: "blocked_by", comment })).toBe(true);
      expect(isBlockActivity({ field: "blocking", comment })).toBe(true);
    }
    expect(isBlockActivity({ field: "blocked_by", comment: "added blocked_by relation" })).toBe(false);
    expect(isBlockActivity({ field: "blocking", comment: "deleted blocking relation" })).toBe(false);
    expect(isBlockActivity({ field: "state", comment: "set Blocked: x" })).toBe(false);
    expect(isBlockActivity(undefined)).toBe(false);
  });
});
