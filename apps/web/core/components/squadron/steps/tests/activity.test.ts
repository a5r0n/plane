/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { describeStepActivity } from "../activity";

const json = (value: unknown) => JSON.stringify(value);

describe("describeStepActivity", () => {
  it("names added and removed steps", () => {
    expect(describeStepActivity({ verb: "created", new_value: json({ title: "build" }) })).toEqual({
      text: "added step",
      title: "build",
    });
    expect(describeStepActivity({ verb: "deleted", old_value: json({ title: "build" }) })).toMatchObject({
      text: "removed step",
      title: "build",
    });
  });

  it("reads a status change as finished or failed, with the note", () => {
    const old = json({ title: "build", status: "pending" });
    expect(
      describeStepActivity({
        verb: "updated",
        old_value: old,
        new_value: json({ title: "build", status: "failed", note: "red" }),
      })
    ).toEqual({ text: "marked failed", title: "build", note: "red" });
    expect(
      describeStepActivity({
        verb: "updated",
        old_value: old,
        new_value: json({ title: "build", status: "done", note: "" }),
      })
    ).toMatchObject({ text: "finished", title: "build" });
  });

  it("reads whole-path writes", () => {
    const path = json([{ title: "a" }, { title: "b" }]);
    expect(
      describeStepActivity({ verb: "updated", old_value: path, new_value: path, comment: "reordered the path" }).text
    ).toBe("reordered the path");
    expect(
      describeStepActivity({ verb: "updated", old_value: "[]", new_value: path, comment: "set the path (2 steps)" })
        .text
    ).toBe("replaced the path (2 steps)");
    expect(
      describeStepActivity({
        verb: "updated",
        old_value: "[]",
        new_value: path,
        comment: "applied template 'Ship' (2 steps)",
      }).text
    ).toBe("applied template 'Ship' (2 steps)");
  });

  describe("by cause", () => {
    const finish = (to: string, provenance: object, note = "") => ({
      verb: "updated",
      old_value: json({ title: "Build", status: "pending" }),
      new_value: json({ title: "Build", status: to, note }),
      provenance: provenance as never,
    });

    it("names an agent's session, with no mark of its own", () => {
      expect(describeStepActivity(finish("done", { channel: "api", session: "S", agent: "pilot" }, "green"))).toEqual({
        text: "finished",
        title: "Build",
        note: "green",
        session: "S",
      });
    });

    it("names the session on every kind of row an agent writes", () => {
      const pilot = { channel: "api", session: "S", agent: "pilot" } as never;
      const step = json({ title: "Build", status: "pending" });
      expect(describeStepActivity({ verb: "created", new_value: step, provenance: pilot })).toEqual({
        text: "added step",
        title: "Build",
        session: "S",
      });
      expect(
        describeStepActivity({
          verb: "updated",
          old_value: json({ title: "Build", status: "pending", not_before: "2026-11-30T00:00:00Z" }),
          new_value: step,
          provenance: pilot,
        })
      ).toEqual({ text: "started now", title: "Build", session: "S" });
      expect(
        describeStepActivity({
          verb: "updated",
          old_value: "[]",
          new_value: "[]",
          comment: "reordered",
          provenance: pilot,
        })
      ).toEqual({ text: "reordered the path", session: "S" });
    });

    it("quotes a press's note only when the press wrote it", () => {
      const press = {
        verb: "updated",
        old_value: json({ title: "Design", status: "pending", note: "redo the layout" }),
        new_value: json({ title: "Design", status: "done", note: "redo the layout" }),
        provenance: { channel: "app", session: null, agent: "button:Approve" } as never,
      };
      expect(describeStepActivity(press)).toEqual({
        text: "pressed",
        title: "Design",
        note: undefined,
        label: "Approve",
      });
    });

    it("keeps a finish's note as before, even one an earlier write set", () => {
      expect(
        describeStepActivity({
          verb: "updated",
          old_value: json({ title: "Build", status: "pending", note: "PR #39 ready" }),
          new_value: json({ title: "Build", status: "done", note: "PR #39 ready" }),
        })
      ).toEqual({ text: "finished", title: "Build", note: "PR #39 ready" });
    });

    it("reads a press as the button's label, with the note quoted", () => {
      expect(
        describeStepActivity(finish("done", { channel: "app", session: null, agent: "button:Approve" }, "ok"))
      ).toEqual({ text: "pressed", title: "Build", note: '"ok"', label: "Approve" });
    });

    it("says a wait finished it", () => {
      expect(describeStepActivity(finish("done", { channel: "api", session: null, agent: "wait:merge" }))).toEqual({
        text: "finished",
        title: "Build",
        note: undefined,
        byWait: true,
      });
    });

    it("reads as before without provenance, or from the app", () => {
      const before = describeStepActivity(finish("done", null as never, "green"));
      expect(before).toEqual({ text: "finished", title: "Build", note: "green" });
      expect(describeStepActivity(finish("done", { channel: "app", session: null, agent: null }, "green"))).toEqual(
        before
      );
    });
  });
});
