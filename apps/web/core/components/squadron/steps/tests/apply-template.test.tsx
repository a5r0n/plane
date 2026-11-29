/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StepsStore } from "../store";
import { step } from "./fixtures";

const state = vi.hoisted(() => ({ store: undefined as unknown }));
vi.mock("../use-steps", () => ({ useSteps: () => state.store }));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: (id: string) => (id === "u1" ? { display_name: "Dana" } : undefined) }),
}));
vi.mock("@/components/issues/issue-detail-widgets/widget-button", () => ({
  IssueDetailWidgetButton: ({ title }: { title: string }) => <span>{title}</span>,
}));
vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { SUCCESS: "success", ERROR: "error" }, setToast: vi.fn() }));

// the modal's dialog measures itself; jsdom has no ResizeObserver
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

const { ApplyTemplateButton } = await import("../apply-template");

const TEMPLATES = [
  {
    id: "t1",
    name: "Ship",
    description: "The usual path",
    steps: [
      { title: "build", detail: "", actor: "pilot" },
      { title: "approve", detail: "Look at it.\nactions: Approve=done\non done: state=Done", actor: "u1" },
      { title: "anyone", detail: "", actor: null },
    ],
  },
  { id: "t2", name: "Hotfix", description: "", steps: [{ title: "patch", detail: "", actor: null }] },
];

const storeWith = (templates: typeof TEMPLATES, applyTemplate = vi.fn().mockResolvedValue([step()])) => {
  const store = new StepsStore({
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
    reorder: vi.fn(),
    templates: vi.fn().mockResolvedValue(templates),
    applyTemplate,
  });
  state.store = store;
  return { store, applyTemplate };
};

const button = () => <ApplyTemplateButton workspaceSlug="acme" projectId="p1" issueId="i1" disabled={false} />;

afterEach(cleanup);

describe("ApplyTemplateButton", () => {
  it("stays hidden while the project has no templates", async () => {
    const { store } = storeWith([]);
    const { container } = render(button());
    await vi.waitFor(() => expect(store.templates("p1")).toEqual([]));
    expect(container.innerHTML).toBe("");
  });

  it("previews a template's steps with actors and driving lines, then applies it", async () => {
    const { applyTemplate } = storeWith(TEMPLATES);
    render(button());
    fireEvent.click(await screen.findByText("Apply template"));
    expect(await screen.findByText("The usual path")).toBeTruthy();
    expect(screen.getByText("Pilot")).toBeTruthy();
    expect(screen.getByText("Dana")).toBeTruthy();
    expect(screen.getByText("Anyone")).toBeTruthy();
    expect(screen.getByText("on done: state=Done")).toBeTruthy();
    expect(screen.queryByText("Look at it.")).toBeNull();
    fireEvent.click(screen.getByText("Hotfix"));
    expect(screen.getByText("1. patch")).toBeTruthy();
    fireEvent.click(screen.getByText("Apply to the end of the path"));
    await vi.waitFor(() => expect(applyTemplate).toHaveBeenCalledWith("acme", "p1", "i1", "t2"));
  });
});
