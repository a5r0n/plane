/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("Work items with a path", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  await plane.path(await plane.item("Export a report", { priority: "high" }));
  await plane.item("Rename a folder");
  await app.signIn("owner");
  await look("items");
  await expect(page.getByText("Export a report")).toBeVisible();
  await expect(page.getByText("Approve plan")).toBeVisible();
});
