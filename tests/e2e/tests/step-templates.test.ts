/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, inject, it } from "vitest";
import { ApiClient } from "../src/plane";

const stack = inject("stack");
const api = new ApiClient(stack.apiKey, stack.workspaceSlug);
const project = `projects/${stack.projectId}/`;
const items = `${project}work-items/`;

type TemplateStep = { title: string; detail: string; actor: string | null };
type Template = { id: string; name: string; steps: TemplateStep[] };
type Step = {
  id: string;
  title: string;
  detail: string;
  actor: string | null;
  status: string;
  actions: { label: string }[];
};
type Activity = { field: string | null; comment: string };

const DETAIL = "Look it over.\nactions: Approve=done, Request changes=failed+note\non failed: comment";

describe("step templates on the v1 API", () => {
  it("applies a template as ordinary steps that edit without touching the template", async () => {
    const template = await api.call<Template>("POST", `${project}step-templates/`, {
      name: `E2E ${Date.now()}`,
      steps: [
        { title: "build", actor: stack.userId },
        { title: "approve", detail: DETAIL },
      ],
    });
    const itemId = (await api.call<{ id: string }>("POST", items, { name: "Templates E2E" })).id;
    await api.call<Step>("POST", `${items}${itemId}/steps/`, { title: "first" });

    const path = await api.call<Step[]>("POST", `${items}${itemId}/steps/apply-template/`, {
      template: template.id,
    });
    expect(path.map((step) => [step.title, step.status])).toEqual([
      ["first", "pending"],
      ["build", "pending"],
      ["approve", "pending"],
    ]);
    expect(path[1].actor).toBe(stack.userId);
    expect(path[2].detail).toBe(DETAIL);
    expect(path[2].actions.map((action) => action.label)).toEqual(["Approve", "Request changes"]);

    const { results } = await api.call<{ results: Activity[] }>("GET", `${items}${itemId}/activities/?per_page=100`);
    const rows = results.filter((row) => row.field === "step");
    expect(rows.at(-1)?.comment).toBe(`applied template '${template.name}' (2 steps)`);

    await api.call<Step>("PATCH", `${items}${itemId}/steps/${path[2].id}/`, { title: "approve it", detail: "changed" });
    const after = await api.call<Template>("GET", `${project}step-templates/${template.id}/`);
    expect(after.steps).toEqual(template.steps);

    await api.call("DELETE", `${project}step-templates/${template.id}/`);
  });
});
