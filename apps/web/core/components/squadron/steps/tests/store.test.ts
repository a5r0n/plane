/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it, vi } from "vitest";
import type { TStepsApi } from "../service";
import { StepsStore } from "../store";
import { step } from "./fixtures";

const ref = { slug: "acme", projectId: "p1", issueId: "i1" };

const api = (over: Partial<TStepsApi> = {}): TStepsApi => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  reorder: vi.fn(),
  templates: vi.fn(),
  applyTemplate: vi.fn(),
  ...over,
});

describe("StepsStore", () => {
  it("applies a finish at once and keeps the server's copy", async () => {
    const a = step();
    const saved = { ...a, status: "done" as const, note: "ok" };
    let resolve!: (value: typeof saved) => void;
    const store = new StepsStore(
      api({
        list: vi.fn().mockResolvedValue([a]),
        update: vi.fn(() => new Promise<typeof saved>((r) => (resolve = r))),
      })
    );
    await store.fetch(ref);
    const pending = store.update(ref, a.id, { status: "done" });
    expect(store.steps("i1")?.[0].status).toBe("done");
    resolve(saved);
    await pending;
    expect(store.steps("i1")?.[0].note).toBe("ok");
  });

  it("rolls back a refused update and reorder, and refreshes the summary each time", async () => {
    const [a, b] = [step(), step()];
    const onSummary = vi.fn();
    const store = new StepsStore(
      api({
        list: vi.fn().mockResolvedValue([a, b]),
        update: vi.fn().mockRejectedValue({ error: "no" }),
        reorder: vi.fn().mockRejectedValue({ error: "no" }),
      }),
      onSummary
    );
    await store.fetch(ref);
    await expect(store.update(ref, a.id, { status: "done" })).rejects.toEqual({ error: "no" });
    expect(store.steps("i1")?.[0].status).toBe("pending");
    await expect(store.reorder(ref, [b, a])).rejects.toEqual({ error: "no" });
    expect(store.steps("i1")?.map((s) => s.id)).toEqual([a.id, b.id]);
    expect(onSummary).toHaveBeenLastCalledWith("i1", expect.objectContaining({ done: 0, total: 2 }));
  });

  it("presses a button: sends the label (and note), keeps the server's step, then refetches the item", async () => {
    const a = step();
    const saved = { ...a, status: "failed" as const, note: "nope" };
    const update = vi.fn().mockResolvedValue(saved);
    const onItemChanged = vi.fn();
    const store = new StepsStore(api({ list: vi.fn().mockResolvedValue([a]), update }), undefined, onItemChanged);
    await store.fetch(ref);
    const pending = store.press(ref, a.id, { label: "Reject", outcome: "failed", note: true }, "nope");
    expect(store.steps("i1")?.[0].status).toBe("failed");
    await pending;
    expect(update).toHaveBeenCalledWith("acme", "p1", "i1", a.id, { action: "Reject", note: "nope" });
    expect(store.steps("i1")?.[0]).toEqual(saved);
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledWith(ref));

    await store.press(ref, a.id, { label: "Approve", outcome: "done", note: false });
    expect(update).toHaveBeenLastCalledWith("acme", "p1", "i1", a.id, { action: "Approve" });
  });

  it("rolls back a refused press and doesn't refetch", async () => {
    const a = step();
    const onItemChanged = vi.fn();
    const store = new StepsStore(
      api({ list: vi.fn().mockResolvedValue([a]), update: vi.fn().mockRejectedValue({ action: ["no button"] }) }),
      undefined,
      onItemChanged
    );
    await store.fetch(ref);
    await expect(store.press(ref, a.id, { label: "X", outcome: "done", note: false })).rejects.toEqual({
      action: ["no button"],
    });
    expect(store.steps("i1")?.[0].status).toBe("pending");
    await Promise.resolve();
    expect(onItemChanged).not.toHaveBeenCalled();
  });

  it("a failing refetch doesn't fail the press", async () => {
    const a = step();
    const saved = { ...a, status: "done" as const };
    const store = new StepsStore(
      api({ list: vi.fn().mockResolvedValue([a]), update: vi.fn().mockResolvedValue(saved) }),
      undefined,
      vi.fn().mockRejectedValue(new Error("offline"))
    );
    await store.fetch(ref);
    await expect(store.press(ref, a.id, { label: "Ok", outcome: "done", note: false })).resolves.toEqual(saved);
  });

  it("refetches the item after a finish, failure or skip, not after other edits", async () => {
    const a = step();
    const update = vi.fn();
    const onItemChanged = vi.fn();
    const store = new StepsStore(api({ list: vi.fn().mockResolvedValue([a]), update }), undefined, onItemChanged);
    await store.fetch(ref);
    update.mockResolvedValueOnce({ ...a, title: "renamed" });
    await store.update(ref, a.id, { title: "renamed" });
    update.mockResolvedValueOnce({ ...a, status: "pending" });
    await store.update(ref, a.id, { status: "pending" });
    await Promise.resolve();
    expect(onItemChanged).not.toHaveBeenCalled();
    update.mockResolvedValueOnce({ ...a, status: "failed", note: "broke" });
    await store.update(ref, a.id, { status: "failed", note: "broke" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(1));
    update.mockResolvedValueOnce({ ...a, status: "done" });
    await store.update(ref, a.id, { status: "done" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(2));
    update.mockResolvedValueOnce({ ...a, status: "skipped" });
    await store.update(ref, a.id, { status: "skipped" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(3));
    expect(onItemChanged).toHaveBeenCalledWith(ref);
  });

  it("refetches the item after an add, a delete and a reorder, since each can start a wait", async () => {
    const [a, b] = [step(), step()];
    const onItemChanged = vi.fn();
    const store = new StepsStore(
      api({
        list: vi.fn().mockResolvedValue([a, b]),
        create: vi.fn().mockResolvedValue(step()),
        remove: vi.fn().mockResolvedValue(undefined),
        reorder: vi.fn().mockResolvedValue([b, a]),
      }),
      undefined,
      onItemChanged
    );
    await store.fetch(ref);
    await store.add(ref, { title: "new" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(1));
    await store.reorder(ref, [b, a]);
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(2));
    await store.remove(ref, a.id);
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(3));
    expect(onItemChanged).toHaveBeenCalledWith(ref);
  });

  it("refetches the item when a detail edit ends the step, not when it leaves it as it was", async () => {
    const a = step();
    const update = vi.fn();
    const onItemChanged = vi.fn();
    const store = new StepsStore(api({ list: vi.fn().mockResolvedValue([a]), update }), undefined, onItemChanged);
    await store.fetch(ref);
    update.mockResolvedValueOnce({ ...a, detail: "notes" });
    await store.update(ref, a.id, { detail: "notes" });
    await Promise.resolve();
    expect(onItemChanged).not.toHaveBeenCalled();
    update.mockResolvedValueOnce({ ...a, detail: "wait: children", status: "done" });
    await store.update(ref, a.id, { detail: "wait: children" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledWith(ref));
    update.mockResolvedValueOnce({ ...a, detail: "wait: children, again", status: "done" });
    await store.update(ref, a.id, { detail: "wait: children, again" });
    await Promise.resolve();
    expect(onItemChanged).toHaveBeenCalledTimes(1);
  });

  it("refetches the item when a retry of a decided wait ends it the same way again", async () => {
    const a = step({ status: "done", detail: "wait: children" });
    const update = vi.fn().mockResolvedValue(a);
    const onItemChanged = vi.fn();
    const store = new StepsStore(api({ list: vi.fn().mockResolvedValue([a]), update }), undefined, onItemChanged);
    await store.fetch(ref);
    await store.update(ref, a.id, { status: "pending" });
    await vi.waitFor(() => expect(onItemChanged).toHaveBeenCalledTimes(1));
    expect(store.steps("i1")?.[0].status).toBe("done");
  });

  it("inserts a new step at its position", async () => {
    const [a, b] = [step(), step()];
    const added = step({ title: "middle" });
    const create = vi.fn().mockResolvedValue(added);
    const store = new StepsStore(api({ list: vi.fn().mockResolvedValue([a, b]), create }));
    await store.fetch(ref);
    await store.add(ref, { title: "middle" }, 1);
    expect(create).toHaveBeenCalledWith("acme", "p1", "i1", { title: "middle", position: 1 });
    expect(store.steps("i1")?.map((s) => s.title)).toEqual([a.title, "middle", b.title]);
  });

  it("keeps a project's templates and takes the whole path back from an apply", async () => {
    const [a, b] = [step(), step()];
    const template = { id: "t1", name: "Ship", description: "", steps: [{ title: "b", detail: "", actor: "pilot" }] };
    const onItemChanged = vi.fn();
    const applyTemplate = vi.fn().mockResolvedValue([a, b]);
    const store = new StepsStore(
      api({ list: vi.fn().mockResolvedValue([a]), templates: vi.fn().mockResolvedValue([template]), applyTemplate }),
      undefined,
      onItemChanged
    );
    await store.fetch(ref);
    expect(store.templates("p1")).toBeUndefined();
    await store.fetchTemplates("acme", "p1");
    expect(store.templates("p1")).toEqual([template]);
    await store.applyTemplate(ref, "t1");
    expect(applyTemplate).toHaveBeenCalledWith("acme", "p1", "i1", "t1");
    expect(store.steps("i1")?.map((s) => s.id)).toEqual([a.id, b.id]);
    await Promise.resolve();
    expect(onItemChanged).toHaveBeenCalledWith(ref);
  });

  it("leaves the path alone when an apply is refused", async () => {
    const a = step();
    const store = new StepsStore(
      api({ list: vi.fn().mockResolvedValue([a]), applyTemplate: vi.fn().mockRejectedValue({ error: "no" }) })
    );
    await store.fetch(ref);
    await expect(store.applyTemplate(ref, "t1")).rejects.toEqual({ error: "no" });
    expect(store.steps("i1")).toEqual([a]);
  });
});
