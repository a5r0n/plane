/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { step } from "../../steps/tests/fixtures";
import { Track } from "../../steps/track/track";
import { stepActions } from "../../steps/track/actions";
import type { TStepHandlers } from "../../steps/track/types";
import { StepBlockChips } from "../chips";
import { blockRowText, hasStepBlocks, StepBlockRows } from "../relation-rows";
import { blocksStore } from "../store";
import { WaitOnModal, WaitOnPicker } from "../wait-on-modal";
import type { TWaitOnTarget } from "../wait-on-modal";
import { BUILD, RELEASE, row } from "./fixtures";

const mocks = vi.hoisted(() => ({ remove: vi.fn(), toast: vi.fn(), searchIssues: vi.fn() }));

vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { ERROR: "error" }, setToast: mocks.toast }));
vi.mock("../use-blocks", () => ({ useBlocks: () => ({ waitOn: vi.fn(), remove: mocks.remove }) }));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ getProjectIdentifierById: () => "KEY", getProjectById: () => ({ name: "Squad" }) }),
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ issue: { getIssueById: () => ({ project_id: "p1" }) } }),
}));
vi.mock("@/services/project", () => ({
  ProjectService: class {
    projectIssuesSearch = mocks.searchIssues;
  },
}));
vi.mock("@/hooks/use-debounce", () => ({ default: (value: string) => value }));

afterEach(cleanup);
beforeEach(() => {
  mocks.remove.mockReset().mockResolvedValue(undefined);
  mocks.toast.mockReset();
});

const target = (n: number, more: Partial<TWaitOnTarget> = {}): TWaitOnTarget => ({
  id: `i${n}`,
  name: `item ${n}`,
  project_id: "p1",
  project__identifier: "KEY",
  sequence_id: n,
  ...more,
});
const end = (n: number, s: { id: string; title: string } | null, open = true) => ({
  item: { id: `i${n}`, identifier: `KEY-${n}`, name: `item ${n}` },
  step: s,
  open,
});

describe("StepBlockChips", () => {
  it("says what the step waits on and what waits on it, open or closed, linked to the item", () => {
    const s = step({
      blocked_by: [end(2, RELEASE), end(3, null, false)],
      blocks: [end(4, BUILD), end(5, null, false)],
    });
    render(
      <MemoryRouter>
        <StepBlockChips step={s} workspaceSlug="ws" />
      </MemoryRouter>
    );
    const texts = screen.getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")]);
    expect(texts).toEqual([
      ["waiting on KEY-2 › Release", "/ws/browse/KEY-2/"],
      ["waited on KEY-3", "/ws/browse/KEY-3/"],
      ["KEY-4 › Build waits on this", "/ws/browse/KEY-4/"],
      ["KEY-5 waited on this", "/ws/browse/KEY-5/"],
    ]);
    expect(screen.getByText("waited on KEY-3").className).toContain("line-through");
  });

  it("renders nothing for a step with no blocks", () => {
    const { container } = render(<StepBlockChips step={step()} />);
    expect(container.textContent).toBe("");
  });
});

describe("Waits on… in the step menu", () => {
  it("is offered on open steps only", () => {
    expect(stepActions(step(), 0, 2)).toContain("wait-on");
    expect(stepActions(step({ status: "failed" }), 0, 2)).toContain("wait-on");
    expect(stepActions(step({ status: "done" }), 0, 2)).not.toContain("wait-on");
    expect(stepActions(step({ status: "skipped" }), 0, 2)).not.toContain("wait-on");
  });

  it("opens the picker for that step and shows the step's chips", async () => {
    const steps = [step({ title: "a" }), step({ title: "b", blocked_by: [end(2, RELEASE)] })];
    const h = { waitOn: vi.fn() } as unknown as TStepHandlers;
    render(
      <MemoryRouter>
        <Track steps={steps} actorOf={() => undefined} handlers={h} narrow workspaceSlug="ws" />
      </MemoryRouter>
    );
    expect(screen.getByText("waiting on KEY-2 › Release")).toBeTruthy();
    await userEvent.click(screen.getAllByRole("button", { name: "Step actions" })[0]);
    await userEvent.click(screen.getByRole("button", { name: "Waits on…" }));
    expect(h.waitOn).toHaveBeenCalledWith(steps[0].id);
  });
});

describe("WaitOnPicker", () => {
  const STEPS = () => [
    step({ id: "s8", title: "Build", status: "done" }),
    step({ id: "s9", title: "Release" }),
    step({ id: "s10", title: "Verify" }),
  ];
  const setup = (found = [target(1), target(2), target(3)], onPick = vi.fn().mockResolvedValue(undefined)) => {
    const search = vi.fn().mockResolvedValue(found);
    const listSteps = vi.fn().mockResolvedValue(STEPS());
    const onClose = vi.fn();
    render(
      <WaitOnPicker
        stepTitle="Deploy"
        issueId="i1"
        projectId="p1"
        projectName="Squad"
        search={search}
        listSteps={listSteps}
        onPick={onPick}
        onClose={onClose}
      />
    );
    return { search, listSteps, onPick, onClose };
  };
  const options = () => screen.queryAllByRole("treeitem");
  const save = () => screen.getByRole("button", { name: "Wait on this" }) as HTMLButtonElement;
  const summary = () => screen.getByTestId("wait-on-summary").textContent;
  const active = () => options().findIndex((o) => o.hasAttribute("data-active"));

  it("searches items of this project without this one", async () => {
    const { search } = setup([target(1), target(2), target(7, { project_id: "p2", project__identifier: "OTHER" })]);
    expect(screen.getByPlaceholderText("Search work items in Squad")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("Search work items"), "rel");
    await waitFor(() => expect(search).toHaveBeenLastCalledWith("rel"));
    await screen.findByText("item 2");
    expect(screen.queryByText("item 1")).toBeNull();
    expect(screen.queryByText("item 7")).toBeNull();
    expect(options()).toHaveLength(1);
  });

  it("expands a row in place into the whole item and its steps, and collapses it again", async () => {
    const { listSteps } = setup();
    await userEvent.click(await screen.findByText("item 2"));
    expect(listSteps).toHaveBeenCalledWith(target(2));
    expect(await screen.findByText("Release")).toBeTruthy();
    expect(screen.getByText("item 3")).toBeTruthy(); // the list stays
    expect(screen.getByText("Whole item")).toBeTruthy();
    expect(screen.getByText("Waits until KEY-2 is done")).toBeTruthy();
    expect(screen.getByText("Done")).toBeTruthy();
    expect(screen.getByText("Next step")).toBeTruthy();
    expect(screen.getByText("Not started")).toBeTruthy();
    const first = options()[0];
    expect(first.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(screen.getByText("item 2"));
    expect(screen.queryByText("Release")).toBeNull();
    expect(first.getAttribute("aria-expanded")).toBe("false");
  });

  it("only selects on tap; Wait on this saves the pick", async () => {
    const { onPick } = setup();
    expect(save().disabled).toBe(true);
    expect(summary()).toBe("Nothing picked yet.");
    await userEvent.click(await screen.findByText("item 2"));
    await userEvent.click(await screen.findByText("Release"));
    await userEvent.dblClick(screen.getByText("Verify"));
    expect(onPick).not.toHaveBeenCalled();
    expect(summary()).toBe("Deploy will wait on KEY-2 · Verify.");
    await userEvent.click(screen.getByText("Whole item"));
    expect(summary()).toBe("Deploy will wait on KEY-2.");
    const picked = options().filter((o) => o.getAttribute("aria-selected") === "true");
    expect(picked.map((o) => o.textContent)).toEqual(["Whole itemWaits until KEY-2 is done"]);
    await userEvent.click(screen.getByText("Release"));
    expect(save().disabled).toBe(false);
    await userEvent.click(save());
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith(target(2), "s9");
  });

  it("keeps Wait on this disabled with nothing picked, and Cancel and the close button close", async () => {
    const { onPick, onClose } = setup();
    await userEvent.click(await screen.findByText("item 2"));
    await screen.findByText("Release");
    await userEvent.click(save());
    expect(onPick).not.toHaveBeenCalled();
    // touch targets of at least 44px
    for (const name of ["Cancel", "Wait on this", "Close"]) {
      expect(screen.getByRole("button", { name }).className).toMatch(/(^| )(h|size)-11( |$)/);
    }
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("walks rows and options with the arrows; Enter expands a row and selects an option", async () => {
    const { listSteps, onPick } = setup();
    await waitFor(() => expect(options()).toHaveLength(2));
    expect(active()).toBe(0);
    const input = screen.getByLabelText("Search work items");
    await userEvent.type(input, "{ArrowDown}{ArrowDown}");
    expect(active()).toBe(1);
    await userEvent.type(input, "{ArrowUp}{Enter}");
    expect(listSteps).toHaveBeenCalledWith(target(2));
    await screen.findByText("Release");
    // KEY-2, Whole item, Build, Release, Verify, KEY-3
    expect(options()).toHaveLength(6);
    await userEvent.type(input, "{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(options()[active()].textContent).toContain("Release");
    expect(input.getAttribute("aria-activedescendant")).toBe(options()[active()].id);
    await userEvent.type(input, "{Enter}");
    expect(summary()).toBe("Deploy will wait on KEY-2 · Release.");
    expect(onPick).not.toHaveBeenCalled();
    await userEvent.type(input, "{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(options()[active()].textContent).toContain("item 3");
  });

  it("fades the bottom edge only while more rows are below", async () => {
    setup();
    await waitFor(() => expect(options()).toHaveLength(2));
    const list = screen.getByRole("tree");
    Object.defineProperty(list, "scrollHeight", { configurable: true, value: 400 });
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 320 });
    list.scrollTop = 0;
    list.dispatchEvent(new Event("scroll"));
    expect(await screen.findByTestId("more-below")).toBeTruthy();
    list.scrollTop = 80;
    list.dispatchEvent(new Event("scroll"));
    await waitFor(() => expect(screen.queryByTestId("more-below")).toBeNull());
  });
});

// the dialog measures itself; jsdom has no ResizeObserver
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

describe("WaitOnModal", () => {
  it("searches the waiting item's project only, full-screen on a phone and a capped dialog on desktop", async () => {
    mocks.searchIssues.mockReset().mockResolvedValue([target(2)]);
    render(
      <WaitOnModal
        workspaceSlug="ws"
        projectId="p1"
        issueId="i1"
        stepTitle="Build"
        onPick={vi.fn()}
        onClose={vi.fn()}
      />
    );
    await screen.findByText("item 2");
    expect(mocks.searchIssues).toHaveBeenCalledWith("ws", "p1", { search: "", workspace_search: false });
    expect(screen.getByPlaceholderText("Search work items in Squad")).toBeTruthy();
    const panel = document.querySelector("[data-squadron-keep-peek]") as HTMLElement;
    expect(panel).toBeTruthy();
    expect(panel.className).toMatch(/(^| )h-full( |$)/);
    expect(panel.className).toContain("sm:max-w-[560px]");
    expect(panel.className).toContain("600px");
  });

  const open = () =>
    render(
      <WaitOnModal
        workspaceSlug="ws"
        projectId="p1"
        issueId="i1"
        stepTitle="Build"
        onPick={vi.fn()}
        onClose={vi.fn()}
      />
    );

  it("starts in the search field with a mouse, so the arrows work at once", async () => {
    mocks.searchIssues.mockReset().mockResolvedValue([target(2)]);
    open();
    await screen.findByText("item 2");
    const input = screen.getByPlaceholderText("Search work items in Squad");
    await vi.waitFor(() => expect(document.activeElement).toBe(input));
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText("Whole item")).toBeTruthy();
  });

  it("leaves the search field unfocused on touch, so the keyboard stays down", async () => {
    mocks.searchIssues.mockReset().mockResolvedValue([target(2)]);
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: coarse)" }));
    try {
      open();
      await screen.findByText("item 2");
      await vi.waitFor(() => expect(document.activeElement).not.toBe(document.body));
      expect(document.activeElement).not.toBe(screen.getByPlaceholderText("Search work items in Squad"));
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("StepBlockRows", () => {
  const show = (relationKey: string, disabled = false) =>
    render(
      <MemoryRouter>
        <StepBlockRows workspaceSlug="ws" issueId="i1" relationKey={relationKey} disabled={disabled} />
      </MemoryRouter>
    );

  beforeEach(() => {
    blocksStore.take("i1", {
      blocked_by: [row(), row({ related_step: null, open: false })],
      blocking: [row({ relation_type: "blocking", step: RELEASE, related_step: null })],
    });
  });

  it("writes each block waiter first", () => {
    expect(blockRowText(row(), "blocked_by", "KEY-2")).toBe("Build ← KEY-2 › Release");
    expect(blockRowText(row({ step: null, related_step: null }), "blocked_by", "KEY-2")).toBe("This item ← KEY-2");
    expect(blockRowText(row({ step: RELEASE, related_step: BUILD }), "blocking", "KEY-2")).toBe(
      "KEY-2 › Release ← Build"
    );
    expect(blockRowText(row({ step: null, related_step: BUILD }), "blocking", "KEY-2")).toBe("KEY-2 ← Build");
  });

  it("lists the blocks, closed ones struck through, and shows even with no whole-item relation", () => {
    expect(hasStepBlocks("i1", "blocked_by")).toBe(true);
    expect(hasStepBlocks("i1", "relates_to")).toBe(false);
    show("blocked_by");
    expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Build ← KEY-2 › Release",
      "Build ← KEY-2",
    ]);
    expect(screen.getByText("Build ← KEY-2").className).toContain("line-through");
    cleanup();
    show("blocking");
    expect(screen.getByRole("link").textContent).toBe("KEY-2 › Release ← This item");
  });

  it("removes one block, and says why when it can't", async () => {
    show("blocked_by");
    await userEvent.click(screen.getByRole("button", { name: "Remove block Build ← KEY-2" }));
    expect(mocks.remove).toHaveBeenCalledWith(
      { slug: "ws", projectId: "p1", issueId: "i1" },
      row({ related_step: null, open: false })
    );
    mocks.remove.mockRejectedValue({ error: "No such block" });
    await userEvent.click(screen.getByRole("button", { name: "Remove block Build ← KEY-2 › Release" }));
    await waitFor(() =>
      expect(mocks.toast).toHaveBeenCalledWith({ type: "error", title: "Block not removed", message: "No such block" })
    );
  });

  it("has no remove when the panel is read-only", () => {
    show("blocked_by", true);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
