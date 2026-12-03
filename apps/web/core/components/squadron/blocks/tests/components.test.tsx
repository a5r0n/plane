/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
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
vi.mock("@/hooks/store/use-project", () => ({ useProject: () => ({ getProjectIdentifierById: () => "KEY" }) }));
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
  const setup = (found = [target(1), target(2), target(3)], onPick = vi.fn().mockResolvedValue(undefined)) => {
    const search = vi.fn().mockResolvedValue(found);
    const listSteps = vi
      .fn()
      .mockResolvedValue([step({ id: "s9", title: "Release" }), step({ title: "Ship", status: "done" })]);
    render(
      <WaitOnPicker
        stepTitle="Build"
        issueId="i1"
        projectId="p1"
        search={search}
        listSteps={listSteps}
        onPick={onPick}
        onClose={vi.fn()}
      />
    );
    return { search, listSteps, onPick };
  };
  const options = () => screen.queryAllByRole("option");

  it("searches items without this one, then picks one of its steps", async () => {
    const { search, listSteps, onPick } = setup();
    await userEvent.type(screen.getByLabelText("Search work items"), "rel");
    await waitFor(() => expect(search).toHaveBeenLastCalledWith("rel"));
    expect(screen.queryByText("item 1")).toBeNull();
    await userEvent.click(await screen.findByText("item 2"));
    expect(listSteps).toHaveBeenCalledWith(target(2));
    expect(await screen.findByText("(done)")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Release" }));
    expect(onPick).toHaveBeenCalledWith(target(2), "s9");
  });

  it("picks the whole item, or goes back for another", async () => {
    const { onPick } = setup();
    await userEvent.click(await screen.findByText("item 2"));
    await userEvent.click(screen.getByRole("button", { name: "← Another item" }));
    await userEvent.click(await screen.findByText("item 2"));
    await userEvent.click(screen.getByRole("button", { name: "The whole item" }));
    expect(onPick).toHaveBeenCalledWith(target(2), null);
  });

  it("offers only items of the waiting item's project", async () => {
    setup([target(2), target(7, { project_id: "p2", project__identifier: "OTHER" })]);
    await screen.findByText("item 2");
    expect(screen.queryByText("item 7")).toBeNull();
    expect(options()).toHaveLength(1);
  });

  it("shows each item as one row: ID, state icon, one-line title", async () => {
    setup([target(2, { state__group: "completed", state__color: "#00aa00" }), target(3)]);
    const [done, open] = await waitFor(() => {
      expect(options()).toHaveLength(2);
      return options();
    });
    const cells = [...done.children];
    expect(cells[0].textContent).toBe("KEY-2");
    expect(cells[1].tagName.toLowerCase()).toBe("svg");
    expect(cells[2].textContent).toBe("item 2");
    expect(cells[2].className).toContain("truncate");
    expect(open.children[1].tagName.toLowerCase()).toBe("span"); // no state, column kept
    expect(done.className).toContain("grid-cols-subgrid");
  });

  it("highlights the first match; arrows move it and Enter picks it", async () => {
    const { listSteps } = setup();
    await waitFor(() => expect(options()).toHaveLength(2));
    const selected = () => options().map((o) => o.getAttribute("aria-selected"));
    expect(selected()).toEqual(["true", "false"]);
    const input = screen.getByLabelText("Search work items");
    await userEvent.type(input, "{ArrowDown}{ArrowDown}");
    expect(selected()).toEqual(["false", "true"]);
    await userEvent.type(input, "{ArrowUp}");
    expect(selected()).toEqual(["true", "false"]);
    await userEvent.type(input, "{ArrowDown}{Enter}");
    expect(listSteps).toHaveBeenCalledWith(target(3));
  });

  it("fades the bottom edge only while more rows are below", async () => {
    setup();
    await waitFor(() => expect(options()).toHaveLength(2));
    const list = screen.getByRole("listbox");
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

describe("WaitOnModal", () => {
  it("searches the waiting item's project only, in a sheet that fills a narrow screen", async () => {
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
    const sheet = screen.getByRole("dialog").querySelector(".bg-surface-1") ?? screen.getByRole("dialog");
    expect(sheet.className).toMatch(/(^| )h-full( |$)/);
    expect(sheet.className).toContain("sm:max-w-xl");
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
