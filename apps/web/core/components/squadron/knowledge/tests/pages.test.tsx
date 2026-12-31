/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TInbox, TPage, TProposal } from "../types";
import { add, doc, entry, FORMS, openedBy, proposal, renderAt } from "./fixtures";

const api = vi.hoisted(() => ({
  index: vi.fn(),
  page: vi.fn(),
  inbox: vi.fn(),
  revisions: vi.fn(),
  decide: vi.fn(),
  confirm: vi.fn(),
}));
vi.mock("../service", async (original) => ({ ...(await original<object>()), knowledge: api }));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: (id: string) => (id === "u1" ? { display_name: "Ana" } : undefined) }),
}));

const { AddressPage } = await import("../address-page");
const { History } = await import("../history");
const { KnowledgeInbox } = await import("../inbox");
const { KnowledgeIndex } = await import("../index-page");

const scrolled = vi.fn();
beforeEach(() => {
  vi.resetAllMocks();
  // jsdom has no layout, so it lacks this
  Object.assign(window.HTMLElement.prototype, {
    scrollIntoView(this: HTMLElement) {
      scrolled(this.getAttribute("aria-label"));
    },
  });
  api.revisions.mockRejectedValue({ error: "Nothing found at that address" });
});
afterEach(cleanup);

/** Opens an entry's row, as a tap on its sentence does. */
const openRow = async (address: string) => {
  const row = await screen.findByRole("article", { name: address });
  await userEvent.click(within(row).getByRole("button", { expanded: false }));
  return row;
};

const openAt = (address: string, page: Partial<TPage>) => {
  api.page.mockResolvedValue({ address, owner: false, ...page });
  return renderAt(`/acme/knowledge/?address=${encodeURIComponent(address)}`, <AddressPage />);
};

describe("the address page", () => {
  it.each(FORMS)("opens %s from an entry's words", async (address) => {
    const { router } = openAt("charter", { doc: doc([entry({ address: "charter#R9", body: `As ${address} says.` })]) });
    await userEvent.click(await screen.findByRole("link", { name: address }));
    await waitFor(() => expect(openedBy(router)).toBe(address));
    expect(api.page).toHaveBeenLastCalledWith("acme", address);
  });

  it.each(FORMS)("marks %s and scrolls to it, and to no other", async (address) => {
    const [at, key] = address.split("#");
    const mine = entry({ address });
    const other = entry({ address: `${at}#${key}9` });
    openAt(address, { doc: doc([other, mine], { address: at }), entry: mine });
    expect((await screen.findByRole("article", { current: true })).getAttribute("aria-label")).toBe(address);
    await waitFor(() => expect(scrolled).toHaveBeenCalled());
    expect(scrolled.mock.calls).toEqual([[address]]);
  });

  it("opens it and scrolls to it again when its link is followed again", async () => {
    const mine = entry({ address: "charter#R1" });
    const other = entry({ address: "charter#R2", body: "As charter#R1 says." });
    openAt("charter#R1", { doc: doc([mine, other]), entry: mine });
    const row = await screen.findByRole("article", { current: true });
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(1));
    await userEvent.click(within(row).getByRole("button", { expanded: true }));
    expect(scrolled).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("link", { name: "charter#R1" }));
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(2));
    expect(within(row).getByRole("button", { expanded: true })).toBeTruthy();
  });

  it("opens a replaced entry with a link to its successor", async () => {
    const old = entry({ body: "Old words.", status: "superseded", superseded_by: "charter#R2" });
    const { router } = openAt("charter#R1", { doc: doc([entry({ address: "charter#R2" })]), entry: old, owner: true });
    const card = await screen.findByRole("article", { current: true });
    expect(within(card).getByText("Old words.")).toBeTruthy();
    expect(within(card).getByText("Replaced")).toBeTruthy();
    await userEvent.click(within(card).getByRole("link", { name: "charter#R2" }));
    await waitFor(() => expect(openedBy(router)).toBe("charter#R2"));
  });

  it("opens a retired entry, with no Confirm on it", async () => {
    const gone = entry({ status: "retired", confirmed: false });
    openAt("charter#R1", { doc: doc([]), entry: gone, owner: true });
    const card = await screen.findByRole("article", { current: true });
    expect(within(card).getByText("Retired")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  });

  it("says so when the entry never was", async () => {
    openAt("charter#R7", { doc: doc([entry()]), entry: null });
    expect(await screen.findByText(/charter#R7 doesn't exist/)).toBeTruthy();
    expect(scrolled).not.toHaveBeenCalled();
  });

  it("lets only an owner confirm, and only what isn't confirmed", async () => {
    const entries = [entry(), entry({ address: "charter#R2", confirmed: false })];
    openAt("charter", { doc: doc(entries) });
    await screen.findByText("Not confirmed");
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    cleanup();
    openAt("charter", { doc: doc(entries), owner: true });
    api.confirm.mockResolvedValue({});
    await openRow("charter#R1");
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    await openRow("charter#R2");
    await userEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    expect(api.confirm).toHaveBeenCalledWith("acme", "charter#R2");
    await waitFor(() => expect(api.page).toHaveBeenCalledTimes(3));
  });

  it("says where a fact is from, next to its Confirm", async () => {
    const from = { item: null, comment: null, step: null, source: "The console, see charter#R2" };
    openAt("charter", { doc: doc([entry({ kind: "fact", confirmed: false, from })]), owner: true });
    const card = await openRow("charter#R1");
    expect(card.textContent).toContain("Where it's from: The console, see charter#R2");
    expect(within(card).getByRole("link", { name: "charter#R2" })).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Confirm" })).toBeTruthy();
  });

  it("shows why a Confirm was refused", async () => {
    openAt("charter", { doc: doc([entry({ confirmed: false })]), owner: true });
    api.confirm.mockRejectedValue({ error: "only an owner account confirms" });
    await openRow("charter#R1");
    await userEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    expect((await screen.findByRole("alert")).textContent).toBe("only an owner account confirms");
  });

  it("lists a feature's open items and the doc's revisions", async () => {
    api.revisions.mockResolvedValue({
      results: [proposal({ status: "applied", decided_by: "u1" })],
      next_cursor: "",
      next_page_results: false,
    });
    openAt("feature:EP/steps", {
      doc: doc([], { address: "feature:EP/steps" }),
      items: [{ item: "EP-4", name: "Faster", state: "Doing" }],
    });
    expect((await screen.findByRole("link", { name: "EP-4 Faster" })).getAttribute("href")).toBe("/acme/browse/EP-4/");
    expect(await screen.findByText("Applied")).toBeTruthy();
    expect(api.revisions).toHaveBeenCalledWith("acme", "feature:EP/steps", undefined);
  });

  it("shows what is proposed for a doc that doesn't exist yet", async () => {
    api.page.mockRejectedValue({ error: "Doc not found" });
    api.revisions.mockResolvedValue({ results: [proposal()], next_cursor: "", next_page_results: false });
    renderAt("/acme/knowledge/?address=repo:db/profile", <AddressPage />);
    expect(await screen.findByText(/Nothing to show at repo:db\/profile/)).toBeTruthy();
    expect(await screen.findByText("Proposed")).toBeTruthy();
  });

  it("links a repo file to GitHub, and shows the levels", async () => {
    const file = { repo: "api", path: "src/a.py", url: "https://github.com/acme/api/blob/main/src/a.py" };
    openAt("repo:api:src/a.py", { file });
    expect((await screen.findByRole("link", { name: /GitHub/ })).getAttribute("href")).toBe(file.url);
    cleanup();
    const policy = { merge: [], knowledge: [{ id: "note", text: "facts", level: 1 }], reviewers: ["u1"] };
    openAt("levels", { levels: { policy } });
    expect(await screen.findByText("L1")).toBeTruthy();
    expect(screen.getByText("Ana")).toBeTruthy();
  });
});

const waiting = (results: TInbox["owner"]["results"] = []) => ({ total: results.length, results });

describe("the inbox", () => {
  const openInbox = (inbox: Partial<Record<keyof TInbox, TInbox["owner"]["results"]>>) => {
    api.inbox.mockResolvedValue({ owner: waiting(inbox.owner), review: waiting(inbox.review) });
    return renderAt("/acme/knowledge/inbox/", <KnowledgeInbox />);
  };

  it.each(FORMS)("opens %s from a card", async (address) => {
    const { router } = openInbox({ owner: [proposal({ operations: [add(`Follow ${address}.`)] })] });
    await userEvent.click(await screen.findByRole("link", { name: address }));
    await waitFor(() => expect(openedBy(router)).toBe(address));
  });

  it("puts the owner's first, then those waiting on a review, marked", async () => {
    openInbox({
      owner: [proposal()],
      review: [proposal({ id: "r2", address: "ref:terms", waits_on: "review", can_decide: false })],
    });
    const [first, second] = await screen.findAllByRole("article");
    expect(first.getAttribute("aria-label")).toBe("Proposal for charter");
    expect(within(second).getByText("Waits on a review")).toBeTruthy();
    expect(within(second).queryByRole("button")).toBeNull();
  });

  it("links the comment that caused it, with its words", async () => {
    const cause = { item: "EP-4", comment: "c1", step: null, quote: "Always say how." };
    openInbox({ owner: [proposal({ cause })] });
    const link = await screen.findByRole("link", { name: "a comment on EP-4" });
    expect(link.getAttribute("href")).toBe("/acme/browse/EP-4/#comment-c1");
    expect(screen.getByText("Always say how.")).toBeTruthy();
  });

  it("accepts, and takes the card away", async () => {
    openInbox({ owner: [proposal()] });
    api.decide.mockResolvedValue({});
    const button = await screen.findByRole("button", { name: "Accept" });
    api.inbox.mockResolvedValue({ owner: { total: 0, results: [] }, review: { total: 0, results: [] } });
    await userEvent.click(button);
    expect(api.decide).toHaveBeenCalledWith("acme", "r1", { decision: "accept" });
    expect(await screen.findByText("Nothing is waiting.")).toBeTruthy();
  });

  it("rejects only with a note", async () => {
    openInbox({ owner: [proposal()] });
    api.decide.mockResolvedValue({});
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    expect((screen.getByRole("button", { name: "Reject" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByRole("textbox", { name: "Note" }), "Not now.");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(api.decide).toHaveBeenCalledWith("acme", "r1", { decision: "reject", note: "Not now." });
  });

  it("keeps a refused card and says why", async () => {
    openInbox({ owner: [proposal()] });
    api.decide.mockRejectedValue({ error: "the doc changed: propose it again" });
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    expect((await screen.findByRole("alert")).textContent).toBe("the doc changed: propose it again");
    expect(screen.getByRole("article")).toBeTruthy();
  });
});

describe("a project's knowledge", () => {
  it("opens on the product and the feature tree, then the docs in order", async () => {
    const feature = { status: "live", summary: "" };
    const row = { title: "x", summary: "", status: "active" };
    api.index.mockResolvedValue({
      owner: true,
      waiting: { owner: 2, review: 0 },
      product: doc([entry({ address: "project:EP/product#D1", body: "It plans work." })]),
      features: [
        { ...feature, address: "feature:EP/blocks", slug: "blocks", name: "Blocks", parent: "steps" },
        { ...feature, address: "feature:EP/steps", slug: "steps", name: "Steps", parent: null },
        { ...feature, address: "feature:EP/lost", slug: "lost", name: "Lost", parent: "gone" },
      ],
      docs: [
        { ...row, address: "charter", kind: "charter" },
        { ...row, address: "group:sdks/profile", kind: "repo_profile" },
        { ...row, address: "EP-1/design", kind: "design" },
        { ...row, address: "ref:terms", kind: "reference" },
      ],
    });
    renderAt("/acme/projects/p1/knowledge/", <KnowledgeIndex />);
    const inbox = await screen.findByRole("link", { name: "Open inbox" });
    expect(inbox.getAttribute("href")).toBe("/acme/knowledge/inbox/");
    expect(api.index).toHaveBeenCalledWith("acme", "p1");
    expect(screen.getAllByRole("heading", { level: 2 }).map((one) => one.textContent)).toEqual([
      "Waits on you",
      "Product",
      "Features",
      "Charter",
      "Profiles",
      "Active designs",
      "References",
    ]);
    expect(screen.getByText("It plans work.")).toBeTruthy();
    const steps = screen.getByRole("link", { name: "Steps" }).closest("li") as HTMLElement;
    expect(within(steps).getByRole("link", { name: "Blocks" })).toBeTruthy();
    expect(within(steps).queryByRole("link", { name: "Lost" })).toBeNull();
    expect(screen.getByRole("link", { name: "Lost" })).toBeTruthy();
  });
});

describe("an entry at a glance", () => {
  it("shows only its sentence and key until it is opened", async () => {
    const one = entry({ address: "project:EP/product#F3", body: "It plans work.", confirmed: false, kind: "fact" });
    openAt("project:EP/product", { doc: doc([one], { address: "project:EP/product" }), owner: true });
    const row = await screen.findByRole("article", { name: "project:EP/product#F3" });
    expect(within(row).getByText("It plans work.")).toBeTruthy();
    expect(within(row).getByText("F3")).toBeTruthy();
    expect(within(row).queryByRole("link")).toBeNull();
    expect(within(row).queryByRole("button", { name: "Confirm" })).toBeNull();
    // the mark is a dot, named for a screen reader, not a badge
    expect(within(row).getByText("Not confirmed").className).toContain("sr-only");
    await openRow("project:EP/product#F3");
    expect(within(row).getByRole("link", { name: "project:EP/product#F3" })).toBeTruthy();
    expect(within(row).getByText("fact")).toBeTruthy();
    for (const name of ["Confirm", "Suggest a fix", "Copy address"])
      expect(within(row).getByRole("button", { name }).className).toContain("h-11");
    const history = within(row).getByRole("link", { name: "History" });
    expect(history.getAttribute("href")).toBe("/acme/knowledge/?address=project%3AEP%2Fproduct%23F3");
    expect(within(row).getByRole("button", { expanded: true }).className).toContain("min-h-11");
  });

  it("offers Confirm only to an owner, and Suggest a fix to anyone", async () => {
    openAt("charter", { doc: doc([entry({ confirmed: false })]) });
    await openRow("charter#R1");
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(screen.getByRole("button", { name: "Suggest a fix" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Waits on you" })).toBeNull();
  });
});

describe("a long entry", () => {
  const LONG =
    "**Why it fails**\n\n| Reason | When | Sent |\n|---|---|---|\n| late | after a day | yes |\n\nMore words.";
  const long = entry({ address: "charter#R1", body: LONG });
  const short = entry({ address: "charter#R2", body: "Say why." });
  // jsdom has no layout: an entry with a table is given four lines, any other one
  beforeEach(() => {
    vi.spyOn(window.HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.querySelector("table") ? 80 : 20;
    });
  });
  afterEach(() => vi.restoreAllMocks());

  it("shows its title and what's inside until it's tapped, and a short one shows whole", async () => {
    openAt("charter", { doc: doc([long, short]) });
    const row = await screen.findByRole("article", { name: "charter#R1" });
    expect(within(row).getByText("Why it fails")).toBeTruthy();
    expect(within(row).getByText("A table with 1 row, 1 paragraph")).toBeTruthy();
    expect(within(row).queryByRole("table")).toBeNull();
    expect(screen.getByText("Say why.")).toBeTruthy();
    await userEvent.click(within(row).getByText("Why it fails"));
    expect(within(row).getByRole("table")).toBeTruthy();
    expect(within(row).queryByText(/A table with/)).toBeNull();
  });

  it("opens with every other by one button, which then closes them", async () => {
    openAt("charter", { doc: doc([long, short]) });
    await userEvent.click(await screen.findByRole("button", { name: "Open all" }));
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Copy address" })).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Close all" }));
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Open all" })).toBeTruthy();
  });

  it("opens at a link to it, from an entry of the same doc too", async () => {
    const pages: Record<string, Partial<TPage>> = {
      charter: { doc: doc([long, entry({ address: "charter#R2", body: "See charter#R1." })]) },
    };
    pages["charter#R1"] = { ...pages.charter, entry: long };
    api.page.mockImplementation((_slug: string, address: string) =>
      Promise.resolve({ address, owner: false, ...pages[address] })
    );
    const { router } = renderAt("/acme/knowledge/?address=charter", <AddressPage />);
    await userEvent.click(await screen.findByRole("link", { name: "charter#R1" }));
    const row = await screen.findByRole("article", { current: true });
    expect(within(row).getByRole("table")).toBeTruthy();

    // closed, and linked to again from the page it's already on
    await userEvent.click(within(row).getByRole("button", { name: /close its details/ }));
    await act(() => router.navigate(-1));
    await waitFor(() => expect(screen.queryByRole("article", { current: true })).toBeNull());
    await userEvent.click(screen.getByRole("link", { name: "charter#R1" }));
    expect(within(await screen.findByRole("article", { current: true })).getByRole("table")).toBeTruthy();
  });

  it("holds its raw text when it's edited", async () => {
    openAt("charter", { doc: doc([long]) });
    const row = await openRow("charter#R1");
    await userEvent.click(within(row).getByRole("button", { name: "Suggest a fix" }));
    expect((within(row).getByRole("textbox", { name: "Text" }) as HTMLTextAreaElement).value).toBe(LONG);
  });

  it("is never folded in Go through them or the inbox", async () => {
    openAt("charter", { doc: doc([{ ...long, confirmed: false }]), owner: true });
    await userEvent.click(await screen.findByRole("button", { name: "Go through them" }));
    expect(within(screen.getByRole("region", { name: "Go through them" })).getByRole("table")).toBeTruthy();
    cleanup();
    api.inbox.mockResolvedValue({ owner: waiting([proposal({ operations: [add(LONG)] })]), review: waiting() });
    renderAt("/acme/knowledge/inbox/", <KnowledgeInbox />);
    expect(await screen.findByRole("table")).toBeTruthy();
  });
});

const index = (fields: object = {}) => ({
  owner: true,
  waiting: { owner: 6, review: 1, groups: { status: 1, retire: 2, read: 3 } },
  product: doc(
    [
      entry({ address: "project:EP/product#F1", body: "First.", confirmed: false }),
      entry({ address: "project:EP/product#F2", body: "Second.", confirmed: true }),
      entry({ address: "project:EP/product#F3", body: "Third.", confirmed: false }),
    ],
    { address: "project:EP/product", sections: ["Rules"] }
  ),
  features: [],
  docs: [],
  ...fields,
});

describe("the Waits on you box", () => {
  it("counts the inbox by group and this page's unconfirmed entries", async () => {
    api.index.mockResolvedValue(index());
    renderAt("/acme/projects/p1/knowledge/", <KnowledgeIndex />);
    const box = await screen.findByRole("region", { name: "Waits on you" });
    expect(box.textContent).toContain("6 proposals in your inbox");
    expect(box.textContent).toContain("1 status change, 2 retirements and 3 to read; 1 waiting on a review");
    expect(box.textContent).toContain("2 entries on this page are not confirmed");
    expect(within(box).getByRole("button", { name: "Go through them" }).className).toContain("h-11");
  });

  it("is only the owner's", async () => {
    api.index.mockResolvedValue(index({ owner: false }));
    renderAt("/acme/projects/p1/knowledge/", <KnowledgeIndex />);
    expect(await screen.findByRole("link", { name: /Inbox: 6 waiting on the owner/ })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Waits on you" })).toBeNull();
  });
});

describe("going through the unconfirmed entries", () => {
  it("walks them one at a time, with Confirm, Suggest a fix and Skip, and nothing that confirms many", async () => {
    api.index.mockResolvedValue(index());
    api.confirm.mockResolvedValue({});
    renderAt("/acme/projects/p1/knowledge/", <KnowledgeIndex />);
    await userEvent.click(await screen.findByRole("button", { name: "Go through them" }));
    const walk = screen.getByRole("region", { name: "Go through them" });
    expect(walk.textContent).toContain("1 of 2 not confirmed");
    expect(within(walk).getByText("First.")).toBeTruthy();
    expect(within(walk).getByText(/^project:EP\/product#F1$/)).toBeTruthy();
    expect(within(walk).queryByText("Second.")).toBeNull();
    expect(screen.getAllByRole("button", { name: /confirm/i }).map((one) => one.textContent)).toEqual(["Confirm"]);
    await userEvent.click(within(walk).getByRole("button", { name: "Skip" }));
    expect(walk.textContent).toContain("2 of 2 not confirmed");
    expect(within(walk).getByText("Third.")).toBeTruthy();
    await userEvent.click(within(walk).getByRole("button", { name: "Confirm" }));
    expect(api.confirm.mock.calls).toEqual([["acme", "project:EP/product#F3"]]);
    expect(within(walk).getByRole("button", { name: "Suggest a fix" })).toBeTruthy();
  });
});

const other = (id: string, newer: boolean) => ({ id, newer, on: ["charter#R1"], reason: `Reason of ${id}.` });

describe("a proposal that can't be accepted as it stands", () => {
  const show = (inbox: { owner?: TProposal[]; review?: TProposal[] }) => {
    api.inbox.mockResolvedValue({ owner: waiting(inbox.owner), review: waiting(inbox.review) });
    renderAt("/acme/knowledge/inbox/", <KnowledgeInbox />);
  };
  const older = { id: "old", overlaps: [other("new", true)] };
  const newer = { id: "new", overlaps: [other("old", false)] };
  const button = (card: HTMLElement, name: string | RegExp) => within(card).queryByRole("button", { name });

  it.each([
    ["to read", "owner"],
    ["waiting on a review", "review"],
  ] as const)("says it is out of date, with Reject and no Accept, on a card %s", async (_name, list) => {
    show({ [list]: [proposal({ out_of_date: true })] });
    const card = await screen.findByRole("article");
    expect(within(card).getByText("Out of date")).toBeTruthy();
    expect(button(card, /Accept/)).toBeNull();
    expect(within(card).queryByRole("checkbox")).toBeNull();
    expect(button(card, "Reject")).toBeTruthy();
  });

  it.each([
    ["to read", "owner"],
    ["waiting on a review", "review"],
  ] as const)("says on both of two on one entry which to decide first, on cards %s", async (_name, list) => {
    show({ [list]: [proposal(newer), proposal(older)] });
    const [first, second] = await screen.findAllByRole("article");
    expect(within(first).getByText("An older proposal changes this too")).toBeTruthy();
    expect(first.textContent).toContain("charter#R1: “Reason of old.” Decide this one first.");
    expect(button(first, "Accept")).toBeTruthy();
    expect(within(second).getByText("A newer proposal changes this too")).toBeTruthy();
    expect(second.textContent).toContain("charter#R1: “Reason of new.” Decide that one first.");
    expect(button(second, /Accept/)).toBeNull();
    expect(button(second, "Reject")).toBeTruthy();
  });

  it("is skipped by a group's Accept, and not by its Reject", async () => {
    const retire = (id: string, fields: Partial<TProposal> = {}) =>
      proposal({
        address: "charter",
        group: "retire",
        operations: [{ op: "retire", key: "R1", before: { R1: { body: "One." } }, touches: ["R1"] }],
        ...fields,
        id,
      });
    show({ owner: [retire("new", newer), retire("old", older), retire("gone", { out_of_date: true })] });
    api.decide.mockResolvedValue({});
    const group = await screen.findByRole("region", { name: "Retirements" });
    expect(within(group).getByText("Out of date")).toBeTruthy();
    expect(within(group).getByText("A newer proposal changes this too")).toBeTruthy();
    expect(button(group, "Reject 3")).toBeTruthy();
    await userEvent.click(within(group).getByRole("button", { name: "Accept 1" }));
    expect(api.decide.mock.calls).toEqual([["acme", "new", { decision: "accept" }]]);
  });

  it("leaves a group with nothing to accept only its Reject", async () => {
    show({ owner: [proposal({ group: "retire", out_of_date: true })] });
    const group = await screen.findByRole("region", { name: "Retirements" });
    expect(button(group, /Accept/)).toBeNull();
    expect(button(group, "Reject 1")).toBeTruthy();
  });

  it("says that a later version stands for an earlier one", async () => {
    show({ owner: [proposal({ replaces: "r0" })] });
    expect(await screen.findByText(/Replaces an earlier proposal, which waits again/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept" })).toBeTruthy();
  });

  it.each([
    ["withdrawn", "Withdrawn"],
    ["replaced", "Replaced"],
  ] as const)("shows in the history as %s once it is", async (status, label) => {
    const row = proposal({ status, waits_on: null, decided_by: "u1", decided_at: "2026-01-03T10:00:00Z" });
    api.revisions.mockResolvedValue({ results: [row], next_page_results: false, next_cursor: "" });
    renderAt("/acme/knowledge/?address=charter", <History address="charter" />);
    expect(await screen.findByText(label)).toBeTruthy();
    expect(screen.getByText(new RegExp(`^${label} by`))).toBeTruthy();
  });

  it("links to the one that replaced it, in the same history", async () => {
    const old = proposal({ id: "old", status: "replaced", waits_on: null, replaced_by: "new" });
    const results = [proposal({ id: "new", replaces: "old", reason: "Better." }), old];
    api.revisions.mockResolvedValue({ results, next_page_results: false, next_cursor: "" });
    renderAt("/acme/knowledge/?address=charter", <History address="charter" />);
    const link = await screen.findByText("a later proposal");
    const target = document.querySelector(link.getAttribute("href") ?? "");
    expect(target?.textContent).toContain("Better.");
  });
});

describe("the inbox in groups", () => {
  const status = (id: string, address: string) =>
    proposal({
      id,
      address,
      group: "status",
      operations: [{ op: "feature", status: "live", before: { status: "planned" }, touches: [] }],
    });
  const retire = proposal({
    id: "t1",
    address: "project:VR/profile",
    group: "retire",
    operations: [{ op: "retire", key: "F1", before: { F1: { body: "A test note." } }, touches: ["F1"] }],
  });
  const rules = proposal({
    id: "w1",
    group: "read",
    operations: [
      { ...add("Say why."), reason: "It helps." },
      { ...add("Say it twice."), reason: "Twice is clearer." },
    ],
  });
  const open = (owner: TInbox["owner"]["results"]) => {
    api.inbox.mockResolvedValue({ owner: waiting(owner), review: waiting() });
    return renderAt("/acme/knowledge/inbox/", <KnowledgeInbox />);
  };

  it("puts status changes first, then retirements, then what needs reading", async () => {
    open([rules, retire, status("s1", "feature:EP/steps")]);
    const groups = await screen.findAllByRole("region");
    expect(groups.map((one) => one.getAttribute("aria-label"))).toEqual(["Status changes", "Retirements"]);
    expect(within(groups[0]).getByText(/planned → live/)).toBeTruthy();
    expect(within(groups[1]).getByText("A test note.").closest(".line-through")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Read before you accept · 1" })).toBeTruthy();
    expect(within(groups[0]).getByRole("checkbox").closest("label")?.className).toContain("min-h-11");
  });

  it("accepts the ticked ones of a group, and keeps the others", async () => {
    open([status("s1", "feature:EP/steps"), status("s2", "feature:EP/paths")]);
    api.decide.mockResolvedValue({});
    const group = await screen.findByRole("region", { name: "Status changes" });
    await userEvent.click(within(group).getByRole("checkbox", { name: "Include feature:EP/paths" }));
    await userEvent.click(within(group).getByRole("button", { name: "Accept 1" }));
    expect(api.decide.mock.calls).toEqual([["acme", "s1", { decision: "accept" }]]);
  });

  it("says why a line of a group was refused, and keeps it", async () => {
    open([status("s1", "feature:EP/steps"), status("s2", "feature:EP/paths")]);
    api.decide.mockImplementation((_slug: string, id: string) =>
      id === "s2" ? Promise.reject({ error: "what it changes has changed" }) : Promise.resolve({})
    );
    const group = await screen.findByRole("region", { name: "Status changes" });
    await userEvent.click(within(group).getByRole("button", { name: "Accept all 2" }));
    expect((await screen.findByRole("alert")).textContent).toBe("what it changes has changed");
  });

  it("opens rules as sentences with their reasons, and sends the unticked lines back with a note", async () => {
    open([rules]);
    api.decide.mockResolvedValue({});
    const card = await screen.findByRole("article", { name: "Proposal for charter" });
    expect(within(card).getByText("Say it twice.")).toBeTruthy();
    expect(within(card).getByText("Twice is clearer.")).toBeTruthy();
    await userEvent.click(within(card).getByRole("checkbox", { name: "Include line 2" }));
    const accept = within(card).getByRole("button", { name: "Accept 1 of 2" }) as HTMLButtonElement;
    expect(accept.disabled).toBe(true);
    await userEvent.type(within(card).getByRole("textbox", { name: "Note for the lines left out" }), "Once is enough.");
    await userEvent.click(accept);
    expect(api.decide).toHaveBeenCalledWith("acme", "w1", {
      decision: "accept",
      leave_out: [1],
      note: "Once is enough.",
    });
  });
});
