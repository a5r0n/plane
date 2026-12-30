/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("What waits on the owner", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  // facts apply at once and wait for the owner to confirm them; rules wait in the inbox
  await plane.propose(
    "project:E2E/product",
    "What its site says.",
    {
      op: "add",
      kind: "fact",
      section: "Who it's for",
      body: "Reports are for team leads.",
      from_source: "The site.",
    },
    {
      op: "add",
      kind: "fact",
      section: "What it is",
      body: "A report covers a week.",
      from_source: "The site.",
    }
  );
  await plane.propose(
    "charter",
    "Two rules from the last review.",
    { op: "add", kind: "rule", section: "Rules", body: "Answer within a day.", reason: "People wait." },
    { op: "add", kind: "rule", section: "Rules", body: "Name the risk.", reason: "It is easy to miss." }
  );
  await app.signIn("owner");

  await look("knowledge");
  const box = page.getByRole("region", { name: "Waits on you" });
  await expect(box).toContainText("1 proposal in your inbox");
  await expect(box).toContainText("2 entries on this page are not confirmed");
  await expect(box.getByRole("button", { name: "Go through them" })).toBeVisible();

  await look("inbox");
  const card = page.getByRole("article", { name: "Proposal for charter" });
  await expect(card.getByRole("checkbox")).toHaveCount(2);
  await expect(card.getByRole("button", { name: "Accept" })).toBeVisible();
  await expect(card.getByRole("button", { name: "Reject" })).toBeVisible();
});
