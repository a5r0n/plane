/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StepsStore } from "../store";
import { step } from "./fixtures";

const state = vi.hoisted(() => ({ store: undefined as unknown, waitOn: vi.fn(), toast: vi.fn() }));
vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { ERROR: "error" }, setToast: state.toast }));
vi.mock("../../blocks/use-blocks", () => ({ useBlocks: () => ({ waitOn: state.waitOn }) }));
// the picker itself is tested apart; here it picks KEY-2's step at once
vi.mock("../../blocks/wait-on-modal", () => ({
  WaitOnModal: ({ stepTitle, onPick }: { stepTitle: string; onPick: (t: object, s: string | null) => void }) => (
    <button type="button" onClick={() => onPick({ id: "i2" }, "s9")}>
      pick for {stepTitle}
    </button>
  ),
}));
vi.mock("../use-steps", () => ({ useSteps: () => state.store }));
vi.mock("@/hooks/store/use-member", () => ({ useMember: () => ({ getUserDetails: () => undefined }) }));
vi.mock("@/hooks/store/user", () => ({ useUser: () => ({ data: { id: "me" } }) }));
vi.mock("@/components/dropdowns/member/dropdown", () => ({ MemberDropdown: () => null }));
vi.mock("@/components/issues/issue-detail-widgets/widget-button", () => ({ IssueDetailWidgetButton: () => null }));

const { StepsPanel } = await import("../panel");

const storeWith = (steps: ReturnType<typeof step>[], remove = vi.fn()) =>
  new StepsStore({
    list: vi.fn().mockResolvedValue(steps),
    create: vi.fn(),
    update: vi.fn(),
    remove,
    reorder: vi.fn(),
    templates: vi.fn().mockResolvedValue([]),
    applyTemplate: vi.fn(),
  });

beforeEach(() => {
  window.matchMedia = vi
    .fn()
    .mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() });
});
afterEach(cleanup);

const panel = () => <StepsPanel workspaceSlug="acme" projectId="p1" issueId="i1" disabled={false} />;

describe("StepsPanel", () => {
  it("shows nothing for an item without steps", async () => {
    const store = storeWith([]);
    state.store = store;
    const { container } = render(panel());
    await vi.waitFor(() => expect(store.steps("i1")).toEqual([]));
    expect(container.innerHTML).toBe("");
  });

  it("shows the progress header and the your-turn bar when it's the viewer's step", async () => {
    state.store = storeWith([step({ status: "done" }), step({ title: "review", actor: "me" })]);
    render(panel());
    expect(await screen.findByText(/1\/2 done/)).toBeTruthy();
    expect(screen.getByText("Your turn: review")).toBeTruthy();
  });

  it("hides the your-turn bar when the current step is someone else's", async () => {
    state.store = storeWith([step({ title: "review", actor: "you" })]);
    render(panel());
    await screen.findByText(/0\/1 done/);
    expect(screen.queryByText(/Your turn/)).toBeNull();
  });

  it("hides the your-turn bar while Waits on… is open, so it can't cover the picker's footer", async () => {
    state.store = storeWith([step({ title: "review", actor: "me" })]);
    state.waitOn.mockResolvedValueOnce([]);
    render(panel());
    await userEvent.click(await screen.findByRole("button", { name: "Step actions" }));
    await userEvent.click(screen.getByRole("button", { name: "Waits on…" }));
    expect(screen.queryByText(/Your turn/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "pick for review" }));
    expect(await screen.findByText("Your turn: review")).toBeTruthy();
  });

  it("toasts the API's reason when a step that ends an open block can't be deleted", async () => {
    const error = { error: "these steps end open blocks; remove the blocks first: KEY-1 › Build waits on KEY-2" };
    state.store = storeWith([step({ title: "build" })], vi.fn().mockRejectedValue(error));
    render(panel());
    await userEvent.click(await screen.findByRole("button", { name: "Step actions" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await vi.waitFor(() =>
      expect(state.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Step not saved", message: error.error })
      )
    );
  });

  it("opens Waits on… for the step, saves the pick, and toasts a refused one", async () => {
    const build = step({ title: "build" });
    state.store = storeWith([build]);
    state.waitOn.mockResolvedValueOnce([]).mockRejectedValueOnce({ error: "That block would make a loop" });
    render(panel());
    await userEvent.click(await screen.findByRole("button", { name: "Step actions" }));
    await userEvent.click(screen.getByRole("button", { name: "Waits on…" }));
    await userEvent.click(screen.getByRole("button", { name: "pick for build" }));
    expect(state.waitOn).toHaveBeenCalledWith({ slug: "acme", projectId: "p1", issueId: "i1" }, build.id, "i2", "s9");
    await vi.waitFor(() => expect(screen.queryByRole("button", { name: "pick for build" })).toBeNull());
    await userEvent.click(screen.getByRole("button", { name: "Step actions" }));
    await userEvent.click(screen.getByRole("button", { name: "Waits on…" }));
    await userEvent.click(screen.getByRole("button", { name: "pick for build" }));
    await vi.waitFor(() =>
      expect(state.toast).toHaveBeenCalledWith({
        type: "error",
        title: "Block not saved",
        message: "That block would make a loop",
      })
    );
    expect(screen.getByRole("button", { name: "pick for build" })).toBeTruthy();
  });
});
