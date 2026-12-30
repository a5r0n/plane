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

const rule = (id: string, more = {}) => ({ id, text: id, enforced_by: "agent", ...more });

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

  it("is baselined by the owner's Approve on a plan, each time", async () => {
    const items = `projects/${stack.projectId}/work-items/`;
    const item = await api.call<{ id: string; sequence_id: number }>("POST", items, { name: "Approved" });
    const steps = `${items}${item.id}/steps/`;
    type Baselined = { spec: { baseline: string | null; baselined_at: string | null } };
    const spec = async () => (await agent.call<Baselined>("GET", `${items}${item.id}/?fields=spec`)).spec;
    const revise = (operation: object) =>
      agent.call<Revision>("POST", "knowledge/revisions/", {
        address: `E2E-${item.sequence_id}/spec`,
        reason: "Asked for.",
        operations: [operation],
      });
    const approve = async () => {
      const plan = { title: "Approve plan", detail: "actions: Approve=done\non done: baseline" };
      const step = await agent.call<{ id: string }>("POST", steps, plan);
      expect(await api.call("PATCH", `${steps}${step.id}/`, { action: "Approve" })).toMatchObject({ status: "done" });
      return spec();
    };
    const kept = { op: "add", kind: "must_hold", section: "Must hold", body: "Never loses a row.", reason: "Trust." };
    const change = (body: string) => revise({ op: "supersede", keys: ["M1"], body });

    expect(await revise(kept)).toMatchObject({ status: "applied" });
    expect(await change("Never loses a column.")).toMatchObject({ status: "applied" });
    expect(await spec()).toMatchObject({ baseline: null });
    const first = await approve();
    expect(first.baseline).toBeTruthy();

    expect(await revise({ ...kept, body: "Never loses a cell." })).toMatchObject({ status: "applied" });
    const second = await approve();
    expect(second.baseline).toBeTruthy();
    expect(second.baseline).not.toBe(first.baseline);
    expect(Date.parse(second.baselined_at ?? "")).toBeGreaterThan(Date.parse(first.baselined_at ?? ""));

    // an agent's own approval leaves the baseline where the owner put it
    const own = await agent.call<{ id: string }>("POST", steps, { title: "Approve plan", detail: "on done: baseline" });
    expect(await agent.call("PATCH", `${steps}${own.id}/`, { status: "done" })).toMatchObject({ status: "done" });
    expect(await spec()).toMatchObject({ baseline: second.baseline, baselined_at: second.baselined_at });
    expect(await revise({ op: "supersede", keys: ["M2"], body: "May lose a row." })).toMatchObject({
      status: "proposed",
    });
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

const add = (kind: string, section: string, body: string, more = {}) => ({ op: "add", kind, section, body, ...more });

describe("context and readiness", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  const project = `projects/${stack.projectId}/`;
  type Row = { address: string | null; why: string; body: string; cut?: boolean; target: string; readable: boolean };
  type Context = {
    version: string;
    binding: Row[];
    available: { docs: Row[]; incidents: Row[]; sources: Row[] };
  };
  type Readiness = { ok: boolean; reasons: { code: string; address: string | null }[]; warnings: { code: string }[] };
  type Item = { id: string; sequence_id: number };

  // an owner's own proposal applies at once
  const change = async (address: string, ...operations: object[]) => {
    const made = await api.call<Revision>("POST", "knowledge/revisions/", {
      address,
      reason: "Asked for.",
      operations,
    });
    expect(made).toMatchObject({ status: "applied" });
  };
  const label = async (name: string) => (await api.call<{ id: string }>("POST", `${project}labels/`, { name })).id;
  const create = async (name: string, labels: string[] = []) => {
    const item = await api.call<Item>("POST", `${project}work-items/`, { name, labels });
    return { ...item, key: `E2E-${item.sequence_id}`, path: `${project}work-items/${item.id}/` };
  };
  const context = (query: Record<string, string>) =>
    agent.call<Context>("GET", `knowledge/context/?${new URLSearchParams(query)}`);
  const readiness = async (path: string) =>
    (await agent.call<{ readiness: Readiness }>("GET", `${path}?fields=readiness`)).readiness;
  const specify = (key: string, ...more: object[]) =>
    change(`${key}/spec`, add("goal", "Goal", "Reports open fast."), add("done", "Done", "It opens."), ...more);

  it("gives an item all that applies to it and why, and holds it for a page agents can't open", async () => {
    await change("repo:reports/profile", {
      op: "repo",
      kind: "code",
      github: "acme/reports",
      default_branch: "main",
      add_projects: ["E2E"],
    });
    await change(
      "feature:E2E/reports",
      { op: "feature", name: "Reports" },
      add("rule", "Rules and decisions", "Never block the page.", { reason: "People wait." }),
      add("incident", "Failure modes", "A report hung for an hour.")
    );
    const idea = await create("Faster reports");
    await change(`${idea.key}/design`, add("decision", "Rules and decisions", "Cache it.", { reason: "Cheapest." }));

    const item = await create("Cache the report", [await label("repo:reports")]);
    await api.call("POST", `${item.path}relations/`, { relation_type: "implements", issues: [idea.id] });
    await specify(item.key, { op: "changes", add: ["feature:E2E/reports"] });
    expect(await readiness(item.path)).toEqual({ ok: true, reasons: [], warnings: [] });

    const before = await context({ item: item.key });
    const url = "https://claude.ai/artifact/plan";
    await api.call("POST", `${item.path}links/`, { url });
    const found = await context({ item: item.key });
    expect(found.version).not.toBe(before.version);
    expect(await context({ item: item.key, fields: "version" })).toEqual({ version: found.version });
    const docs = Object.fromEntries(found.available.docs.map((doc) => [doc.address, doc.why]));
    expect(docs).toMatchObject({
      [`${item.key}/spec`]: `the spec of ${item.key}`,
      [`${idea.key}/design`]: `design on ${idea.key}, which ${item.key} implements`,
      "feature:E2E/reports": `changed by ${item.key}`,
      "repo:reports/profile": `the repo of ${item.key}`, // made with no entries
    });
    expect(found.binding.map((entry) => entry.body)).toEqual(
      expect.arrayContaining(["It opens.", "Cache it.", "Never block the page."])
    );
    expect(found.available.sources).toMatchObject([{ target: url, readable: false, why: `linked from ${item.key}` }]);
    expect(await readiness(item.path)).toMatchObject({
      ok: false,
      reasons: [{ code: "unreadable_source", address: url }],
    });
  });

  it("gives a feature's rules and incidents to work with no item", async () => {
    const found = await context({ address: "feature:E2E/reports" });
    expect(found.binding[0]).toMatchObject({ address: "feature:E2E/reports#R1", body: "Never block the page." });
    expect(found.available.incidents).toMatchObject([{ body: "A report hung for an hour." }]);
  });

  it("cuts a long text to its first line, and its address opens the rest", async () => {
    const body = `**The contract**\n\n${"Every word of it. ".repeat(100)}The end.`;
    await change("feature:E2E/reports", add("text", "Rules and decisions", body));
    const found = await context({ address: "feature:E2E/reports" });
    const row = found.binding.find((entry) => entry.body.startsWith("**The contract**"));
    expect(row).toMatchObject({ body: "**The contract**", cut: true });
    const query = new URLSearchParams({ address: row!.address! });
    expect(await agent.call("GET", `knowledge/entries/?${query}`)).toMatchObject({ body });
  });

  it("finds an ops item on a system repo ready, its agents' session link aside", async () => {
    await change("repo:cluster/profile", { op: "repo", kind: "system", add_projects: ["E2E"] });
    const item = await create("Restart the node", [await label("repo:cluster")]);
    await specify(item.key);
    await api.call("POST", `${item.path}links/`, { url: "https://claude.ai/code/session_01e2e" });
    expect(await readiness(item.path)).toMatchObject({ ok: true, reasons: [], warnings: [{ code: "no_changes" }] });
    expect((await context({ item: item.key })).available.sources).toEqual([]);
  });
});

describe("an item's foldback list", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  const project = `projects/${stack.projectId}/`;
  type Answer = { comment: string; text: string; mark: { route: string; body: object } };
  type Foldback = { empty: boolean; problem: string | null; answers: Answer[] };

  it("holds the owner's comment until a revision cites it", async () => {
    const states = await api.call<{ results: { id: string; group: string }[] }>("GET", `${project}states/`);
    // created started: the stack's worker doesn't run that task, so a move would leave no row to count from
    const state = states.results.find((one) => one.group === "started")?.id;
    const item = await api.call<{ id: string }>("POST", `${project}work-items/`, { name: "Fold back", state });
    const path = `${project}work-items/${item.id}/`;
    const foldback = async () => (await agent.call<{ foldback: Foldback }>("GET", `${path}?fields=foldback`)).foldback;
    const comment = (caller: ApiClient, text: string) =>
      caller.call<{ id: string }>("POST", `${path}comments/`, { comment_html: `<p>${text}</p>` });
    expect(await foldback()).toMatchObject({ empty: true, problem: null, answers: [] });

    const said = await comment(api, "Exports always use commas.");
    const aside = await comment(api, "Skip it this time.");
    await comment(agent, "Understood.");
    const before = await foldback();
    expect(before.empty).toBe(false);
    expect(before.answers.map((row) => row.comment)).toEqual([said.id, aside.id]);

    const revision = await agent.call<Revision>("POST", "knowledge/revisions/", {
      address: "project:E2E/profile",
      reason: "The owner said so.",
      operations: [add("fact", "Labels and states", "Exports use commas.")],
      cause: { comment: said.id, quote: "Exports always use commas." },
    });
    expect(revision).toMatchObject({ status: "applied" });
    const after = await foldback();
    expect(after.answers.map((row) => row.comment)).toEqual([aside.id]);

    const { route, body } = after.answers[0].mark;
    await agent.call("POST", `knowledge/${route}/`, body);
    expect(await foldback()).toMatchObject({ empty: true, answers: [] });
  });

  it("finishes a step that waits for it, at once or when the last one is dealt with", async () => {
    const states = await api.call<{ results: { id: string; group: string }[] }>("GET", `${project}states/`);
    const state = states.results.find((one) => one.group === "started")?.id;
    const item = await api.call<{ id: string }>("POST", `${project}work-items/`, { name: "Folded back", state });
    const path = `${project}work-items/${item.id}/`;
    type Step = { id: string; status: string };
    const wait = () => agent.call<Step>("POST", `${path}steps/`, { title: "Fold back", detail: "wait: foldback" });
    expect(await wait()).toMatchObject({ status: "done", note: "nothing left to fold back" });

    await api.call("POST", `${path}comments/`, { comment_html: "<p>Just this once.</p>" });
    const step = await wait();
    expect(step.status).toBe("pending");
    const found = await agent.call<{ foldback: Foldback }>("GET", `${path}?fields=foldback`);
    const { route, body } = found.foldback.answers[0].mark;
    await agent.call("POST", `knowledge/${route}/`, body);
    expect(await agent.call("GET", `${path}steps/${step.id}/`)).toMatchObject({ status: "done" });
  });
});

describe("two status changes that skip the owner, and a partial accept", () => {
  const agent = new ApiClient(stack.agentKey, stack.workspaceSlug);
  const project = `projects/${stack.projectId}/`;
  const revisions = "knowledge/revisions/";
  type Judged = Revision & { level: number | null; rules: string[]; operations: object[] };
  const propose = (who: ApiClient, address: string, operations: object[], more = {}) =>
    who.call<Judged>("POST", revisions, { address, reason: "It shipped.", operations, ...more });
  const create = async (name: string, more = {}) => {
    const item = await api.call<{ id: string; sequence_id: number }>("POST", `${project}work-items/`, {
      name,
      ...more,
    });
    return { ...item, key: `E2E-${item.sequence_id}` };
  };
  const policy = (extra: Record<string, number>) => ({
    merge: ["production", "safety_checks", "not_approved", "owner_merges"].map((id) => rule(id)),
    l0: { repos: ["docs"], paths: ["docs/"], max_lines: 99, rules: [] },
    reviewers: [],
    knowledge: Object.entries({ ...LEVELS, ...extra }).map(([id, level]) => rule(id, { level })),
  });

  it("keeps today's levels until the policy names the new rules, then lowers only those two", async () => {
    expect(await propose(api, "levels", [{ op: "levels", policy: policy({}) }])).toMatchObject({ status: "applied" });
    expect(await propose(api, "feature:E2E/glance", [{ op: "feature", name: "Glance" }])).toMatchObject({
      status: "applied",
    });
    const item = await create("Ships Glance");
    const forward = [{ op: "feature", status: "beta" }];
    expect(await propose(agent, "feature:E2E/glance", forward, { item: item.key })).toMatchObject({
      waits_on: "owner",
      rules: ["feature_status"],
    });

    const named = policy({ settle_done: 0, feature_forward: 1 });
    expect(await propose(api, "levels", [{ op: "levels", policy: named }])).toMatchObject({ status: "applied" });
    expect(await propose(agent, "feature:E2E/glance", forward, { item: item.key })).toMatchObject({
      waits_on: "review",
      rules: ["feature_forward"],
    });
    const back = [{ op: "feature", status: "deprecated" }];
    expect(await propose(agent, "feature:E2E/glance", back, { item: item.key })).toMatchObject({
      waits_on: "owner",
      rules: ["feature_status"],
    });

    const states = await api.call<{ results: { id: string; group: string }[] }>("GET", `${project}states/`);
    const done = states.results.find((state) => state.group === "completed")?.id;
    const idea = await create("An idea");
    expect(await propose(api, `${idea.key}/design`, [{ op: "doc", summary: "How it's built." }])).toMatchObject({
      status: "applied",
    });
    await create("Its only part", { parent: idea.id, state: done });
    expect(await propose(agent, `${idea.key}/design`, [{ op: "doc", status: "settled" }])).toMatchObject({
      status: "applied",
      level: 0,
      rules: ["note", "settle_done"],
    });
  });

  it("applies the ticked lines and sends the rest back with the note", async () => {
    const lines = ["Name the owner.", "Name the owner twice."].map((body) => ({
      op: "add",
      kind: "rule",
      section: "Rules",
      body,
      reason: "So it's clear.",
    }));
    const proposed = await propose(agent, "charter", lines);
    expect(proposed).toMatchObject({ waits_on: "owner" });
    const decide = `${revisions}${proposed.id}/decide/`;
    await expect(api.call("POST", decide, { decision: "accept", leave_out: [1] })).rejects.toThrow(/400 .*note/);
    const kept = await api.call<Judged>("POST", decide, { decision: "accept", leave_out: [1], note: "Once." });
    expect(kept).toMatchObject({ status: "applied", operations: [{ body: "Name the owner." }] });
    const back = await agent.call<{ results: (Judged & { note: string })[] }>("GET", `${revisions}?status=rejected`);
    expect(back.results.find((row) => row.note === "Once.")).toMatchObject({
      operations: [{ body: "Name the owner twice." }],
    });
  });

  it("is withdrawn only by its proposer, and one that is replaced waits again when the new one is", async () => {
    const line = [{ op: "add", kind: "rule", section: "Rules", body: "Say who asked.", reason: "To ask back." }];
    const first = await propose(agent, "charter", line);
    const second = await propose(agent, "charter", line, { replaces: first.id });
    const waits = async () => {
      const { results } = await api.call<{ results: Judged[] }>("GET", `${revisions}?status=proposed&address=charter`);
      return results.map((row) => row.id).filter((id) => id === first.id || id === second.id);
    };
    expect(await waits()).toEqual([second.id]);
    const decide = (id: string) => `${revisions}${id}/decide/`;
    await expect(api.call("POST", decide(first.id), { decision: "accept" })).rejects.toThrow(/409 .*replaced/);
    await expect(api.call("POST", decide(second.id), { decision: "withdraw" })).rejects.toThrow(/403 .*proposed/);

    const withdraw = { decision: "withdraw", note: "By mistake." };
    expect(await agent.call("POST", decide(second.id), withdraw)).toMatchObject({ status: "withdrawn" });
    expect(await waits()).toEqual([first.id]);
    await agent.call("POST", decide(first.id), withdraw);
    expect(await waits()).toEqual([]);
    const { results } = await api.call<{ results: Judged[] }>("GET", `${revisions}?status=withdrawn`);
    expect(results.map((row) => row.id)).toEqual([second.id, first.id]);
  });
});
