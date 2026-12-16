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

const LEVELS = {
  free: 0,
  note: 0,
  tighten: 0,
  item_change: 1,
  planned: 1,
  challenge: 1,
  charter: 2,
  override: 2,
  rule: 2,
  unconfirmed: 2,
  confirmed: 2,
  feature_status: 2,
  retire: 2,
  record: 2,
  policy: 2,
};

type Revision = { id: string; status: string; waits_on: string | null };

describe("a knowledge revision", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  const revisions = "knowledge/revisions/";
  const body = "Every change says why.";

  it("waits for the owner, then applies and shows in the feed", async () => {
    const since = new Date(Date.now() - 60_000).toISOString();
    const proposed = await agent.call<Revision>("POST", revisions, {
      address: "charter",
      reason: "Reviews keep asking for it.",
      operations: [{ op: "add", kind: "rule", section: "Rules", body, reason: "Reviewers need it." }],
    });
    expect(proposed).toMatchObject({ status: "proposed", waits_on: "owner" });
    const decide = `${revisions}${proposed.id}/decide/`;
    await expect(agent.call("POST", decide, { decision: "accept" })).rejects.toThrow(/403 /);
    await expect(read("docs", { address: "charter" })).rejects.toThrow(/404 /);

    expect(await api.call<Revision>("POST", decide, { decision: "accept" })).toMatchObject({ status: "applied" });
    expect(await agent.call("GET", "knowledge/entries/?address=charter%23R1")).toMatchObject({ body });
    const query = new URLSearchParams({ since, field: "knowledge" });
    const feed = await agent.call<{ results: { new_identifier: string; project: string }[] }>(
      "GET",
      `activities/?${query}`
    );
    expect(feed.results).toMatchObject([{ new_identifier: proposed.id, project: stack.projectId }]);
  });

  it("applies at once when it quotes the owner's comment", async () => {
    const items = `projects/${stack.projectId}/work-items/`;
    const item = await api.call<{ id: string }>("POST", items, { name: "Knowledge" });
    const said = await api.call<{ id: string }>("POST", `${items}${item.id}/comments/`, {
      comment_html: "<p>Never deploy on a Friday.</p>",
    });
    const propose = (quote: string) =>
      agent.call<Revision>("POST", revisions, {
        address: "project:E2E/profile",
        reason: "The owner said so.",
        operations: [{ op: "add", kind: "fact", section: "Board rules", body: "No Friday deploys." }],
        cause: { comment: said.id, quote },
      });
    await expect(propose("Always deploy on Friday")).rejects.toThrow(/400 .*doesn't hold those words/);
    expect(await propose("Never deploy on a Friday.")).toMatchObject({ status: "applied", waits_on: null });
  });

  it("applies an agent's fact at once, and holds its change to the levels policy", async () => {
    const propose = (address: string, operation: object) =>
      agent.call<Revision>("POST", revisions, { address, reason: "It's so.", operations: [operation] });
    const fact = { op: "add", kind: "fact", section: "Labels and states", body: "Five states." };
    expect(await propose("project:E2E/profile", fact)).toMatchObject({ status: "applied", level: 0 });

    const rule = (id: string, more = {}) => ({ id, text: id, enforced_by: "agent", ...more });
    const policy = {
      merge: ["production", "safety_checks", "not_approved", "owner_merges"].map((id) => rule(id)),
      l0: { repos: ["docs"], paths: ["docs/"], max_lines: 99, rules: [] },
      reviewers: [],
      knowledge: Object.entries(LEVELS).map(([id, level]) => rule(id, { level })),
    };
    const proposed = await propose("levels", { op: "levels", policy });
    expect(proposed).toMatchObject({ status: "proposed", waits_on: "owner" });
    const decide = `${revisions}${proposed.id}/decide/`;
    await expect(agent.call("POST", decide, { decision: "accept" })).rejects.toThrow(/403 /);
    await expect(agent.call("GET", "knowledge/levels/")).rejects.toThrow(/404 /);
    expect(await api.call<Revision>("POST", decide, { decision: "accept" })).toMatchObject({ status: "applied" });
    expect(await agent.call("GET", "knowledge/levels/")).toMatchObject({ policy });
  });
});

describe("a work item's spec", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  type Spec = { address: string; status: string; entries: { body: string }[] };

  it("is there with the item, and shows what is written in it", async () => {
    const items = `projects/${stack.projectId}/work-items/`;
    const item = await api.call<{ id: string; sequence_id: number }>("POST", items, { name: "Specified" });
    const address = `E2E-${item.sequence_id}/spec`;
    const spec = async () => (await agent.call<{ spec: Spec }>("GET", `${items}${item.id}/?fields=spec`)).spec;
    expect(await spec()).toMatchObject({ address, status: "draft", baseline: null, entries: [] });

    const body = "The quokka report opens in a second.";
    const proposed = await agent.call<Revision>("POST", "knowledge/revisions/", {
      address,
      reason: "Asked for.",
      operations: [{ op: "add", kind: "done", section: "Done", body }],
    });
    expect(proposed).toMatchObject({ status: "applied" });
    expect(await spec()).toMatchObject({ entries: [{ body }] });
    const found = await agent.call<{ issues: object[] }>("GET", "work-items/search/?search=quokka");
    expect(found.issues).toMatchObject([{ id: item.id, matched: "spec" }]);
    expect(await agent.call("GET", `${items}${item.id}/`)).not.toHaveProperty("spec");
  });
});

describe("confirming knowledge", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  const entries = ["One.", "Two.", "Three."];

  it("takes the owner's Approve on a step listing the entries, not an agent's", async () => {
    const proposed = await agent.call<{ status: string; operations: { touches: string[] }[] }>(
      "POST",
      "knowledge/revisions/",
      {
        address: "project:E2E/profile",
        reason: "Read in the handbook.",
        operations: entries.map((body) => ({ op: "add", kind: "fact", section: "Labels and states", body })),
      }
    );
    expect(proposed.status).toBe("applied");
    const addresses = proposed.operations.map((operation) => `project:E2E/profile#${operation.touches[0]}`);
    expect(addresses).toHaveLength(3);
    const confirmed = () =>
      Promise.all(
        addresses.map(async (address) => {
          const query = new URLSearchParams({ address });
          return (await agent.call<{ confirmed: boolean }>("GET", `knowledge/entries/?${query}`)).confirmed;
        })
      );
    expect(await confirmed()).toEqual([false, false, false]);

    const items = `projects/${stack.projectId}/work-items/`;
    const item = await agent.call<{ id: string }>("POST", items, { name: "Re-confirm" });
    const steps = `${items}${item.id}/steps/`;
    const detail = `Still true?\n${addresses.map((address) => `- ${address}`).join("\n")}\nactions: Approve=done`;
    const approve = async (caller: ApiClient, note: string) => {
      const step = await agent.call<{ id: string }>("POST", steps, { title: "Confirm", detail });
      const press = { action: "Approve", note };
      expect(await caller.call("PATCH", `${steps}${step.id}/`, press)).toMatchObject({ status: "done" });
      return step.id;
    };
    const cited = await approve(agent, `I read ${addresses[0]}.`);
    expect(await confirmed()).toEqual([false, false, false]);
    const address = { address: addresses[0] };
    await expect(agent.call("POST", "knowledge/confirm/", address)).rejects.toThrow(/403 /);
    await expect(agent.call("POST", "knowledge/unconfirm/", address)).rejects.toThrow(/403 /);
    await approve(api, "Yes.");
    expect(await confirmed()).toEqual([true, true, true]);

    const query = new URLSearchParams(address);
    expect(await agent.call("GET", `knowledge/cited-by/?${query}`)).toMatchObject({ results: [{ step: cited }] });
  });
});
