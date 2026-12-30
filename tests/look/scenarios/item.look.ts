/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

test("An item with a spec, a path and a comment", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  // as the editor writes it, or opening the item saves it again
  const item = await plane.item("Export a report", {
    description_html:
      '<p class="editor-paragraph-block" data-id="3f0c1b7e-6a52-4c1d-9f38-2b7d5e8a4c60">Asked for twice.</p>',
  });
  await plane.spec(item);
  await plane.path(item);
  await plane.comment(item, "The plan: one button on the report page.");
  await app.signIn("owner");
  await look(`item:${item.sequence_id}`);
  await expect(page.locator('[data-squadron="spec-panel"]')).toBeVisible();
  await expect(page.getByText("Approve plan").first()).toBeVisible();
});
