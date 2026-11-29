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

    it("marks an agent's write and names its session", () => {
      expect(describeStepActivity(finish("done", { channel: "api", session: "S", agent: "pilot" }, "green"))).toEqual({
        text: "finished",
        title: "Build",
        note: "green",
        byAgent: true,
        session: "S",
      });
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
