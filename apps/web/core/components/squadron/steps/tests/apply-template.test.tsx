/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StepsStore } from "../store";
import { step } from "./fixtures";

const state = vi.hoisted(() => ({
  store: undefined as unknown,
  closePeek: (() => undefined) as (value: undefined) => void,
  widgets: undefined as undefined | (() => unknown),
}));
vi.mock("../use-steps", () => ({ useSteps: () => state.store }));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: (id: string) => (id === "u1" ? { display_name: "Dana" } : undefined) }),
}));
vi.mock("@/components/issues/issue-detail-widgets/widget-button", () => ({
  IssueDetailWidgetButton: ({ title }: { title: string }) => <span>{title}</span>,
}));
// the real peek view, with its store and heavy children stubbed; the widgets row renders the button
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({
    setPeekIssue: state.closePeek,
    isAnyModalOpen: false,
    issue: { getIssueById: () => ({ id: "i1" }) },
  }),
}));
vi.mock("@/components/issues/peek-overview/header", () => ({ IssuePeekOverviewHeader: () => null }));
vi.mock("@/components/issues/peek-overview/issue-detail", () => ({ PeekOverviewIssueDetails: () => null }));
vi.mock("@/components/issues/peek-overview/properties", () => ({ PeekOverviewProperties: () => null }));
vi.mock("@/components/issues/peek-overview/loader", () => ({ IssuePeekOverviewLoader: () => null }));
vi.mock("@/components/issues/peek-overview/error", () => ({ IssuePeekOverviewError: () => null }));
vi.mock("@/components/issues/issue-detail/issue-activity", () => ({ IssueActivity: () => null }));
vi.mock("@/components/issues/issue-detail-widgets", () => ({ IssueDetailWidgets: () => state.widgets?.() ?? null }));
vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { SUCCESS: "success", ERROR: "error" }, setToast: vi.fn() }));

// the modal's dialog measures itself; jsdom has no ResizeObserver
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

const { ApplyTemplateButton } = await import("../apply-template");
const { squadronDialogOpen } = await import("../../keep-peek");
const { IssueView } = await import("@/components/issues/peek-overview/view");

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
  const fetchTemplates = vi.fn().mockResolvedValue(templates);
  const store = new StepsStore({
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
    reorder: vi.fn(),
    templates: fetchTemplates,
    applyTemplate,
  });
  state.store = store;
  return { store, applyTemplate, fetchTemplates };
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

/** An item's peek (the real IssueView) whose widgets row holds the button; onClose sees the peek closing. */
const Peek = ({ onClose }: { onClose: () => void }) => {
  state.closePeek = onClose;
  state.widgets = button;
  return (
    <IssueView workspaceSlug="acme" projectId="p1" issueId="i1" is_archived={false} issueOperations={{} as never} />
  );
};

const press = (element: Element) => {
  fireEvent.mouseDown(element);
  fireEvent.mouseUp(element);
  fireEvent.click(element);
};

describe("ApplyTemplateButton inside an item's peek", () => {
  it("picks and applies from the dialog without closing the peek", async () => {
    const { applyTemplate } = storeWith(TEMPLATES);
    const onClose = vi.fn();
    render(<Peek onClose={onClose} />);
    press(await screen.findByText("Apply template"));
    press(await screen.findByText("Hotfix"));
    expect(screen.getByText("1. patch")).toBeTruthy();
    press(screen.getByText("Apply to the end of the path"));
    await vi.waitFor(() => expect(applyTemplate).toHaveBeenCalledWith("acme", "p1", "i1", "t2"));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("lets Escape and the backdrop close only the dialog", async () => {
    storeWith(TEMPLATES);
    const onClose = vi.fn();
    render(<Peek onClose={onClose} />);
    press(await screen.findByText("Apply template"));
    await screen.findByText("The usual path");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await vi.waitFor(() => expect(squadronDialogOpen()).toBe(false));
    expect(onClose).not.toHaveBeenCalled();

    press(screen.getByText("Apply template"));
    await screen.findByText("The usual path");
    const backdrop = document.querySelector(".bg-backdrop");
    expect(backdrop).toBeTruthy();
    fireEvent.mouseDown(backdrop!);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(document.body, { key: "Escape" });
    await vi.waitFor(() => expect(squadronDialogOpen()).toBe(false));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("fetches the templates again when the dialog opens", async () => {
    const { fetchTemplates } = storeWith(TEMPLATES);
    render(button());
    press(await screen.findByText("Apply template"));
    await vi.waitFor(() => expect(fetchTemplates).toHaveBeenCalledTimes(2));
  });
});
