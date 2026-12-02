/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { row } from "./fixtures";

const m = vi.hoisted(() => ({ post: vi.fn(), fetchIssue: vi.fn(), fetchSteps: vi.fn() }));

vi.mock("@/services/api.service", () => ({
  APIService: class {
    post = m.post;
  },
}));
vi.mock("@/lib/store-context", () => ({ rootStore: { issue: { issueDetail: { fetchIssue: m.fetchIssue } } } }));
vi.mock("../../steps/use-steps", () => ({ useSteps: () => ({ fetch: m.fetchSteps }) }));

const { BlocksService } = await import("../service");
const { useBlocks } = await import("../use-blocks");

const BASE = "/api/workspaces/ws/projects/p1/issues/i1";
const ref = { slug: "ws", projectId: "p1", issueId: "i1" };

beforeEach(() => {
  m.post.mockReset().mockResolvedValue({ data: [] });
  m.fetchIssue.mockReset().mockResolvedValue(undefined);
  m.fetchSteps.mockReset().mockResolvedValue(undefined);
});

describe("BlocksService", () => {
  it("creates a block through the relation route with its ends", async () => {
    await new BlocksService().create("ws", "p1", "i1", "i2", { step: "s1", related_step: "s9" });
    expect(m.post).toHaveBeenCalledWith(`${BASE}/issue-relation/`, {
      relation_type: "blocked_by",
      issues: ["i2"],
      step: "s1",
      related_step: "s9",
    });
  });

  it("removes one block by its exact ends, nulls included", async () => {
    await new BlocksService().remove("ws", "p1", "i1", "i2", { step: "s1", related_step: null });
    expect(m.post).toHaveBeenCalledWith(`${BASE}/remove-relation/`, {
      related_issue: "i2",
      step: "s1",
      related_step: null,
    });
  });

  it("rejects with the API's body", async () => {
    const body = { error: "this would make a loop, each waiting on the next: KEY-1 › Build → KEY-2 → KEY-1 › Build" };
    m.post.mockRejectedValue({ response: { data: body } });
    await expect(new BlocksService().create("ws", "p1", "i1", "i2", { step: "s1" })).rejects.toEqual(body);
  });
});

describe("useBlocks", () => {
  it("refetches the item and its steps after a block is added or removed", async () => {
    await useBlocks().waitOn(ref, "s1", "i2", null);
    await vi.waitFor(() => expect(m.fetchSteps).toHaveBeenCalledTimes(1));
    expect(m.fetchIssue).toHaveBeenCalledWith("ws", "p1", "i1");
    expect(m.fetchSteps).toHaveBeenCalledWith(ref);
    await useBlocks().remove(ref, row());
    await vi.waitFor(() => expect(m.fetchIssue).toHaveBeenCalledTimes(2));
    expect(m.fetchSteps).toHaveBeenCalledTimes(2);
  });
});
