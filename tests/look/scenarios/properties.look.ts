/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("Properties of three types", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  await plane.property({ name: "Team", key: "team", type: "choice", options: [{ label: "Web" }, { label: "API" }] });
  await plane.property({ name: "Cost", key: "cost", type: "number" });
  await plane.property({ name: "Source", key: "source", type: "url" });
  await app.signIn("owner");
  await look("properties");
  await expect(page.getByText("Team", { exact: true })).toBeVisible();
  await expect(page.getByText("Cost", { exact: true })).toBeVisible();
  await expect(page.getByText("Source", { exact: true })).toBeVisible();
});
