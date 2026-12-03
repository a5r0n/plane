/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeAll, describe, expect, inject, it } from "vitest";
import { ApiClient } from "../src/plane";

const stack = inject("stack");
const api = new ApiClient(stack.apiKey, stack.workspaceSlug);
const items = `projects/${stack.projectId}/work-items/`;

type Named = { id: string; name: string };
type Step = { id: string; title: string; blocked_by: { step: Named | null; open: boolean }[] };
type Item = { state: string; assignees: string[] };

const listStates = async () => {
  const listed = await api.call<{ results?: Named[] } | Named[]>("GET", `projects/${stack.projectId}/states/`);
  return Array.isArray(listed) ? listed : (listed.results ?? []);
};

// the default project has no Blocked state; add it once
const stateId = async (name: string) => {
  const found = (await listStates()).find((state) => state.name === name);
  if (found) return found.id;
  const made = await api.call<Named>("POST", `projects/${stack.projectId}/states/`, {
    name,
    group: "started",
    color: "#888888",
  });
  return made.id;
};

describe("step blocks between two items on the v1 API", () => {
  const ids: Record<string, string> = {};
  const steps = (item: string, tail = "") => `${items}${item}/steps/${tail}`;
  const read = (item: string) => api.call<Item>("GET", `${items}${item}/`);
  const block = (waiter: string, step: string, target: string, relatedStep: string) =>
    api.call("POST", `${items}${waiter}/relations/`, {
      relation_type: "blocked_by",
      issues: [target],
      step,
      related_step: relatedStep,
    });
  const finish = (item: string, step: string) => api.call("PATCH", steps(item, `${step}/`), { status: "done" });

  beforeAll(async () => {
    const [blocked, inProgress] = [await stateId("Blocked"), await stateId("In Progress")];
    ids.blocked = blocked;
    ids.inProgress = inProgress;
    // A starts through a1's own effect; B is moved by hand
    const make = async (name: string, first: Record<string, string>) => {
      const id = (await api.call<{ id: string }>("POST", items, { name: `Step blocks E2E ${name}` })).id;
      const path = await api.call<Step[]>("POST", steps(id, "set-path/"), {
        steps: [1, 2].map((n) => Object.assign({ title: `${name}${n}`, actor: stack.userId }, n === 1 ? first : {})),
      });
      if (name === "b") await api.call("PATCH", `${items}${id}/`, { state: inProgress });
      ids[name] = id;
      path.forEach((step) => (ids[step.title] = step.id));
    };
    await Promise.all([make("a", { detail: "on done: state=In Progress assign=next" }), make("b", {})]);
  });

  it("crosses two items without a loop, holds the waiter Blocked and lets both through", async () => {
    await block(ids.a, ids.a2, ids.b, ids.b1); // a2 waits on b1
    await block(ids.b, ids.b2, ids.a, ids.a1); // b2 waits on a1

    await expect(block(ids.b, ids.b1, ids.a, ids.a2)).rejects.toThrow(/400/); // b1 on a2 closes a loop
    const a2 = (await api.call<Step[]>("GET", steps(ids.a))).find((step) => step.id === ids.a2)!;
    expect(a2.blocked_by.map((entry) => [entry.step?.id, entry.open])).toEqual([[ids.b1, true]]);

    expect((await read(ids.a)).state).not.toBe(ids.inProgress);
    await finish(ids.a, ids.a1); // its effect starts A, whose next step is held
    expect((await read(ids.a)).state).toBe(ids.blocked);

    await finish(ids.b, ids.b1);
    const [a, b] = [await read(ids.a), await read(ids.b)];
    expect([a.state, a.assignees]).toEqual([ids.inProgress, [stack.userId]]);
    expect(b.state).toBe(ids.inProgress);

    await finish(ids.a, ids.a2);
    await finish(ids.b, ids.b2);
  });

  it("refuses a step block on an item in another project, and saves nothing", async () => {
    const other = await api.call<{ id: string }>("POST", "projects/", { name: "E2E other", identifier: "E2EO" });
    const stranger = (
      await api.call<{ id: string }>("POST", `projects/${other.id}/work-items/`, { name: "Step blocks E2E stranger" })
    ).id;
    const a2 = async () => (await api.call<Step[]>("GET", steps(ids.a))).find((step) => step.id === ids.a2)!;
    const before = (await a2()).blocked_by;
    await expect(
      api.call("POST", `${items}${ids.a}/relations/`, { relation_type: "blocked_by", issues: [stranger], step: ids.a2 })
    ).rejects.toThrow(/400.*own project/);
    expect((await a2()).blocked_by).toEqual(before);
    // a whole-item relation may still cross projects
    await api.call("POST", `${items}${ids.a}/relations/`, { relation_type: "relates_to", issues: [stranger] });
  });
});
