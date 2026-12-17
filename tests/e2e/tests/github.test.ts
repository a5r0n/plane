/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createHmac } from "node:crypto";
import { describe, expect, inject, it, vi } from "vitest";
import { REPO } from "../src/global-setup";
import { API_URL, ApiClient } from "../src/plane";

// The stack sets this secret; its one celery worker runs only GitHub deliveries.
const SECRET = "e2e-github-secret";
const sign = (body: string, secret = SECRET) => "sha256=" + createHmac("sha256", secret).update(body).digest("hex");

async function post(event: string, body: string, signature?: string) {
  const headers: Record<string, string> = {
    "content-type": "application/json",
    "X-GitHub-Event": event,
    "X-GitHub-Delivery": crypto.randomUUID(),
  };
  if (signature !== undefined) headers["X-Hub-Signature-256"] = signature;
  return fetch(new URL("/api/github/webhook/", API_URL), { method: "POST", headers, body });
}

describe("the GitHub webhook endpoint", () => {
  const body = JSON.stringify({ action: "closed", repository: { full_name: "e2e/none" } });

  it("refuses a missing or wrong signature with 401", async () => {
    expect((await post("pull_request", body)).status).toBe(401);
    expect((await post("pull_request", body, sign(body, "wrong"))).status).toBe(401);
  });

  it("answers a signed ping with 200", async () => {
    const ping = JSON.stringify({ zen: "e2e" });
    expect((await post("ping", ping, sign(ping))).status).toBe(200);
  });

  it("queues a signed event with 202", async () => {
    expect((await post("pull_request", body, sign(body))).status).toBe(202);
  });
});

describe("a step that ends when its PR is merged", () => {
  const stack = inject("stack");
  const api = new ApiClient(stack.apiKey, stack.workspaceSlug);
  const items = `projects/${stack.projectId}/work-items/`;
  type Step = { id: string; title: string; status: string; note: string; actor: string | null };

  it("finishes the current step on the merge, not on an approval or a merge into another branch", async () => {
    const number = Date.now(); // a rerun's PR is another one
    const { id } = await api.call<{ id: string }>("POST", items, { name: "Merge E2E" });
    await api.call("POST", `${items}${id}/links/`, { url: `https://github.com/${REPO}/pull/${number}` });
    await api.call("POST", `${items}${id}/steps/set-path/`, {
      steps: [
        { title: "merge", actor: stack.userId, detail: `ends: merged pr=${number}\non done: assign=next` },
        { title: "deploy", actor: stack.userId },
      ],
    });

    const pr = { number, head: { sha: "a".repeat(40) }, draft: false };
    const send = async (event: string, payload: object) => {
      const sent = JSON.stringify({ repository: { full_name: REPO, default_branch: "main" }, ...payload });
      expect((await post(event, sent, sign(sent))).status).toBe(202);
    };
    const merged = (base: string, sha: string) =>
      send("pull_request", {
        action: "closed",
        pull_request: { ...pr, merged: true, merge_commit_sha: sha, base: { ref: base } },
      });
    const approved = { state: "approved", user: { login: "e2e" } };
    await send("pull_request_review", { action: "submitted", pull_request: pr, review: approved });
    await merged("stacked", "b".repeat(40));
    await merged("main", "c".repeat(40));

    // the worker takes them in order, so the note says which one finished the step
    const read = () => api.call<Step[]>("GET", `${items}${id}/steps/`);
    await vi.waitFor(async () => expect((await read())[0].status).toBe("done"), { timeout: 30_000, interval: 250 });
    const [merge, deploy] = await read();
    expect(merge.note).toBe(`PR https://github.com/${REPO}/pull/${number} merged as ccccccc`);
    expect([merge.actor, deploy.status]).toEqual([stack.userId, "pending"]);
    const item = await api.call<{ assignees: string[] }>("GET", `${items}${id}/`);
    expect(item.assignees).toEqual([stack.userId]);
  });
});
