/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { effectLine, plainDetail } from "../plain";
import { Track } from "../track/track";
import type { TStepHandlers } from "../track/types";
import { step } from "./fixtures";

afterEach(cleanup);

const PILOT = "0f3c2a71-5b1e-4c55-9d0a-7be1c2d3e4f5";
const names: Record<string, string> = { [PILOT]: "Pilot", w: "Wingman" };
const nameOf = (id: string | null) => (id ? names[id] : undefined);
const actorOf = (id: string | null) => (id && names[id] ? { id, name: names[id], isBot: true } : undefined);

const DETAIL = [
  "Merge the PR.",
  "on done: assign=next",
  `on failed: comment state=In Progress assign=${PILOT}`,
  "kind: merge",
].join("\n");
const merge = (over = {}) =>
  step({
    title: "Merge",
    detail: DETAIL,
    actions: [
      { label: "Approve", outcome: "done", note: false },
      { label: "Request changes", outcome: "failed", note: true },
    ],
    effects: {
      done: [{ effect: "assign", value: "next" }],
      failed: [
        { effect: "comment", value: null },
        { effect: "state", value: "In Progress" },
        { effect: "assign", value: PILOT },
      ],
    },
    ...over,
  });
const handlers = (): TStepHandlers => ({
  add: vi.fn().mockResolvedValue(undefined),
  update: vi.fn().mockResolvedValue(undefined),
  remove: vi.fn().mockResolvedValue(undefined),
  reorder: vi.fn().mockResolvedValue(undefined),
  press: vi.fn().mockResolvedValue(undefined),
  waitOn: vi.fn(),
});

describe("plainDetail", () => {
  it("drops machine lines and keeps the text around them", () => {
    expect(plainDetail(`${DETAIL}\nactions: Go=done\nThen deploy.`)).toBe("Merge the PR.\nThen deploy.");
    expect(plainDetail("wait: ci pr=33 head=abcdef1")).toBe("");
    expect(plainDetail("Wait: CI pr=33")).toBe("");
    expect(plainDetail("kind: wait-children")).toBe("");
    expect(plainDetail("Merge it.\nends: merged pr=33")).toBe("Merge it.");
    expect(plainDetail("Ends: Merged pr=33")).toBe("");
  });

  it("keeps prose the server doesn't act on", () => {
    const prose =
      "on main: run the tests\nOn failed: tell Dana\nWait: for the owner\nWait: tomorrow\nEnds: Friday\nKind: of big\nActions: none";
    expect(plainDetail(prose)).toBe(prose);
  });
});

describe("effectLine", () => {
  it("says what each button does, with names", () => {
    const current = merge();
    const steps = [current, step({ status: "skipped", actor: "w" }), step({ actor: PILOT })];
    expect(effectLine(current, steps, nameOf)).toBe(
      "Approve hands it to Pilot. Request changes posts your note and sends it back to Pilot, In Progress."
    );
  });

  it("never shows an id it can't name, and leaves out nobody", () => {
    const current = merge();
    expect(effectLine(current, [current], () => undefined)).toBe(
      "Request changes posts your note and sends it back to a teammate, In Progress."
    );
  });

  it("goes by the last effect of a kind, as the server runs them in order", () => {
    const states = ["Todo", "Done"].map((value) => ({ effect: "state", value }));
    const current = step({ effects: { done: states, failed: [] } });
    expect(effectLine(current, [current], nameOf)).toBe("Finish sets it to Done.");
  });

  it("says a merge finishes the step, next to what its buttons do", () => {
    const current = merge({ detail: `${DETAIL}\nends: merged pr=53` });
    expect(effectLine(current, [current, step({ actor: "w" })], nameOf)).toBe(
      "Finishes by itself when PR 53 is merged. Approve hands it to Wingman. " +
        "Request changes posts your note and sends it back to Pilot, In Progress."
    );
  });

  it("says what finishes a wait, and nothing for a plain step", () => {
    const ci = step({ detail: "Checks.\nwait: ci pr=53 head=abcdef1" });
    expect(effectLine(ci, [ci], nameOf)).toBe("Finishes by itself when the checks on PR 53 pass.");
    const foldback = step({ detail: "Wait: Foldback" });
    expect(effectLine(foldback, [foldback], nameOf)).toBe("Finishes by itself when nothing is left to fold back.");
    expect(plainDetail("Wait: Foldback")).toBe("");
    const plain = step({ detail: "Build it." });
    expect(effectLine(plain, [plain], nameOf)).toBeUndefined();
  });
});

describe("effectLine on an approval", () => {
  const approve = (...effects: [string, string | null][]) => {
    const done = effects.map(([effect, value]) => ({ effect, value }));
    const actions = [{ label: "Approve", outcome: "done" as const, note: false }];
    const current = step({ title: "Approve plan", actions, effects: { done, failed: [] } });
    return effectLine(current, [current, step({ actor: PILOT })], nameOf);
  };

  it("says that Approve records what was agreed", () => {
    expect(approve(["baseline", null])).toBe("Approve records the spec as agreed.");
    expect(approve(["state", "In Progress"], ["baseline", null], ["assign", "next"])).toBe(
      "Approve records the spec as agreed and hands the item to Pilot, In Progress."
    );
  });

  it("names the design too, and joins three things", () => {
    expect(approve(["baseline", "design"], ["comment", null], ["state", "In Progress"])).toBe(
      "Approve records the spec and the design as agreed, posts your note and sets the item to In Progress."
    );
  });
});

describe("the track", () => {
  const raw = /on done:|on failed:|kind:|0f3c2a71/;

  it("shows no machine line or raw id on the card or an opened row", async () => {
    const steps = [merge(), step({ title: "Deploy", detail: DETAIL, actor: PILOT })];
    const { container } = render(<Track steps={steps} actorOf={actorOf} handlers={handlers()} narrow />);
    await userEvent.click(screen.getByRole("button", { name: "Deploy" }));
    expect(screen.getAllByText(/Merge the PR\./)).toHaveLength(2);
    expect(container.textContent).toContain("Request changes posts your note and sends it back to Pilot, In Progress.");
    expect(container.textContent).not.toMatch(raw);
  });

  it("keeps the buttons on a step its PR's merge finishes, without the raw line", () => {
    const current = merge({ detail: `${DETAIL}\nends: merged pr=53` });
    const { container } = render(<Track steps={[current]} actorOf={actorOf} handlers={handlers()} narrow />);
    expect(container.textContent).toContain("Finishes by itself when PR 53 is merged.");
    expect(container.textContent).not.toContain("ends:");
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
  });

  it("keeps the whole detail in the editor and saves it unchanged", async () => {
    const current = merge();
    const h = handlers();
    render(<Track steps={[current]} actorOf={actorOf} handlers={h} narrow />);
    await userEvent.click(screen.getByRole("button", { name: "Step actions" }));
    await userEvent.click(screen.getByRole("button", { name: /^Edit/ }));
    expect((screen.getByLabelText("Step detail") as HTMLTextAreaElement).value).toBe(DETAIL);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(h.update).toHaveBeenCalledWith(current.id, expect.objectContaining({ detail: DETAIL }));
  });
});
