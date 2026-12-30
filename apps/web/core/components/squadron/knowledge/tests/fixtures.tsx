/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { render } from "@testing-library/react";
import type { RenderResult } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { SWRConfig } from "swr";
import type { TDoc, TEntry, TOperation, TProposal } from "../types";

// jsdom has no layout, so nothing in it ever changes size
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

/** One entry address of every doc form. */
export const FORMS = [
  "charter#R1",
  "EP-12/spec#M3",
  "EP-12/design#D1",
  "feature:EP/steps#R1",
  "repo:api/profile#F2",
  "group:sdks/profile#F3",
  "project:EP/profile#R2",
  "project:EP/product#D12",
  "ref:terms#S1",
];

export const entry = (fields: Partial<TEntry> = {}): TEntry => {
  const address = fields.address ?? "charter#R1";
  return {
    id: address,
    address,
    key: address.split("#")[1],
    kind: "rule",
    section: "Rules",
    body: "Say why.",
    reason: "",
    status: "active",
    superseded_by: null,
    confirmed: true,
    from: { item: null, comment: null, step: null, source: "" },
    overrides: null,
    ...fields,
  };
};

export const doc = (entries: TEntry[], fields: Partial<TDoc> = {}): TDoc => ({
  address: "charter",
  kind: "charter",
  title: "Charter",
  summary: "",
  status: "active",
  sections: ["Rules", "Sources"],
  entries,
  ...fields,
});

export const add = (body: string): TOperation => ({
  op: "add",
  kind: "rule",
  section: "Rules",
  body,
  before: null,
  touches: ["R1"],
});

export const proposal = (fields: Partial<TProposal> = {}): TProposal => ({
  id: "r1",
  address: "charter",
  status: "proposed",
  level: 2,
  waits_on: "owner",
  item: null,
  reason: "Because.",
  operations: [add("Say how.")],
  challenge: null,
  cause: null,
  proposed_by: "u1",
  decided_by: null,
  decided_at: null,
  note: "",
  created_at: "2026-01-02T10:00:00Z",
  can_decide: true,
  ...fields,
});

type TRouter = ReturnType<typeof createMemoryRouter>;
type TRendered = RenderResult & { router: TRouter };

/** Renders at a path inside the app's route shape; `router.state.location` is where a link led. */
export const renderAt = (path: string, element: ReactNode): TRendered => {
  const at = (route: string) => ({ path: route, element });
  const router = createMemoryRouter(
    [at("/:workspaceSlug/knowledge"), at("/:workspaceSlug/projects/:projectId/knowledge"), at("/:workspaceSlug/*")],
    { initialEntries: [path] }
  );
  const view = render(
    <SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}>
      <RouterProvider router={router} />
    </SWRConfig>
  );
  return { ...view, router };
};

/** The address a click on a link led to. */
export const openedBy = (router: TRouter) => new URLSearchParams(router.state.location.search).get("address");
