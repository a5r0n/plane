/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StepChip } from "../step-chip";
import { FinishForm } from "../track/finish-form";
import { Track } from "../track/track";
import type { TStepHandlers } from "../track/types";
import { YourTurnBar } from "../your-turn-bar";
import { FUTURE, step } from "./fixtures";

afterEach(cleanup);

const handlers = (): TStepHandlers => ({
  add: vi.fn().mockResolvedValue(undefined),
  update: vi.fn().mockResolvedValue(undefined),
  remove: vi.fn().mockResolvedValue(undefined),
  reorder: vi.fn().mockResolvedValue(undefined),
  press: vi.fn().mockResolvedValue(undefined),
  waitOn: vi.fn(),
});

const APPROVE = { label: "Approve", outcome: "done" as const, note: false };
const CHANGES = { label: "Request changes", outcome: "failed" as const, note: true };

const summary = (over = {}) => ({
  done: 1,
  total: 3,
  current: { id: "c", title: "review", status: "pending" as const, not_before: null, actor: "me", ...over },
});

const actorOf = () => undefined;

describe("FinishForm", () => {
  it("won't mark failed without a note", async () => {
    const onSubmit = vi.fn();
    render(<FinishForm outcome="failed" onSubmit={onSubmit} onCancel={vi.fn()} />);
    const submit = screen.getByRole("button", { name: "Mark failed" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Note"), "   ");
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Note"), "tests red");
    await userEvent.click(submit);
    expect(onSubmit).toHaveBeenCalledWith("tests red");
  });

  it("marks done without a note", async () => {
    const onSubmit = vi.fn();
    render(<FinishForm outcome="done" onSubmit={onSubmit} onCancel={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Mark done" }));
    expect(onSubmit).toHaveBeenCalledWith("");
  });
});

describe("StepChip", () => {
  it("reads n/m and the current title, amber on the viewer's turn", () => {
    const { container } = render(<StepChip summary={summary()} viewerId="me" />);
    expect(container.textContent).toContain("1/3");
    expect(container.textContent).toContain("review");
    expect(container.firstElementChild?.getAttribute("data-tone")).toBe("turn");
  });

  it("is red when failed, grey while waiting, neutral for someone else", () => {
    const tone = (over: object, viewer = "me") =>
      render(<StepChip summary={summary(over)} viewerId={viewer} />).container.firstElementChild?.getAttribute(
        "data-tone"
      );
    expect(tone({ status: "failed" })).toBe("failed");
    expect(tone({ not_before: FUTURE })).toBe("waiting");
    expect(tone({}, "you")).toBe("neutral");
  });

  it("renders nothing without steps", () => {
    expect(render(<StepChip summary={null} />).container.innerHTML).toBe("");
  });
});

describe("YourTurnBar", () => {
  it("finishes through the sheet, and a failed step offers Retry", async () => {
    const onFinish = vi.fn();
    const { rerender } = render(
      <YourTurnBar step={step({ title: "deploy" })} onFinish={onFinish} onRetry={vi.fn()} onAction={vi.fn()} />
    );
    expect(screen.getByText("Your turn: deploy")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Failed" }));
    expect((screen.getByRole("button", { name: "Mark failed" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Note"), "500s");
    await userEvent.click(screen.getByRole("button", { name: "Mark failed" }));
    expect(onFinish).toHaveBeenCalledWith("failed", "500s");

    const onRetry = vi.fn();
    rerender(
      <YourTurnBar
        step={step({ title: "deploy", status: "failed" })}
        onFinish={onFinish}
        onRetry={onRetry}
        onAction={vi.fn()}
      />
    );
    expect(screen.getByText("Failed: deploy")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalled();
  });

  it("shows the step's buttons in place of Done / Failed, and a note button asks in the sheet", async () => {
    const onAction = vi.fn();
    render(
      <YourTurnBar
        step={step({ title: "review", actions: [APPROVE, CHANGES] })}
        onFinish={vi.fn()}
        onRetry={vi.fn()}
        onAction={onAction}
      />
    );
    expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Failed" })).toBeNull();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onAction).toHaveBeenLastCalledWith(APPROVE);
    await userEvent.click(screen.getByRole("button", { name: "Request changes" }));
    const sheet = within(screen.getByRole("dialog"));
    const submit = sheet.getByRole("button", { name: "Request changes" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await userEvent.type(sheet.getByLabelText("Note"), "rename it");
    await userEvent.click(submit);
    expect(onAction).toHaveBeenLastCalledWith(CHANGES, "rename it");
  });
});

describe("Track", () => {
  it("folds done steps and opens the current one as a card", () => {
    const steps = [
      step({ status: "done" }),
      step({ status: "skipped" }),
      step({ title: "now" }),
      step({ title: "later" }),
    ];
    render(<Track steps={steps} actorOf={actorOf} handlers={handlers()} narrow />);
    expect(screen.getByText("✓ 2 done")).toBeTruthy();
    expect(document.getElementById(`step-card-${steps[2].id}`)).not.toBeNull();
    expect(document.getElementById(`step-card-${steps[3].id}`)).toBeNull();
  });

  it("moves a step down from the phone sheet", async () => {
    const steps = [step({ title: "a" }), step({ title: "b" }), step({ title: "c" })];
    const h = handlers();
    render(<Track steps={steps} actorOf={actorOf} handlers={h} narrow />);
    await userEvent.click(screen.getAllByRole("button", { name: "Step actions" })[0]);
    await userEvent.click(screen.getByRole("button", { name: "Move down" }));
    expect(h.reorder).toHaveBeenCalledWith([steps[1], steps[0], steps[2]]);
  });

  it("marks later rows held behind a failed step", () => {
    const steps = [step({ status: "failed", note: "boom" }), step()];
    render(<Track steps={steps} actorOf={actorOf} handlers={handlers()} narrow />);
    expect(screen.getByText("Failed: boom")).toBeTruthy();
    expect(screen.getByText(/held by failed step/)).toBeTruthy();
  });

  it("keeps Finish / Failed / Skip when the step has no buttons", () => {
    render(<Track steps={[step()]} actorOf={actorOf} handlers={handlers()} narrow />);
    for (const name of ["Finish", "Failed", "Skip"]) expect(screen.getByRole("button", { name })).toBeTruthy();
  });

  it("renders a button per action; a plain one presses at once", async () => {
    const current = step({ actions: [APPROVE, CHANGES] });
    const h = handlers();
    render(<Track steps={[current]} actorOf={actorOf} handlers={h} narrow />);
    expect(screen.queryByRole("button", { name: "Finish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Failed" })).toBeNull();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(h.press).toHaveBeenCalledWith(current.id, APPROVE, undefined);
    expect(h.update).not.toHaveBeenCalled();
  });

  it("a note action opens the form and sends the note with it", async () => {
    const current = step({ actions: [APPROVE, CHANGES] });
    const h = handlers();
    render(<Track steps={[current]} actorOf={actorOf} handlers={h} narrow />);
    await userEvent.click(screen.getByRole("button", { name: "Request changes" }));
    const submit = screen.getByRole("button", { name: "Request changes" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Note"), "needs tests");
    await userEvent.click(submit);
    expect(h.press).toHaveBeenCalledWith(current.id, CHANGES, "needs tests");
  });

  it("a failed step with buttons still offers Retry", () => {
    render(
      <Track steps={[step({ status: "failed", actions: [APPROVE] })]} actorOf={actorOf} handlers={handlers()} narrow />
    );
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("Start now clears not_before", async () => {
    const waiting = step({ not_before: FUTURE });
    const h = handlers();
    render(<Track steps={[waiting]} actorOf={actorOf} handlers={h} narrow />);
    await userEvent.click(screen.getByRole("button", { name: "Start now" }));
    expect(h.update).toHaveBeenCalledWith(waiting.id, { not_before: null });
  });
});
