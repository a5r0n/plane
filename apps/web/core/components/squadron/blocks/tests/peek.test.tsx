/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { step } from "../../steps/tests/fixtures";

const state = vi.hoisted(() => ({
  closePeek: (() => undefined) as (value: undefined) => void,
  onPick: (() => Promise.resolve()) as (target: { id: string }, stepId: string | null) => Promise<unknown>,
}));
vi.mock("@/services/project", () => ({
  ProjectService: class {
    projectIssuesSearch = () =>
      Promise.resolve([{ id: "i2", name: "item 2", project_id: "p1", project__identifier: "KEY", sequence_id: 2 }]);
  },
}));
vi.mock("../../steps/service", () => ({
  StepsService: class {
    list = () => Promise.resolve([step({ id: "s9", title: "Release" })]);
  },
}));
vi.mock("@/hooks/store/use-project", () => ({ useProject: () => ({ getProjectById: () => ({ name: "Squad" }) }) }));
vi.mock("@/hooks/use-debounce", () => ({ default: (value: string) => value }));
// the real peek view, with its store and heavy children stubbed; the widgets row opens the picker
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
vi.mock("@/components/issues/issue-detail-widgets", () => ({ IssueDetailWidgets: () => <Opener /> }));

// the dialog measures itself; jsdom has no ResizeObserver
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

const { WaitOnModal } = await import("../wait-on-modal");
const { squadronDialogOpen } = await import("../../keep-peek");
const { IssueView } = await import("@/components/issues/peek-overview/view");

function Opener() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Waits on…
      </button>
      {open && (
        <WaitOnModal
          workspaceSlug="acme"
          projectId="p1"
          issueId="i1"
          stepTitle="Deploy"
          onClose={() => setOpen(false)}
          onPick={(target, stepId) => state.onPick(target, stepId).then(() => setOpen(false))}
        />
      )}
    </>
  );
}

const Peek = ({ onClose }: { onClose: () => void }) => {
  state.closePeek = onClose;
  return (
    <IssueView workspaceSlug="acme" projectId="p1" issueId="i1" is_archived={false} issueOperations={{} as never} />
  );
};

// a tap as the browser sends it: the peek's outside-click check listens on mousedown
const press = (element: Element) => {
  fireEvent.mouseDown(element);
  fireEvent.mouseUp(element);
  fireEvent.click(element);
};

afterEach(cleanup);

describe("WaitOnModal inside an item's side view", () => {
  it("expands, picks a step and saves without closing the side view", async () => {
    const onPick = vi.fn().mockResolvedValue(undefined);
    state.onPick = onPick;
    const onClose = vi.fn();
    render(<Peek onClose={onClose} />);
    press(screen.getByText("Waits on…"));
    press(await screen.findByText("item 2"));
    press(await screen.findByText("Release"));
    press(screen.getByRole("button", { name: "Wait on this" }));
    await vi.waitFor(() => expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: "i2" }), "s9"));
    await vi.waitFor(() => expect(squadronDialogOpen()).toBe(false));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Waits on…")).toBeTruthy();
  });

  it("lets Escape, Cancel and the close button close only the picker", async () => {
    const onClose = vi.fn();
    render(<Peek onClose={onClose} />);
    press(screen.getByText("Waits on…"));
    await screen.findByText("item 2");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await vi.waitFor(() => expect(squadronDialogOpen()).toBe(false));
    expect(onClose).not.toHaveBeenCalled();

    const closeBy = async (name: string) => {
      press(screen.getByText("Waits on…"));
      press(await screen.findByRole("button", { name }));
      await vi.waitFor(() => expect(squadronDialogOpen()).toBe(false));
      expect(onClose).not.toHaveBeenCalled();
    };
    await closeBy("Cancel");
    await closeBy("Close");

    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
