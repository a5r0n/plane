/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("Epics, one with a sub-item", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  const { id } = await plane.epic("Reports");
  await plane.epic("Folders");
  await plane.item("Export a report", { parent: id });
  await app.signIn("owner");
  await look("epics");
  await expect(page.getByText("Reports")).toBeVisible();
  await expect(page.getByText("Folders")).toBeVisible();
});
