/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { findAddresses } from "./addresses";
import { wide } from "./linked-text";

/** The parts of a Markdown tree these plugins use. */
export type TNode = {
  type: string;
  value?: string;
  url?: string;
  lang?: string | null;
  children?: TNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
  data?: { hName?: string; hProperties?: Record<string, unknown> };
};

type TProcessor = { data: () => { micromarkExtensions?: unknown[] } };

/** Syntax that would hide text, load a file or guess at old plain entries: it stays text. */
export function asText(this: TProcessor) {
  const names = ["htmlFlow", "htmlText", "labelStartImage", "definition", "setextUnderline", "codeIndented"];
  // oxlint-disable-next-line oxc/no-this-in-exported-function -- a unified plugin gets its processor as `this`
  const data = this.data();
  data.micromarkExtensions = [...(data.micromarkExtensions ?? []), { disable: { null: names } }];
}

const text = (value: string): TNode => ({ type: "text", value });
const paragraph = (...children: TNode[]): TNode => ({ type: "paragraph", children });
const tagged = (hName: string, className: string, ...children: TNode[]): TNode => ({
  type: "emphasis",
  data: { hName, hProperties: { className } },
  children,
});

export const textIn = (node: TNode): string =>
  node.type === "break" ? "\n" : (node.value ?? (node.children ?? []).map(textIn).join(""));

const some = (node: TNode, test: (node: TNode) => boolean): boolean =>
  test(node) || (node.children ?? []).some((child) => some(child, test));

/** Text with its line breaks kept and every address in it a link. */
const linked = (value: string): TNode[] => {
  const lines = (part: string) =>
    part.split("\n").flatMap((line, at) => (at ? [{ type: "break" } as TNode] : []).concat(line ? text(line) : []));
  const nodes: TNode[] = [];
  let last = 0;
  for (const { address, start, end } of findAddresses(value)) {
    nodes.push(...lines(value.slice(last, start)), addressLink(address, [text(address)]));
    last = end;
  }
  return [...nodes, ...lines(value.slice(last))];
};

const addressLink = (address: string, children: TNode[]): TNode => ({
  type: "link",
  url: "",
  data: { hProperties: { "data-address": address, className: wide(children.map(textIn).join("")) } },
  children,
});

// a word breaks only where its column has no room left
const CELL = "p-2 align-top max-md:min-w-24 max-md:[overflow-wrap:anywhere]";
const BLOCK_CELL = `${CELL} max-md:px-0 max-md:py-1`;

/** Marks a table of three or more columns, and names each of its cells after its column, for a phone. */
const label = (table: TNode) => {
  const [head, ...rows] = table.children ?? [];
  const names = (head.children ?? []).map(textIn);
  const blocks = names.length > 2;
  if (blocks) table.data = { hProperties: { "data-wide": "" } };
  for (const row of [head, ...rows])
    (row.children ?? []).forEach((cell, at) => {
      const named = blocks && row !== head && (at > 0 || findAddresses(names[at]).length > 0);
      cell.data = {
        hProperties: {
          className: blocks
            ? `${BLOCK_CELL} ${textIn(cell).trim() ? "max-md:flex max-md:gap-3" : "max-md:hidden"}`
            : CELL,
          ...(named ? { "data-label": names[at] } : {}),
        },
      };
    });
};

/** Links the addresses in the tree and keeps its line breaks. An entry that Markdown would cut is drawn as plain text. */
export const link = (source: string) => () => (root: TNode) => {
  // a web address the parser found by itself has no position
  const written = ({ position, ...node }: TNode) =>
    position ? source.slice(position.start.offset, position.end.offset) : textIn(node);

  const walk = (node: TNode): TNode[] => {
    if (node.type === "text") return linked(node.value ?? "");
    if (node.type === "link") {
      const url = node.url ?? "";
      const [found] = findAddresses(url);
      // an address in the words keeps its own link, as anywhere else
      if (findAddresses(textIn(node)).length) return linked(written(node));
      if (found?.address === url) return [addressLink(url, node.children ?? [])];
      if (!/^(https?:|mailto:)/i.test(url)) return linked(written(node));
      node.data = { hProperties: { className: wide(textIn(node)) } };
      return [node];
    }
    if (node.type === "table") label(node);
    if (node.children) node.children = node.children.flatMap(walk);
    return [node];
  };

  const cut = some(
    root,
    (node) =>
      node.type === "footnoteDefinition" ||
      (node.type === "table" && node.children!.some((row) => row.children!.length > node.children![0].children!.length))
  );
  walk(root);
  if (cut || linksIn(root) < findAddresses(source).length) root.children = [paragraph(...linked(source))];
};

const linksIn = (node: TNode): number => {
  if (node.data?.hProperties?.["data-address"]) return 1;
  if (node.type === "code" || node.type === "inlineCode") return findAddresses(node.value ?? "").length;
  return (node.children ?? []).reduce((sum, child) => sum + linksIn(child), 0);
};

const count = (many: number, one: string, article = "a") => (many === 1 ? `${article} ${one}` : `${many} ${one}s`);

/** What these blocks are, such as "A table with 5 rows, 2 paragraphs". */
const describe = (blocks: TNode[]) => {
  const of = (...types: string[]) => blocks.filter(({ type }) => types.includes(type));
  const holding = (type: string, name: string, inside: string, less: number) => {
    const found = of(type);
    const [{ children = [] } = {} as TNode] = found;
    const size = children.length - less;
    return found.length === 1 ? `a ${name} with ${size} ${inside}${size === 1 ? "" : "s"}` : count(found.length, name);
  };
  const code = of("code").length;
  const paragraphs = of("paragraph", "heading").length;
  const quotes = of("blockquote").length;
  const said = [
    of("table").length && holding("table", "table", "row", 1),
    code && count(code, "code block"),
    of("list").length && holding("list", "list", "item", 0),
    quotes && count(quotes, "quote"),
    paragraphs && `${paragraphs} paragraph${paragraphs === 1 ? "" : "s"}`,
  ]
    .filter(Boolean)
    .join(", ");
  return said.charAt(0).toUpperCase() + said.slice(1);
};

/** The title an entry opens with, and what is left of its first paragraph: bold text that fills the first line, or
 * opens it as a phrase of its own. */
const titleOf = (first: TNode): { title: TNode[]; rest: TNode[] } | null => {
  if (first.type === "heading") return { title: first.children ?? [], rest: [] };
  const [bold, next, ...others] = first.type === "paragraph" ? (first.children ?? []) : [];
  if (bold?.type !== "strong") return null;
  const alone = !next || next.type === "break";
  if (!alone && !/[.:?!]$/.test(textIn(bold)) && !/^[.:]/.test(textIn(next))) return null;
  return { title: [bold], rest: next ? [next, ...others] : [] };
};

/** A long entry, closed: its title, or its first two lines, and a hint of what's inside. */
export const fold = () => (root: TNode) => {
  const [first, ...others] = root.children ?? [];
  if (!first) return;
  const found = titleOf(first);
  const inside = found ? [...(found.rest.length ? [first] : []), ...others] : [first, ...others];
  const shown = found
    ? [paragraph({ type: "strong", children: found.title.flatMap((one) => one.children ?? [one]) })]
    : first.type === "table"
      ? []
      : [{ type: "blockquote", data: { hName: "div", hProperties: { className: "line-clamp-2" } }, children: [first] }];
  const hint = describe(inside);
  root.children = [...shown, ...(hint ? [paragraph(tagged("span", "text-12 text-tertiary", text(hint)))] : [])];
};

/** Everything on one line, for a row that cuts it. */
export const oneLine = () => (root: TNode) => {
  const words = (node: TNode): TNode[] => {
    if (node.type === "break") return [text(" ")];
    if (node.type === "code") return [{ type: "inlineCode", value: node.value }];
    if (["paragraph", "heading", "tableCell"].includes(node.type))
      return [...(node.children ?? []).flatMap(words), text(" ")];
    if (["root", "list", "listItem", "blockquote", "table", "tableRow"].includes(node.type))
      return (node.children ?? []).flatMap(words);
    return node.type === "thematicBreak" ? [] : [node];
  };
  root.children = [paragraph(...words(root))];
};

/** Puts a faint word such as "Why:" at the start of the first line. */
export const lead = (word: string) => () => (root: TNode) => {
  const start = tagged("span", "text-tertiary", text(`${word} `));
  const [first] = root.children ?? [];
  if (first?.type === "paragraph") first.children = [start, ...(first.children ?? [])];
  else root.children = [paragraph(start), ...(root.children ?? [])];
};
