/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeAll, describe, expect, inject, it } from "vitest";
import { API_URL, ApiClient } from "../src/plane";

const stack = inject("stack");
const api = new ApiClient(stack.apiKey, stack.workspaceSlug);
const items = `projects/${stack.projectId}/work-items/`;

type Step = { id: string; title: string; status: string; note: string; actor: string | null };
type Item = { id: string; steps: Step[]; current_step: Step | null };
type Activity = { field: string | null; verb: string; new_value: string | null };

describe("work item steps on the v1 API", () => {
  let itemId: string;
  const steps = (tail = "") => `${items}${itemId}/steps/${tail}`;
  const read = () => api.call<Item>("GET", `${items}${itemId}/?fields=steps,current_step`);

  beforeAll(async () => {
    itemId = (await api.call<{ id: string }>("POST", items, { name: "Steps E2E" })).id;
  });

  it("sets the path, finishes a step and reorders, with the current step following", async () => {
    const path = await api.call<Step[]>("POST", steps("set-path/"), {
      steps: [{ title: "build", actor: stack.userId }, { title: "test" }, { title: "ship" }],
    });
    expect(path.map((step) => step.title)).toEqual(["build", "test", "ship"]);
    expect((await read()).current_step?.title).toBe("build");

    const [build, test, ship] = path;
    const done = await api.call<Step>("PATCH", steps(`${build.id}/`), { status: "done", note: "green" });
    expect([done.status, done.note]).toEqual(["done", "green"]);
    expect((await read()).current_step?.title).toBe("test");

    await api.call<Step[]>("POST", steps("reorder/"), { step_ids: [build.id, ship.id, test.id] });
    const item = await read();
    expect(item.steps.map((step) => step.title)).toEqual(["build", "ship", "test"]);
    expect(item.current_step?.title).toBe("ship");
  });

  it("records each write as one step row in the item's activity", async () => {
    const { results } = await api.call<{ results: Activity[] }>("GET", `${items}${itemId}/activities/?per_page=100`);
    const rows = results.filter((row) => row.field === "step");
    expect(rows.map((row) => row.verb)).toEqual(["updated", "updated", "updated"]);
    const finished = JSON.parse(rows[1].new_value ?? "{}") as Step;
    expect([finished.title, finished.status]).toEqual(["build", "done"]);
  });

  it("finds the item by its current step's actor with PQL", async () => {
    const other = (await api.call<{ id: string }>("POST", items, { name: "Steps E2E queue" })).id;
    await api.call<Step>("POST", `${items}${other}/steps/`, { title: "review", actor: stack.userId });
    const pql = encodeURIComponent('stepActor = currentUser() AND title ~ "steps e2e"');
    const { results } = await api.call<{ results: { id: string }[] }>("GET", `${items}?pql=${pql}`);
    expect(results.map((item) => item.id)).toEqual([other]);
  });
});

/** The web app's calls: the signed-in session, with Django's CSRF header. */
const session = async <T>(method: string, path: string, body?: unknown): Promise<T> => {
  const csrf = /csrftoken=([^;]+)/.exec(stack.cookie)?.[1] ?? "";
  const response = await fetch(new URL(`/api/workspaces/${stack.workspaceSlug}/${path}`, API_URL), {
    method,
    headers: { cookie: stack.cookie, "x-csrftoken": csrf, referer: API_URL, "content-type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) throw new Error(`${method} ${path}: ${response.status} ${await response.text()}`);
  return (response.status === 204 ? undefined : await response.json()) as T;
};

type Summary = { done: number; total: number; current: { title: string; status: string } | null } | null;
type Row = { id: string; step_summary?: Summary };

describe("work item steps on the web app's session routes", () => {
  it("adds, fails, retries and finishes steps, and list rows carry the summary", async () => {
    const itemId = (await api.call<{ id: string }>("POST", items, { name: "Steps E2E web" })).id;
    const steps = (tail = "") => `projects/${stack.projectId}/issues/${itemId}/steps/${tail}`;
    const summary = async () => {
      const body = await session<{ results: Row[] | Record<string, { results: Row[] }> }>(
        "GET",
        `projects/${stack.projectId}/issues/?per_page=100`
      );
      const rows = Array.isArray(body.results) ? body.results : Object.values(body.results).flatMap((g) => g.results);
      return rows.find((row) => row.id === itemId)?.step_summary;
    };

    expect(await summary()).toBeNull();
    const ship = await session<Step>("POST", steps(), { title: "ship" });
    const build = await session<Step>("POST", steps(), { title: "build", position: 0 });
    expect((await session<Step[]>("GET", steps())).map((step) => step.title)).toEqual(["build", "ship"]);

    await session<Step>("PATCH", steps(`${build.id}/`), { status: "failed", note: "red" });
    expect((await summary())?.current).toMatchObject({ title: "build", status: "failed" });

    await session<Step>("PATCH", steps(`${build.id}/`), { status: "pending", note: "" });
    await session<Step>("PATCH", steps(`${build.id}/`), { status: "skipped" });
    expect(await summary()).toMatchObject({ done: 1, total: 2, current: { title: "ship" } });

    await session<undefined>("DELETE", steps(`${ship.id}/`));
    expect(await summary()).toMatchObject({ done: 1, total: 1, current: null });
  });
});

type State = { id: string; group: string };

describe("wait steps on the v1 API", () => {
  it("refuses an unknown wait type or a missing parameter", async () => {
    const itemId = (await api.call<{ id: string }>("POST", items, { name: "Steps E2E bad wait" })).id;
    const writes = ["wait: nope", "wait: ci"].map((detail) =>
      expect(api.call("POST", `${items}${itemId}/steps/`, { title: "w", detail })).rejects.toThrow(/400/)
    );
    await Promise.all(writes);
  });

  const completed = async () => {
    const listed = await api.call<{ results?: State[] } | State[]>("GET", `projects/${stack.projectId}/states/`);
    const states = Array.isArray(listed) ? listed : (listed.results ?? []);
    const done = states.find((state) => state.group === "completed");
    expect(done).toBeDefined();
    return done!.id;
  };
  const create = async (name: string) => (await api.call<{ id: string }>("POST", items, { name })).id;
  const block = (id: string, blocker: string) =>
    api.call("POST", `${items}${id}/relations/`, { relation_type: "blocked_by", issues: [blocker] });
  const waitForChildren = (id: string) =>
    api.call("POST", `${items}${id}/steps/set-path/`, { steps: [{ title: "children", detail: "wait: children" }] });
  const reader = (id: string) => () => api.call<Item>("GET", `${items}${id}/?fields=steps,current_step`);

  // the stack runs no celery worker, so this checks the synchronous trigger: the wait becoming current
  it("judges a children wait from the real relations and states when it becomes current", async () => {
    const [open, closed] = [await create("Steps E2E open child"), await create("Steps E2E closed child")];
    await api.call("PATCH", `${items}${closed}/`, { state: await completed() });

    const waiting = await create("Steps E2E umbrella open");
    await block(waiting, open);
    await block(waiting, closed);
    await waitForChildren(waiting);
    expect((await reader(waiting)()).steps[0].status).toBe("pending");

    const finished = await create("Steps E2E umbrella closed");
    await block(finished, closed);
    await waitForChildren(finished);
    const [step] = (await reader(finished)()).steps;
    expect([step.status, step.note]).toEqual(["done", "all 1 blocking items closed"]);
  });
});
