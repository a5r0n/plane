/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/* oxlint-disable no-await-in-loop -- one page, one state at a time */
import type { Page } from "playwright-core";
import { beforeAll, describe, expect, inject, it } from "vitest";
import { PHONE, useBrowser } from "../src/browser";
import { ApiClient, BrowserSession } from "../src/plane";
import { createWorkspace, type Workspace } from "../src/workspace";

type Revision = { id: string; status: string };
type Item = { id: string; sequence_id: number };
type Entry = { body: string; confirmed: boolean; status: string; superseded_by: string | null };
type Box = { tag: string; name: string; width: number; height: number };

const { cookie } = inject("stack");
const { open } = useBrowser();
let workspace: Workspace;
let owner: ApiClient;
let agent: ApiClient;
let item: Item;
let spec: string;
let waiting: string; // the agent's proposal that waits on the owner

const LONG_WORD = "w".repeat(300);
const add = (kind: string, section: string, body: string, reason = "It matters.") => ({
  op: "add",
  kind,
  section,
  body,
  reason,
});
const propose = (reason: string, ...operations: object[]) =>
  agent.call<Revision>("POST", "knowledge/revisions/", { address: spec, reason, operations });
const entryAt = (address: string) => owner.call<Entry>("GET", `knowledge/entries/?${new URLSearchParams({ address })}`);

const panelOf = (page: Page) => page.locator('[data-squadron="spec-panel"]');
const itemPage = () => `/${workspace.workspaceSlug}/browse/E2E-${item.sequence_id}/`;
const SELECTOR = 'button, a, summary, input, textarea, select, [role="button"]';

/** Every control in the panel and its sheets that shows, with its size on screen. */
const controls = (page: Page) =>
  panelOf(page).evaluate((root, selector) => {
    return [...root.querySelectorAll(selector)]
      .map((el) => {
        const box = el.getBoundingClientRect();
        const name = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 60);
        return { tag: el.tagName.toLowerCase(), name, width: box.width, height: box.height };
      })
      .filter((box) => box.width > 0 && box.height > 0);
  }, SELECTOR);

/** The panel's boxes, and the page itself, that scroll or cut off sideways; Plane's own rows around it may. */
const overflow = (page: Page) =>
  panelOf(page).evaluate((root) =>
    [document.documentElement, root, ...root.querySelectorAll("*")]
      .filter((el) => {
        const style = getComputedStyle(el);
        const clips = el === document.documentElement || style.overflowX !== "visible";
        return clips && style.textOverflow !== "ellipsis" && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1;
      })
      .map((el) => `${el.tagName}.${el.className} ${el.scrollWidth} > ${el.clientWidth}`)
  );

const seen: Box[] = [];

/** In this state: nothing in the panel under 44px either way, and nothing on the page scrolling sideways. */
const measure = async (page: Page, state: string) => {
  const boxes = await controls(page);
  expect(boxes.length, state).toBeGreaterThan(0);
  expect(
    boxes.filter((box) => box.width < 44 || box.height < 44),
    state
  ).toEqual([]);
  expect(await overflow(page), state).toEqual([]);
  seen.push(...boxes);
};

beforeAll(async () => {
  workspace = await createWorkspace(new BrowserSession(cookie));
  owner = new ApiClient(workspace.apiKey, workspace.workspaceSlug);
  agent = new ApiClient(workspace.agentKey, workspace.workspaceSlug);
  const items = `projects/${workspace.projectId}/work-items/`;
  item = await owner.call<Item>("POST", items, { name: "Read on a phone" });
  spec = `E2E-${item.sequence_id}/spec`;
  // a draft spec: the agent's entries apply at once, unconfirmed
  const seeded = await propose(
    "Setup.",
    add("goal", "Goal", "The owner judges the spec on a phone."),
    add("must_hold", "Must hold", `A long word: ${LONG_WORD}`, `A long reason: ${"r".repeat(200)}`),
    add("must_hold", "Must hold", "Targets are 44px.", "Small ones are easy to miss."),
    add("done", "Done", "It passes on a phone.")
  );
  expect(seeded).toMatchObject({ status: "applied" });
  // the owner's Approve sets the baseline
  const steps = `${items}${item.id}/steps/`;
  const plan = { title: "Approve plan", detail: "actions: Approve=done\non done: baseline" };
  const step = await agent.call<{ id: string }>("POST", steps, plan);
  expect(await owner.call("PATCH", `${steps}${step.id}/`, { action: "Approve" })).toMatchObject({ status: "done" });
  // one change since, and one that waits
  expect(await propose("A behaviour.", add("behaviour", "Behaviour", "Sections fold."))).toMatchObject({
    status: "applied",
  });
  const proposed = await propose("Sharper.", { op: "supersede", keys: ["M2"], body: "Targets are 48px." });
  expect(proposed).toMatchObject({ status: "proposed" });
  waiting = proposed.id;
}, 120_000);

describe("the Spec panel at phone width", () => {
  it("fits, and every control in every state is at least 44px", async () => {
    const page = await open(cookie, itemPage(), PHONE);
    const panel = panelOf(page);
    await panel.waitFor();
    await panel.getByRole("button", { name: "1 change since you approved" }).waitFor();
    await measure(page, "folded");

    await panel.getByRole("button", { name: /^Must hold/ }).click();
    await panel.getByRole("button", { name: /^M1:/ }).click();
    const sheet = page.getByRole("dialog", { name: `${spec}#M1` });
    await sheet.getByText("A long reason:", { exact: false }).waitFor();
    await measure(page, "an entry open");

    await sheet.getByRole("button", { name: "Edit" }).click();
    await sheet.getByRole("form", { name: `Edit ${spec}#M1` }).waitFor();
    await measure(page, "the edit sheet");
    await sheet.getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Close" }).click();

    await panel.getByRole("button", { name: "1 change since you approved" }).click();
    await page.getByRole("dialog", { name: "Changes since you approved" }).getByText("Sections fold.").waitFor();
    await measure(page, "the changes sheet");
    await page.getByRole("dialog").getByRole("button", { name: "Close" }).click();

    const card = panel.getByRole("article", { name: `Proposal for ${spec}` });
    await card.getByRole("button", { name: "Reject" }).click();
    await card.getByRole("textbox", { name: "Note" }).waitFor();
    await measure(page, "the reject note");
    await card.getByRole("button", { name: "Cancel" }).click();

    const names = new Set(seen.map((box) => box.name));
    for (const control of ["Accept", "Reject", "Cancel", "Confirm", "Edit", "Save", "Close"])
      expect(names, control).toContain(control);
    expect(seen.some((box) => box.tag === "a" && box.name === `${spec}#M1`)).toBe(true); // an address link
    expect(seen.some((box) => box.tag === "textarea")).toBe(true);
    await page.context().close();
  });

  it("lets the owner accept a proposed amendment", async () => {
    const page = await open(cookie, itemPage(), PHONE);
    const card = panelOf(page).getByRole("article", { name: `Proposal for ${spec}` });
    await card.getByRole("button", { name: "Accept" }).click();
    await card.waitFor({ state: "detached" });
    await panelOf(page).getByRole("button", { name: "2 changes since you approved" }).waitFor();
    expect(await owner.call<Revision>("GET", `knowledge/revisions/${waiting}/`)).toMatchObject({ status: "applied" });
    expect(await entryAt(`${spec}#M2`)).toMatchObject({ status: "superseded" });
    await page.context().close();
  });

  it("lets the owner confirm an entry and edit one", async () => {
    const page = await open(cookie, itemPage(), PHONE);
    const panel = panelOf(page);
    await panel.getByRole("button", { name: /^Must hold/ }).click();
    await panel.getByRole("button", { name: /^M1:/ }).click();
    await page
      .getByRole("dialog", { name: `${spec}#M1` })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect.poll(async () => (await entryAt(`${spec}#M1`)).confirmed).toBe(true);

    await panel.getByRole("button", { name: /^Goal/ }).click();
    await panel.getByRole("button", { name: /^G1:/ }).click();
    const sheet = page.getByRole("dialog", { name: `${spec}#G1` });
    await sheet.getByRole("button", { name: "Edit" }).click();
    await sheet.getByRole("textbox", { name: "Text" }).fill("The owner judges the spec on any phone.");
    await sheet.getByRole("textbox", { name: "Reason for the change" }).fill("Any phone.");
    await sheet.getByRole("button", { name: "Save" }).click();
    await sheet.waitFor({ state: "detached" });
    const old = await entryAt(`${spec}#G1`);
    expect(old).toMatchObject({ status: "superseded" });
    expect(await entryAt(old.superseded_by ?? "")).toMatchObject({
      body: "The owner judges the spec on any phone.",
      status: "active",
      confirmed: true,
    });
    await page.context().close();
  });

  it("shows each knowledge revision in the item's activity with its reason", async () => {
    const page = await open(cookie, itemPage());
    await page.getByText(`changed ${spec}: Any phone.`, { exact: false }).first().waitFor();
    await page.context().close();
  });
});
