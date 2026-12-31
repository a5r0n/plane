/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/* oxlint-disable no-await-in-loop -- one page, one tap at a time */
import type { Page } from "playwright-core";
import { beforeAll, describe, expect, inject, it } from "vitest";
import { DESKTOP, expectFits, overflowIn, PHONE, sidewaysOverflow, useBrowser } from "../src/browser";
import { ApiClient, BrowserSession } from "../src/plane";
import { createWorkspace, type Workspace } from "../src/workspace";

type Revision = { id: string; status: string; waits_on: string | null; note: string };
type Item = { id: string; sequence_id: number };

const { cookie } = inject("stack");
const { open } = useBrowser();
let workspace: Workspace;
let owner: ApiClient;
let agent: ApiClient;
let item: Item;
let addresses: string[]; // the last entry of a doc of every form an API call can create

const rule = (section: string, body: string) => ({ op: "add", kind: "rule", section, body, reason: "It helps." });
const ref = (body: string) => ({ op: "add", kind: "text", section: "Content", body });

const propose = (address: string, reason: string, ...operations: object[]) =>
  agent.call<Revision>("POST", "knowledge/revisions/", { address, reason, operations });
const revision = (id: string) => owner.call<Revision>("GET", `knowledge/revisions/${id}/`);
const entryAt = (address: string) =>
  agent.call<{ body: string; confirmed: boolean; status: string; superseded_by: string | null }>(
    "GET",
    `knowledge/entries/?${new URLSearchParams({ address })}`
  );

/** Proposed by the agent, accepted by the owner over the API. */
const settle = async (address: string, ...operations: object[]) => {
  const { id, status } = await propose(address, "Setup.", ...operations);
  if (status === "proposed") await owner.call("POST", `knowledge/revisions/${id}/decide/`, { decision: "accept" });
  return id;
};

const path = (address: string) => `/${workspace.workspaceSlug}/knowledge/?address=${encodeURIComponent(address)}`;
const inbox = () => `/${workspace.workspaceSlug}/knowledge/inbox/`;
const marked = (page: Page) => page.locator('article[aria-current="true"]');
const card = (page: Page, text: string) =>
  page.getByRole("article", { name: /^Proposal for/ }).filter({ hasText: text });

/** The page shows this entry as the marked one, scrolled into the window. */
const expectOpened = async (page: Page, address: string) => {
  await page.waitForURL((url) => url.searchParams.get("address") === address);
  await expect.poll(() => marked(page).getAttribute("aria-label")).toBe(address); // the page may still show the last one
  await expect
    .poll(async () => {
      const box = await marked(page).boundingBox();
      const height = page.viewportSize()?.height ?? 0;
      return !!box && box.y >= 0 && box.y + box.height <= height;
    })
    .toBe(true);
};

beforeAll(async () => {
  workspace = await createWorkspace(new BrowserSession(cookie));
  owner = new ApiClient(workspace.apiKey, workspace.workspaceSlug);
  agent = new ApiClient(workspace.agentKey, workspace.workspaceSlug);
  item = await owner.call<Item>("POST", `projects/${workspace.projectId}/work-items/`, { name: "Cites them all" });
  const key = `E2E-${item.sequence_id}`;
  const docs: [string, string, object[]][] = [
    ["charter", "Rules", []],
    [`${key}/spec`, "Must hold", []],
    [`${key}/design`, "Rules and decisions", []],
    ["feature:E2E/steps", "Rules and decisions", [{ op: "feature", name: "Steps", status: "live" }]],
    ["repo:tool/profile", "Conventions", [{ op: "repo", kind: "system", add_projects: ["E2E"] }]],
    ["project:E2E/profile", "Board rules", []],
    ["project:E2E/product", "Rules and decisions", []],
    ["ref:glossary", "Content", []],
  ];
  // long enough that the last entry starts out of the window
  for (const [doc, section, first] of docs)
    await settle(doc, ...first, ...Array.from({ length: 20 }, (_, n) => rule(section, `Rule ${n + 1} of ${doc}.`)));
  await settle(`${key}/spec`, { op: "changes", add: ["feature:E2E/steps"] });
  addresses = docs.map(([doc]) => `${doc}#R20`);
}, 120_000);

describe("every form of address opens its entry", () => {
  /** Taps each address where `at` shows it, starting from `from` each time. */
  const tapEach = async (from: string, at: (page: Page) => ReturnType<Page["locator"]>) => {
    const page = await open(cookie, from);
    for (const address of addresses) {
      await at(page).getByRole("link", { name: address, exact: true }).first().click();
      await expectOpened(page, address);
      await page.goBack();
    }
  };

  it("from a doc page", async () => {
    await settle("ref:citations", ref(`These hold: ${addresses.join(", ")}.`));
    await tapEach(path("ref:citations"), (page) => page.getByRole("article", { name: "ref:citations#T1" }));
  });

  it("from an inbox card", async () => {
    const { id } = await propose("charter", "Names them again.", rule("Rules", `Again: ${addresses.join(" ")}`));
    await tapEach(inbox(), (page) => card(page, "Names them again."));
    await owner.call("POST", `knowledge/revisions/${id}/decide/`, { decision: "reject", note: "Only a test." });
  });

  it("from an item comment, inside code, bold and a link too", async () => {
    const wraps = [
      (text: string) => text,
      (text: string) => `<code>${text}</code>`,
      (text: string) => `<strong>${text}</strong>`,
      (text: string) => `<a href="https://elsewhere.example/">${text}</a>`,
    ];
    const html = addresses.map((address, n) => `<p>keeps ${wraps[n % wraps.length](address)}, as agreed</p>`).join("");
    const comments = `projects/${workspace.projectId}/work-items/${item.id}/comments/`;
    const comment = await agent.call<{ id: string }>("POST", comments, { comment_html: html });
    const browse = `/${workspace.workspaceSlug}/browse/E2E-${item.sequence_id}/`;
    const page = await open(cookie, browse);
    const opened: string[] = [];
    page.context().on("page", (other) => opened.push(other.url()));
    for (const address of addresses) {
      await page.locator(`#comment-${comment.id}`).getByText(address, { exact: true }).last().click();
      await expectOpened(page, address);
      await page.goBack();
    }
    expect(opened).toEqual([]); // the link around an address didn't open too
  });

  it("also when the entry is retired", async () => {
    await settle("ref:passing", ref("Soon gone."));
    await settle("ref:passing", { op: "retire", key: "T1" });
    const page = await open(cookie, path("ref:passing#T1"));
    await expectOpened(page, "ref:passing#T1");
    expect(await marked(page).innerText()).toMatch(/Retired[\s\S]*Soon gone\./);
  });
});

/** A table this many rows long. */
const tableOf = (count: number) =>
  `| Reason | Meaning |\n|---|---|\n${Array.from({ length: count }, (_, n) => `| r${n + 1} | It stops. |`).join("\n")}`;

describe("a link to an entry below long ones", () => {
  const doc = "ref:tall";
  const fits = `${doc}#T8`;
  const tall = `${doc}#T9`;
  const titles: Record<string, string> = { [fits]: "It fits", [tall]: "It is taller than the window" };

  // each one above folds to two lines once it's measured, so the page gets much shorter
  beforeAll(() =>
    settle(
      doc,
      ref(`See ${doc}#T8 and ${doc}#T9.`),
      ...Array.from({ length: 6 }, (_, n) => ref(`**Long ${n + 1}**\n\n${tableOf(20)}`)),
      ref(`**${titles[fits]}**\n\n${tableOf(8)}`),
      ref(`**${titles[tall]}**\n\n${tableOf(60)}`),
      ...Array.from({ length: 6 }, (_, n) => ref(`**After ${n + 1}**\n\n${tableOf(20)}`))
    )
  );

  /** The part of the page area, below the header, that these take up, in px from its top. */
  const within = (page: Page, address: string) =>
    marked(page).evaluate((entry, title) => {
      let area = entry.parentElement;
      while (area && getComputedStyle(area).overflowY !== "scroll") area = area.parentElement;
      const heading = [...entry.querySelectorAll("strong")].find((one) => one.textContent === title);
      if (!area || !heading) return null;
      const { top, height } = area.getBoundingClientRect();
      const from = (box: DOMRect) => ({ top: box.top - top, bottom: box.bottom - top });
      return { height, title: from(heading.getBoundingClientRect()), entry: from(entry.getBoundingClientRect()) };
    }, titles[address]);

  /** Where it is once it stops moving. */
  const settled = async (page: Page, address: string) => {
    await page.waitForURL((url) => url.searchParams.get("address") === address);
    await expect.poll(() => marked(page).getAttribute("aria-label")).toBe(address);
    await marked(page).getByRole("table").waitFor();
    let last = "";
    await expect
      .poll(
        async () => {
          const now = JSON.stringify(await within(page, address));
          const still = now === last;
          last = now;
          return still;
        },
        { interval: 300 }
      )
      .toBe(true);
    const at = await within(page, address);
    if (!at) throw new Error(`${address} shows no title`);
    return at;
  };

  /** Its title is in view, and all of it when it's no taller than the page area. */
  const expectShown = async (page: Page, address: string, how: string) => {
    const { height, title, entry } = await settled(page, address);
    expect(entry.bottom - entry.top > height, `${address} is taller than the page area`).toBe(address === tall);
    expect(title.top, how).toBeGreaterThanOrEqual(0);
    expect(title.bottom, how).toBeLessThanOrEqual(height);
    if (address === tall) return;
    expect(entry.top, how).toBeGreaterThanOrEqual(-1);
    expect(entry.bottom, how).toBeLessThanOrEqual(height + 1);
  };

  // Chromium holds what's in view still when something above it folds, and some browsers don't
  it.each([
    ["desktop", DESKTOP, fits, true],
    ["desktop", DESKTOP, tall, true],
    ["phone", PHONE, fits, true],
    ["phone", PHONE, tall, true],
    ["desktop", DESKTOP, fits, false],
    ["phone", PHONE, tall, false],
  ])("shows it from its title on: %s, %o, %s, scroll anchoring %s", async (_, viewport, address, anchoring) => {
    const page = await open(cookie, inbox(), viewport);
    if (!anchoring) {
      await page.addInitScript(() => {
        const sheet = new CSSStyleSheet(); // a <style> would go when React draws the head
        sheet.replaceSync("* { overflow-anchor: none }");
        document.adoptedStyleSheets = [sheet];
      });
    }
    await page.goto(path(address));
    await expectShown(page, address, "from its own address");

    await page.goto(path(`${doc}#T1`));
    const link = page.getByRole("article", { name: `${doc}#T1`, exact: true }).getByRole("link", { name: address });
    await link.click();
    await expectShown(page, address, "from a link in the same doc");
    await link.click(); // it's further up, so this scrolls away first
    await expectShown(page, address, "from the same link again");
    await page.goBack();
    await expect.poll(() => marked(page).getAttribute("aria-label")).toBe(`${doc}#T1`);
    await link.click(); // the page has it loaded by now
    await expectShown(page, address, "from the link after going back");
    await page.context().close();
  });
});

describe("long entries at phone width", () => {
  const code = "```";
  const word = "z".repeat(120);
  const bodies = [
    `**Two columns**\n\n| Field | Meaning |\n|---|---|\n| \`${word}\` | ${"Long words about it. ".repeat(8)}|`,
    `**Four columns**\n\n| Reason | When | Where | Sent |\n|---|---|---|---|\n| late | ${word} | charter#R1 | |`,
    `**A call**\n\n${code}json\n{ "link": "https://files.example/${word}" }\n${code}\n\nMore.\n\nAnd more.`,
    `**In a sentence**\n\nIt follows \`charter#R1\` and [it](https://docs.example/) for E2E-1, as https://docs.example/${word} says.\n\n${word}`,
    '**A picture**\n\n![A photo](https://pictures.example/a.png)\n\n<img src="https://pictures.example/b.png">\n\nMore.',
  ];
  // what the agent may add there itself never waits in the inbox, but a rule does
  const waits = (body: string) => rule("Rules", body);
  const doc = "ref:long";
  const row = (page: Page, n: number) => page.getByRole("article", { name: `${doc}#T${n}`, exact: true });

  beforeAll(() => settle(doc, ref("Short enough to show whole."), ...bodies.map(ref)));

  it("fit the screen closed, open one at a time and all open", async () => {
    const page = await open(cookie, path(doc), PHONE);
    const main = page.locator('[data-squadron="knowledge-page"]');
    await page.getByText("A table with 1 row", { exact: true }).first().waitFor();
    await row(page, 1).getByText("Short enough to show whole.").waitFor();
    expect(await main.locator("article :is(table, pre)").count()).toBe(0);
    await expectFits(main, "closed");
    const toInbox = await page.getByRole("link", { name: "Inbox", exact: true }).boundingBox();
    expect(Math.min(toInbox?.width ?? 0, toInbox?.height ?? 0)).toBeGreaterThanOrEqual(44);

    for (const [n, body] of bodies.entries()) {
      const entry = row(page, n + 2);
      await entry.getByText(body.split("**")[1], { exact: true }).click();
      await entry.getByRole("button", { name: "Copy address" }).waitFor();
      await expectFits(main, `open: ${body.slice(0, 20)}`);
      await entry.locator("button[aria-expanded]").click();
      await entry.getByRole("button", { name: "Copy address" }).waitFor({ state: "detached" });
    }

    await page.getByRole("button", { name: "Open all" }).click();
    await page.getByRole("button", { name: "Close all" }).waitFor();
    expect(await main.locator("article table").count()).toBe(2);
    await expectFits(main, "all open");

    // each row of the wide table is a block: the column's name beside the value, and no empty cell
    const cells = row(page, 3).locator("tbody td:visible");
    expect((await cells.allInnerTexts()).map((text) => text.replace(/\s+/g, " "))).toEqual([
      "late",
      `When ${word}`,
      "Where charter#R1",
    ]);
    const pre = row(page, 4).locator("pre");
    expect(await pre.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);

    await row(page, 5).getByRole("link", { name: "charter#R1" }).click();
    await expectOpened(page, "charter#R1");
    await page.context().close();
  });

  it("load nothing from an address in them, there or in the inbox", async () => {
    await propose("charter", "One more picture.", waits(bodies[4]));
    for (const [at, shown] of [
      [path(`${doc}#T6`), marked],
      [inbox(), (page: Page) => card(page, "One more picture.")],
    ] as const) {
      const page = await open(cookie, inbox());
      const asked: string[] = [];
      page.on("request", (request) => asked.push(new URL(request.url()).hostname));
      await page.goto(at);
      await shown(page).getByText('<img src="https://pictures.example/b.png">').waitFor();
      expect(await shown(page).locator("img").count()).toBe(0);
      expect(asked.length).toBeGreaterThan(0);
      expect(asked).not.toContain("pictures.example");
      await page.context().close();
    }
  });

  it("don't scroll the inbox sideways", async () => {
    await propose("charter", "Five long ones.", ...bodies.map(waits));
    const page = await open(cookie, inbox(), PHONE);
    const waiting = card(page, "Five long ones.");
    await waiting.locator("table").first().waitFor();
    expect(await overflowIn(waiting)).toEqual([]);
    expect(await sidewaysOverflow(page)).toEqual([]);
    await page.context().close();
  });
});

describe("the owner answers from the inbox", () => {
  it("accepts two proposals and rejects one with a note", async () => {
    const bodies = ["Answer within a day.", "Name the risk.", "Skip the tests."];
    const ids: string[] = [];
    for (const body of bodies) ids.push((await propose("charter", `Because: ${body}`, rule("Rules", body))).id);

    const page = await open(cookie, inbox());
    for (const body of bodies.slice(0, 2)) {
      await card(page, body).getByRole("button", { name: "Accept" }).click();
      await card(page, body).waitFor({ state: "detached" });
    }
    const refused = card(page, bodies[2]);
    await refused.getByRole("button", { name: "Reject" }).click();
    await refused.getByRole("textbox", { name: "Note" }).fill("Never skip them.");
    await refused.getByRole("button", { name: "Reject" }).click();
    await refused.waitFor({ state: "detached" });

    expect(await Promise.all(ids.map(revision))).toMatchObject([
      { status: "applied" },
      { status: "applied" },
      { status: "rejected", note: "Never skip them." },
    ]);
  });

  it("accepts a system repo with its first entry, which stays readable after it's replaced", async () => {
    const since = new Date(Date.now() - 60_000).toISOString();
    const first = "repo:cluster/profile#F1";
    const fact = {
      op: "add",
      kind: "fact",
      section: "Deploy",
      body: "It runs three nodes.",
      from_source: "Its console.",
    };
    const repo = { op: "repo", kind: "system", add_projects: ["E2E"] };
    const proposed = await propose("repo:cluster/profile", "It runs everything.", repo, fact);
    expect(proposed).toMatchObject({ status: "proposed", waits_on: "owner" });
    const profile = () => owner.call<{ anchor: object }>("GET", "knowledge/docs/?address=repo:cluster/profile");
    await expect(entryAt(first)).rejects.toThrow(/404 /);
    await expect(profile()).rejects.toThrow(/404 /);

    const page = await open(cookie, inbox());
    await card(page, fact.body).getByRole("button", { name: "Accept" }).click();
    await card(page, fact.body).waitFor({ state: "detached" });

    expect((await profile()).anchor).toMatchObject({ kind: "system", github: "", projects: ["E2E"] });
    expect(await entryAt(first)).toMatchObject({ body: fact.body, confirmed: true });
    await page.goto(path(first));
    await expectOpened(page, first);
    // a confirmed entry carries no mark
    await marked(page).getByText(fact.body).waitFor();
    expect(await marked(page).getByText("Not confirmed").count()).toBe(0);
    const query = new URLSearchParams({ since, field: "knowledge" });
    const feed = await agent.call<{ results: { new_identifier: string; project: string }[] }>(
      "GET",
      `activities/?${query}`
    );
    const rows = feed.results.filter((row) => row.new_identifier === proposed.id);
    expect(rows).toMatchObject([{ project: workspace.projectId }]);

    await settle("repo:cluster/profile", {
      op: "supersede",
      keys: ["F1"],
      body: "It runs five nodes.",
      from_source: "Its console.",
    });
    const second = "repo:cluster/profile#F2";
    expect(await entryAt(first)).toMatchObject({ body: fact.body, status: "superseded", superseded_by: second });
    await page.goto(path(first));
    await expectOpened(page, first);
    await marked(page).getByText(fact.body).waitFor();
    await marked(page).getByRole("link", { name: second }).click();
    await expectOpened(page, second);
  });
});

describe("the pages at phone width", () => {
  it("fit the screen, from the sidebar's Knowledge on", async () => {
    await propose("charter", "x".repeat(200), rule("Rules", `A long word: ${"y".repeat(300)}`));
    const index = `/${workspace.workspaceSlug}/projects/${workspace.projectId}/knowledge/`;
    const desktop = await open(cookie, `/${workspace.workspaceSlug}/projects/${workspace.projectId}/issues/`);
    const sidebar = desktop.getByRole("complementary", { name: "Main sidebar" });
    await sidebar.getByRole("link", { name: "Knowledge", exact: true }).click();
    await desktop.waitForURL((url) => url.pathname === index);

    for (const [at, shown] of [
      [index, "Features"],
      [path("charter"), "Revisions"],
      [path("feature:E2E/steps"), "Open items changing it"],
      [inbox(), "Waiting on the owner"],
    ]) {
      const page = await open(cookie, at, PHONE);
      await page.getByRole("heading", { name: shown }).waitFor();
      expect(await sidewaysOverflow(page), at).toEqual([]);
      await page.context().close();
    }
  });
});
