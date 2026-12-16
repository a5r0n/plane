/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, inject, it } from "vitest";
import { ApiClient } from "../src/plane";

const stack = inject("stack");
const api = new ApiClient(stack.apiKey, stack.workspaceSlug);

const read = (route: string, query: Record<string, string>) =>
  api.call<{ total_count: number; results: unknown[] }>("GET", `knowledge/${route}/?${new URLSearchParams(query)}`);

describe("knowledge reads on the v1 API", () => {
  it("answers when nothing is stored", async () => {
    expect(await read("entries", { search: "anything" })).toMatchObject({ total_count: 0, results: [] });
    expect(await read("entries", { watches: "repo:api:src/app.py" })).toMatchObject({ total_count: 0, results: [] });
    await expect(read("docs", { address: "charter" })).rejects.toThrow(/404 .*Doc not found/);
    await expect(read("entries", { address: "charter#R1" })).rejects.toThrow(/404 .*Entry not found/);
  });

  it("says what is wrong with an address", async () => {
    await expect(read("docs", { address: "charter/R1" })).rejects.toThrow(/400 .*not a knowledge address/);
    await expect(read("docs", { address: "charter#R1" })).rejects.toThrow(/400 .*is an entry/);
  });
});
