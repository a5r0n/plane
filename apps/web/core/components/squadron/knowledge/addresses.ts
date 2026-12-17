/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// The web side of plane/ext/knowledge/addresses.py; both are tested against the same sample texts.
const WORD = "\\p{L}\\p{N}_";
const NAME = "[A-Za-z0-9][A-Za-z0-9._-]*";
const SLUG = "[a-z0-9]+(?:-[a-z0-9]+)*";
const KEY = "[A-Z]+[1-9][0-9]*";
const NAMED = [
  `[${WORD}]+-[1-9][0-9]*/(?:spec|design)`,
  `feature:[${WORD}]+/${SLUG}`,
  `(?:repo|group):${NAME}/profile`,
  `project:[${WORD}]+/(?:profile|product)`,
  `ref:${SLUG}`,
].join("|");
// "charter" and "levels" are plain words too, so alone they stay text
const ENTRY = `(?:charter|levels|${NAMED})#${KEY}(?![${WORD}])`;
const DOC = `(?:${NAMED})(?![#/]|[:.-]?[${WORD}])`;
// the character before is matched, not looked behind at: older Safari can't parse a lookbehind
const FOUND = new RegExp(`(^|[^${WORD}/:#.-])(${ENTRY}|${DOC})`, "gu");

export type TFoundAddress = { address: string; start: number; end: number };

/** The addresses in running text, with their positions; not those inside a URL or a path. */
export const findAddresses = (text: string): TFoundAddress[] =>
  [...text.matchAll(FOUND)].map((match) => {
    const start = match.index + match[1].length;
    return { address: match[2], start, end: start + match[2].length };
  });

/** The page that opens an address of any form. */
export const addressPath = (slug: string, address: string) =>
  `/${slug}/knowledge/?address=${encodeURIComponent(address)}`;

/** Also in plane/ext/knowledge/notify.py, for the push. */
export const inboxPath = (slug: string) => `/${slug}/knowledge/inbox/`;

export const itemPath = (slug: string, item: string, comment?: string | null) =>
  `/${slug}/browse/${item}/${comment ? `#comment-${comment}` : ""}`;
