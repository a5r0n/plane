/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { observable, runInAction } from "mobx";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { doc, entry, proposal, renderAt } from "../../knowledge/tests/fixtures";
import type { TBaseline, TRevision, TSpecPanel } from "../../knowledge/types";
import type { TStep } from "../../steps/types";

const api = vi.hoisted(() => ({
  specPanel: vi.fn(),
  decide: vi.fn(),
  confirm: vi.fn(),
  propose: vi.fn(),
}));
vi.mock("../../knowledge/service", async (original) => ({ ...(await original<object>()), knowledge: api }));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: (id: string) => (id === "u1" ? { display_name: "Ana" } : undefined) }),
}));
const stepsOf = observable({ i1: undefined as Partial<TStep>[] | undefined });
vi.mock("../../steps/use-steps", () => ({ useSteps: () => ({ steps: (id: "i1") => stepsOf[id] }) }));

const { SpecPanel } = await import("../panel");

let narrow = false;
beforeEach(() => {
  vi.resetAllMocks();
  runInAction(() => (stepsOf.i1 = undefined));
  narrow = false;
  window.matchMedia = vi.fn().mockImplementation(() => ({
    matches: narrow,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(cleanup);

const SECTIONS = ["Goal", "Behaviour", "Must hold", "Out of scope", "Done"];
const SPEC = "EP-1/spec";
const goal = entry({ address: `${SPEC}#G1`, kind: "goal", section: "Goal", body: "Read it on a phone.", reason: "" });
const must = entry({
  address: `${SPEC}#M1`,
  kind: "must_hold",
  section: "Must hold",
  body: "Phone width first.",
  reason: "The owner uses a phone.",
  confirmed: false,
});
const must2 = entry({ address: `${SPEC}#M2`, kind: "must_hold", section: "Must hold", body: "44px targets." });

const baseline = (fields: Partial<TBaseline> = {}): TBaseline => ({
  revision: "b1",
  at: "2026-01-01T10:00:00Z",
  via: "approval",
  by: "me",
  by_owner: true,
  by_you: true,
  ...fields,
});

const change = (fields: Partial<TRevision> = {}): TRevision => ({
  ...proposal({ id: "c1", address: SPEC, status: "applied", decided_by: "u1", decided_at: "2026-01-03T10:00:00Z" }),
  operations: [
    {
      op: "supersede",
      keys: ["M2"],
      body: "48px targets.",
      before: { M2: { body: "44px targets." } },
      touches: ["M2", "M3"],
    },
  ],
  ...fields,
});

const panel = (fields: Partial<TSpecPanel> = {}): TSpecPanel => ({
  address: SPEC,
  owner: true,
  doc: doc([goal, must, must2], { address: SPEC, kind: "spec", sections: SECTIONS }),
  baseline: null,
  changes: [],
  proposals: [],
  readiness: { ok: true, reasons: [], warnings: [] },
  ...fields,
});

const open = async (data: Partial<TSpecPanel> = {}) => {
  api.specPanel.mockResolvedValue(panel(data));
  const view = renderAt("/acme/browse/EP-1/", <SpecPanel workspaceSlug="acme" projectId="p1" issueId="i1" />);
  await screen.findByRole("region", { name: "Spec" }).catch(() => screen.findByLabelText("Spec"));
  return view;
};

const section = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });

describe("what the panel shows", () => {
  it.each([
    ["no spec", { doc: null }],
    ["an empty spec", { doc: doc([], { address: SPEC, kind: "spec", sections: SECTIONS }) }],
  ])("shows nothing with %s", async (_, data) => {
    api.specPanel.mockResolvedValue(panel(data));
    const { container } = renderAt(
      "/acme/browse/EP-1/",
      <SpecPanel workspaceSlug="acme" projectId="p1" issueId="i1" />
    );
    await waitFor(() => expect(api.specPanel).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 50)); // its answer has rendered
    expect(container.querySelector("[data-squadron=spec-panel]")).toBeNull();
  });

  it("folds each section to one line with its count, and opens it on a tap", async () => {
    await open();
    expect(section("Must hold").textContent).toContain("2");
    expect(section("Goal").textContent).toContain("1");
    expect(screen.queryByText("Phone width first.")).toBeNull();
    expect(screen.getByText("Done").closest("button")).toBeNull(); // nothing to open
    await userEvent.click(section("Must hold"));
    expect(section("Must hold").getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Phone width first.")).toBeTruthy();
  });

  it("shows an entry on one line, and its reason and confirmation behind a tap", async () => {
    await open({ owner: false });
    await userEvent.click(section("Must hold"));
    const row = screen.getByRole("button", { name: "M1: Phone width first." });
    expect(screen.getByText("Phone width first.").closest(".truncate")).toBeTruthy();
    expect(screen.queryByText(/The owner uses a phone/)).toBeNull();
    await userEvent.click(row);
    const card = screen.getByRole("article", { name: `${SPEC}#M1` });
    expect(card.textContent).toContain("Why: The owner uses a phone.");
    expect(card.textContent).toContain("Not confirmed");
    expect(within(card).queryByRole("button", { name: "Confirm" })).toBeNull(); // not the owner
  });

  it("opens an entry in a bottom sheet on a phone", async () => {
    narrow = true;
    await open();
    await userEvent.click(section("Goal"));
    await userEvent.click(screen.getByRole("button", { name: "G1: Read it on a phone." }));
    const sheet = screen.getByRole("dialog", { name: `${SPEC}#G1` });
    expect(within(sheet).getByText("Confirmed")).toBeTruthy();
  });

  it("shows every readiness problem on one line, with the design's address", async () => {
    await open({
      readiness: {
        ok: false,
        reasons: [
          {
            code: "not_baselined",
            text: "'Approve plan' is done, but it recorded no baseline of EP-1's spec.",
            address: null,
          },
          {
            code: "not_baselined",
            text: "'Design session' is done, but it recorded no baseline of EP-1/design.",
            address: "EP-1/design",
          },
        ],
        warnings: [],
      },
    });
    const line = screen.getByText(/^Not ready:/);
    expect(line.textContent).toContain("no baseline of EP-1's spec");
    expect(line.textContent).toContain("no baseline of EP-1/design");
    expect(line.closest("summary")).toBeTruthy();
    expect(screen.getByRole("link", { name: "EP-1/design" })).toBeTruthy();
  });
});

describe("changes since the baseline", () => {
  it("says how many changed since the owner approved, and opens them as before and after", async () => {
    await open({ baseline: baseline(), changes: [change()] });
    await userEvent.click(screen.getByRole("button", { name: "1 change since you approved" }));
    const sheet = screen.getByRole("region", { name: "Changes since you approved" });
    expect(within(sheet).getByText("44px targets.")).toBeTruthy();
    expect(within(sheet).getByText("48px targets.")).toBeTruthy();
    expect(within(sheet).getByText("Because.")).toBeTruthy();
  });

  it.each([
    ["the owner's own approval", baseline(), "2 changes since you approved"],
    ["another owner's approval", baseline({ by: "u1", by_you: false }), "2 changes since Ana approved"],
    [
      "an agent's finish of an approval",
      baseline({ by: "u2", by_owner: false, by_you: true }),
      "2 changes since its baseline",
    ],
    ["the start", baseline({ via: "start", by: null, by_owner: false, by_you: false }), "2 changes since work started"],
    [
      "an import",
      baseline({ via: "import", by: null, by_owner: false, by_you: false }),
      "2 changes since its baseline",
    ],
    [
      "nothing recorded",
      baseline({ via: null, by: null, by_owner: false, by_you: false }),
      "2 changes since its baseline",
    ],
  ])("words it for %s", async (_, set, line) => {
    await open({ baseline: set, changes: [change(), change({ id: "c2" })] });
    expect(screen.getByRole("button", { name: line })).toBeTruthy();
  });

  it("says when nothing changed, and says nothing with no baseline", async () => {
    await open({ baseline: baseline({ via: "start", by: null, by_owner: false, by_you: false }) });
    expect(screen.getByText("No changes since work started")).toBeTruthy();
    cleanup();
    await open();
    expect(screen.queryByText(/since/)).toBeNull();
  });
});

describe("what the owner does from the panel", () => {
  it("accepts a proposal inline and reloads", async () => {
    api.decide.mockResolvedValue({});
    await open({ proposals: [proposal({ id: "r9", address: SPEC })] });
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(api.decide).toHaveBeenCalledWith("acme", "r9", { decision: "accept" }));
    expect(api.specPanel).toHaveBeenCalledTimes(2);
  });

  it("rejects a proposal with a note", async () => {
    api.decide.mockResolvedValue({});
    await open({ proposals: [proposal({ id: "r9", address: SPEC })] });
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Note" }), "Not this way.");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() =>
      expect(api.decide).toHaveBeenCalledWith("acme", "r9", { decision: "reject", note: "Not this way." })
    );
  });

  it("shows no Accept to whom may not decide", async () => {
    await open({ owner: false, proposals: [proposal({ id: "r9", address: SPEC, can_decide: false })] });
    expect(screen.getByRole("article", { name: `Proposal for ${SPEC}` })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });

  it("confirms an unconfirmed entry, and offers no Confirm on a confirmed one", async () => {
    api.confirm.mockResolvedValue({});
    await open();
    await userEvent.click(section("Goal"));
    await userEvent.click(screen.getByRole("button", { name: "G1: Read it on a phone." }));
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    await userEvent.click(section("Must hold"));
    await userEvent.click(screen.getByRole("button", { name: "M1: Phone width first." }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(api.confirm).toHaveBeenCalledWith("acme", `${SPEC}#M1`));
  });

  it("replaces an entry whose words the owner edits", async () => {
    api.propose.mockResolvedValue({});
    await open();
    await userEvent.click(section("Must hold"));
    await userEvent.click(screen.getByRole("button", { name: "M1: Phone width first." }));
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: `Edit ${SPEC}#M1` });
    const save = within(form).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    await userEvent.clear(within(form).getByRole("textbox", { name: "Text" }));
    await userEvent.type(within(form).getByRole("textbox", { name: "Text" }), "Phone width only.");
    expect(save.disabled).toBe(true); // no reason for the change yet
    await userEvent.type(within(form).getByRole("textbox", { name: "Reason for the change" }), "Sharper.");
    await userEvent.click(save);
    await waitFor(() =>
      expect(api.propose).toHaveBeenCalledWith("acme", {
        address: SPEC,
        reason: "Sharper.",
        operations: [{ op: "supersede", keys: ["M1"], body: "Phone width only.", reason: "The owner uses a phone." }],
      })
    );
  });

  it("edits only the reason when the words stay", async () => {
    api.propose.mockResolvedValue({});
    await open();
    await userEvent.click(section("Must hold"));
    await userEvent.click(screen.getByRole("button", { name: "M1: Phone width first." }));
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Why" }), " Always.");
    await userEvent.type(screen.getByRole("textbox", { name: "Reason for the change" }), "Clearer.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.propose).toHaveBeenCalledWith("acme", {
        address: SPEC,
        reason: "Clearer.",
        operations: [{ op: "edit", key: "M1", reason: "The owner uses a phone. Always." }],
      })
    );
  });

  it("offers no Edit to whom is not the owner", async () => {
    await open({ owner: false });
    await userEvent.click(section("Must hold"));
    await userEvent.click(screen.getByRole("button", { name: "M1: Phone width first." }));
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});

const plan = (status: TStep["status"]) => [{ id: "s1", status, updated_at: status }];

describe("when the item's steps change on the page", () => {
  const notReady = {
    ok: false,
    reasons: [{ code: "not_baselined", text: "'Approve plan' is done, but it recorded no baseline.", address: null }],
    warnings: [],
  };

  it("reloads, so an approval below it clears the old Not ready line", async () => {
    runInAction(() => (stepsOf.i1 = plan("pending")));
    await open({ readiness: notReady });
    expect(screen.getByText(/^Not ready:/)).toBeTruthy();
    api.specPanel.mockResolvedValue(panel());
    runInAction(() => (stepsOf.i1 = plan("done")));
    await waitFor(() => expect(screen.queryByText(/^Not ready:/)).toBeNull());
    expect(api.specPanel).toHaveBeenCalledTimes(2);
  });

  it("doesn't reload when the steps first arrive", async () => {
    await open();
    runInAction(() => (stepsOf.i1 = plan("pending")));
    await new Promise((resolve) => setTimeout(resolve, 50)); // a reload would have started
    expect(api.specPanel).toHaveBeenCalledTimes(1);
  });
});
