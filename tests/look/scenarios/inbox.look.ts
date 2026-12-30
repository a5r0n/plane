/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

const rule = (body: string) => ({ op: "add", kind: "rule", section: "Rules", body, reason: "It helps." });
const reword = (key: string, body: string) => ({ op: "supersede", keys: [key], body });

test("Proposals that aged, and two on one entry", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  await plane.settle("charter", rule("Answer within a day."), rule("Name the risk."), rule("Say why."));
  await plane.propose("charter", "A day is too long.", reword("R1", "Answer within an hour."));
  await plane.settle("charter", reword("R1", "Answer the same day."));
  await plane.propose("charter", "Only big ones matter.", reword("R2", "Name the biggest risk."));
  await plane.propose("charter", "The owner asks for both.", reword("R2", "Name the risk and its cost."));
  await plane.propose("charter", "Nobody follows it.", { op: "retire", key: "R3" });
  await plane.propose("charter", "The review covers it.", { op: "retire", key: "R3" });
  await app.signIn("owner");

  await look("inbox");
  await expect(page.getByRole("article", { name: "Proposal for charter" })).toHaveCount(3);
  await expect(page.getByRole("region", { name: "Retirements" }).getByRole("listitem")).toHaveCount(2);
  await page.getByText("Out of date").scrollIntoViewIfNeeded();
  await look("out-of-date");
});
