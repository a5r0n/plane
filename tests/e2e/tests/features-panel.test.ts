/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/* oxlint-disable no-await-in-loop -- one item after the other, so their numbers are in order */
import type { Page } from "playwright-core";
import { beforeAll, describe, expect, inject, it } from "vitest";
import { expectFits, PHONE, useBrowser } from "../src/browser";
import { ApiClient, BrowserSession } from "../src/plane";
import { createWorkspace, type Workspace } from "../src/workspace";

type Item = { id: string; sequence_id: number };

const { cookie } = inject("stack");
const { open } = useBrowser();
let workspace: Workspace;
let owner: ApiClient;
let epic: Item;
let both: Item; // names two features
let bare: Item; // names none

const LONG_NAME = `Sharing ${"s".repeat(100)}`;
const browse = (item: Item) => `/${workspace.workspaceSlug}/browse/E2E-${item.sequence_id}/`;
const panelOf = (page: Page) => page.locator('[data-squadron="features-panel"]');

beforeAll(async () => {
  workspace = await createWorkspace(new BrowserSession(cookie));
  owner = new ApiClient(workspace.apiKey, workspace.workspaceSlug);
  const project = `projects/${workspace.projectId}/`;
  const settle = (address: string, ...operations: object[]) =>
    owner.call("POST", "knowledge/revisions/", { address, reason: "Setup.", operations });
  for (const [slug, name] of [
    ["exports", "Exports"],
    ["sharing", LONG_NAME],
  ])
    await settle(
      `feature:E2E/${slug}`,
      { op: "feature", name, status: "live" },
      { op: "doc", summary: `How it works: ${"w".repeat(120)}` }
    );
  epic = await owner.call<Item>("POST", `${project}epics/`, { name: "Reports" });
  const item = (name: string) => owner.call<Item>("POST", `${project}work-items/`, { name, parent: epic.id });
  both = await item("Export a report");
  const one = await item(`Name the file ${"n".repeat(120)}`);
  bare = await item("Ask three readers");
  const changes = ({ sequence_id }: Item, ...slugs: string[]) =>
    settle(`E2E-${sequence_id}/spec`, { op: "changes", add: slugs.map((slug) => `feature:E2E/${slug}`) });
  await changes(both, "exports", "sharing");
  await changes(one, "exports");
}, 120_000);

describe("the Features panel", () => {
  it("shows an item's features at phone width, and opens one", async () => {
    const page = await open(cookie, browse(both), PHONE);
    const panel = panelOf(page);
    await panel.waitFor();
    await expectFits(panel, "an item's, closed");
    await panel.getByRole("button", { name: /^Features/ }).click();
    await panel.getByText("live").first().waitFor();
    await expectFits(panel, "an item's, open");
    await panel.getByRole("link", { name: "Exports", exact: true }).click();
    await page.waitForURL((url) => url.searchParams.get("address") === "feature:E2E/exports");
    await page.context().close();
  });

  it("counts an epic's items by feature at phone width, and opens them", async () => {
    const page = await open(cookie, browse(epic), PHONE);
    const panel = panelOf(page);
    await panel.waitFor();
    await expectFits(panel, "an epic's, closed");
    await panel.getByRole("button", { name: /^Features its items change/ }).click();
    await panel.getByRole("link", { name: `E2E-${bare.sequence_id} Ask three readers` }).waitFor();
    await panel.getByRole("button", { name: `Items that change ${LONG_NAME}: 1` }).waitFor();
    await panel.getByRole("button", { name: "Items that change Exports: 2" }).click();
    const link = panel.getByRole("link", { name: `E2E-${both.sequence_id} Export a report` });
    await link.waitFor();
    await expectFits(panel, "an epic's, with a row open");
    await link.click();
    await page.waitForURL((url) => url.pathname === browse(both));
    await page.context().close();
  });

  it("isn't there for an item that names no feature", async () => {
    const page = await open(cookie, browse(bare));
    const read = await page.waitForResponse((response) => response.url().endsWith("/features-panel/"));
    expect(await read.json()).toMatchObject({ features: [] });
    await page.getByText("Ask three readers").first().waitFor();
    expect(await panelOf(page).count()).toBe(0);
    await page.context().close();
  });
});
