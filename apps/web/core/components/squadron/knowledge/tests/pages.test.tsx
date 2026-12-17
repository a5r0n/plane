/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TInbox, TPage } from "../types";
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
    expect(scrolled.mock.calls).toEqual([[address]]);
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
    await userEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    expect(api.confirm).toHaveBeenCalledWith("acme", "charter#R2");
    await waitFor(() => expect(api.page).toHaveBeenCalledTimes(3));
  });

  it("says where a fact is from, next to its Confirm", async () => {
    const from = { item: null, comment: null, step: null, source: "The console, see charter#R2" };
    openAt("charter#R1", { doc: doc([entry({ kind: "fact", confirmed: false, from })]), owner: true });
    const card = await screen.findByRole("article");
    expect(card.textContent).toContain("Where it's from: The console, see charter#R2");
    expect(within(card).getByRole("link", { name: "charter#R2" })).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Confirm" })).toBeTruthy();
  });

  it("shows why a Confirm was refused", async () => {
    openAt("charter", { doc: doc([entry({ confirmed: false })]), owner: true });
    api.confirm.mockRejectedValue({ error: "only an owner account confirms" });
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
    const inbox = await screen.findByRole("link", { name: "Inbox: 2 waiting on you" });
    expect(inbox.getAttribute("href")).toBe("/acme/knowledge/inbox/");
    expect(api.index).toHaveBeenCalledWith("acme", "p1");
    expect(screen.getAllByRole("heading", { level: 2 }).map((one) => one.textContent)).toEqual([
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
