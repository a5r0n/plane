/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FORMS, openedBy, renderAt } from "./fixtures";

// the real comment card and the real editor; only the app's stores are stand-ins
vi.mock("@/hooks/store/use-member", () => ({ useMember: () => ({ getUserDetails: () => undefined }) }));
vi.mock("@/hooks/editor", () => ({
  useEditorConfig: () => ({ getEditorFileHandlers: () => ({ assetsUploadStatus: {}, validation: {} }) }),
  useEditorMention: () => ({ fetchMentions: vi.fn() }),
}));
vi.mock("@/hooks/use-parse-editor-content", () => ({ useParseEditorContent: () => ({ getEditorMetaData: vi.fn() }) }));
vi.mock("@/hooks/use-editor-flagging", () => ({
  useEditorFlagging: () => ({ liteText: { disabled: [], flagged: [] } }),
}));
vi.mock("@/components/editor/lite-text/toolbar", () => ({ IssueCommentToolbar: () => null }));
vi.mock("@/components/editor/lite-text/lite-toolbar", () => ({ LiteToolbar: () => null }));
vi.mock("@/components/editor/embeds/mentions", () => ({ EditorMentionsRoot: () => null }));
vi.mock("@plane/propel/emoji-reaction", () => ({ EmojiReactionButton: () => null, EmojiReactionPicker: () => null }));
vi.mock("@/components/comments/card/edit-form", () => ({ CommentCardEditForm: () => null }));
vi.mock("@/components/comments/comment-reaction", () => ({ CommentReactions: () => null }));
vi.mock("@plane/ui", () => ({ Avatar: () => null, Tooltip: ({ children }: { children: ReactNode }) => children }));

const { CommentCardDisplay } = await import("@/components/comments/card/display");

afterEach(cleanup);

const show = (html: string) => {
  const props = {
    activityOperations: { userReactions: () => [], reactionIds: () => ({}) },
    comment: { id: "c1", comment_html: html, created_at: "2026-01-02T10:00:00Z" },
    disabled: true,
    entityId: "i1",
    readOnlyEditorRef: { current: null },
    showAccessSpecifier: false,
    workspaceId: "w1",
    workspaceSlug: "acme",
  } as unknown as React.ComponentProps<typeof CommentCardDisplay>;
  return renderAt("/acme/browse/EP-1/", <CommentCardDisplay {...props} />);
};

describe("addresses in an item comment", () => {
  it.each(FORMS)("opens %s", async (address) => {
    const { router } = show(`<p>plan — keeps ${address}, as agreed.</p>`);
    fireEvent.click(await screen.findByText(address));
    await waitFor(() => expect(openedBy(router)).toBe(address));
  });

  it.each([
    ["code", "<p>keeps <code>charter#R1</code></p>"],
    ["a code block", "<pre><code>keeps charter#R1</code></pre>"],
    ["bold", "<p>keeps <strong>charter#R1</strong></p>"],
    ["partly bold", "<p>keeps charter<strong>#R1</strong></p>"],
    ["a link", '<p>keeps <a href="https://x.example/">charter#R1</a></p>'],
    ["a list", "<ul><li><p>charter#R1</p></li></ul>"],
  ])("opens one inside %s", async (_where, html) => {
    const { router, container } = show(html);
    await waitFor(() => expect(container.querySelector("a.squadron-address")).toBeTruthy());
    const links = [...container.querySelectorAll("a.squadron-address")];
    expect(links.map((link) => link.textContent).join("")).toBe("charter#R1");
    fireEvent.click(links.at(-1) as Element);
    await waitFor(() => expect(openedBy(router)).toBe("charter#R1"));
  });

  it("leaves a modified click to the browser", async () => {
    const { router } = show("<p>charter#R1</p>");
    const link = await screen.findByText("charter#R1");
    expect(link.getAttribute("href")).toBe("/acme/knowledge/?address=charter%23R1");
    link.addEventListener("click", (event) => event.preventDefault()); // jsdom can't navigate
    fireEvent.click(link, { ctrlKey: true });
    await new Promise((done) => setTimeout(done, 20));
    expect(router.state.location.pathname).toBe("/acme/browse/EP-1/");
  });

  it("keeps its hover from the preview of a link around it", async () => {
    const { container } = show('<p><a href="https://x.example/">see charter#R1</a></p>');
    await waitFor(() => expect(container.querySelector("a.squadron-address")).toBeTruthy());
    const hovered = vi.fn();
    container.addEventListener("mouseover", hovered);
    fireEvent.mouseOver(container.querySelector("a.squadron-address") as Element);
    expect(hovered).not.toHaveBeenCalled();
    fireEvent.mouseOver(screen.getByText("see"));
    expect(hovered).toHaveBeenCalled();
  });

  it("links nothing else", async () => {
    const { container } = show("<p>the charter, EP-12, and https://x.example/charter#R1</p>");
    await screen.findByText(/the charter/);
    expect(container.querySelector("a.squadron-address")).toBeNull();
  });
});
