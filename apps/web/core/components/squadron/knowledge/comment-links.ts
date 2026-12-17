/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef } from "react";
import { Extension } from "@tiptap/core";
import type { Node } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import { useAppRouter } from "@/hooks/use-app-router";
import { addressPath, findAddresses } from "./addresses";

const CLASS = "squadron-address";
const linkOf = (event: Event) => (event.target as HTMLElement | null)?.closest?.<HTMLAnchorElement>(`a.${CLASS}`);

const linksIn = (doc: Node, slug: string) => {
  const found: Decoration[] = [];
  doc.descendants((node, at) => {
    if (!node.isTextblock) return true;
    // an inline leaf is one position long, so one character keeps text and positions in step
    const text = node.textBetween(0, node.content.size, undefined, "\ufffc");
    for (const { address, start, end } of findAddresses(text))
      found.push(
        Decoration.inline(at + 1 + start, at + 1 + end, {
          nodeName: "a",
          href: addressPath(slug, address),
          class: `${CLASS} text-link-primary underline`,
        })
      );
    return false;
  });
  return DecorationSet.create(doc, found);
};

/** Shows every address in a read-only comment as a link. Nothing is stored: the comment's text stays as written. */
export const addressLinks = (slug: string, open: (path: string) => void) =>
  Extension.create({
    name: "squadronAddressLinks",
    priority: 2000, // before the editor's own link handler, which would open a link around the address
    addProseMirrorPlugins: () => [
      new Plugin<DecorationSet>({
        key: new PluginKey("squadronAddressLinks"),
        state: {
          init: (_, { doc }) => linksIn(doc, slug),
          apply: (tr, links) => (tr.docChanged ? linksIn(tr.doc, slug) : links),
        },
        props: {
          decorations(state) {
            return this.getState(state);
          },
          handleClick: (_view, _pos, event) => !!linkOf(event),
          handleDOMEvents: {
            mouseover: (_view, event) => {
              // else the editor's preview of a link around the address opens over it
              if (linkOf(event)) event.stopPropagation();
              return false;
            },
            click: (_view, event) => {
              const link = linkOf(event);
              // a modified click is the browser's: a new tab or window
              if (!link || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
                return false;
              event.preventDefault();
              open(link.getAttribute("href") ?? "");
              return true;
            },
          },
        },
      }),
    ],
  });

/** One stable list per workspace: a new one would rebuild the editor. */
export const useAddressLinks = (slug: string) => {
  const router = useAppRouter();
  const latest = useRef(router);
  latest.current = router;
  return useMemo(() => [addressLinks(slug, (path) => latest.current.push(path))], [slug]);
};
