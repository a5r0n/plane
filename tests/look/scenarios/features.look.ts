/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/* oxlint-disable no-await-in-loop -- one page, one screen at a time */
import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("An epic and its items, with the features they change", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  for (const [slug, name, summary] of [
    ["exports", "Exports", "How a report leaves as a file."],
    ["sharing", "Sharing", "Who sees a report, and for how long."],
  ])
    await plane.settle(`feature:E2E/${slug}`, { op: "feature", name, status: "live" }, { op: "doc", summary });
  const epic = await plane.epic("Reports");
  const item = await plane.item("Export a report", { parent: epic.id });
  const other = await plane.item("Name the file", { parent: epic.id });
  await plane.item("Ask three readers", { parent: epic.id });
  await plane.spec(item);
  await plane.spec(epic);
  const changes = (sequence: number, ...add: string[]) =>
    plane.settle(`E2E-${sequence}/spec`, { op: "changes", add: add.map((slug) => `feature:E2E/${slug}`) });
  await changes(item.sequence_id, "exports", "sharing");
  await changes(other.sequence_id, "exports");
  await app.signIn("owner");
  for (const { sequence_id } of [item, epic]) {
    await look(`item:${sequence_id}`);
    await expect(page.locator('[data-squadron="spec-panel"]')).toBeVisible();
  }
});
