/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { memo } from "react";
import type { ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import type { Components, Options } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "@plane/utils";
import { AddressLink, LINK, LinkedText, LinkWords, linkedParts } from "./linked-text";
import { asText, fold, lead as leadWith, link, oneLine } from "./markdown-tree";

type Marks = { node?: unknown; "data-address"?: string; "data-label"?: string; "data-wide"?: string };

const Heading = ({ children }: ComponentProps<"h1">) => <p className="font-medium text-primary">{children}</p>;

const COMPONENTS: Components = {
  a: ({ node: _node, href, children, className, "data-address": address }: ComponentProps<"a"> & Marks) =>
    address ? (
      <AddressLink address={address} className={className}>
        {children}
      </AddressLink>
    ) : (
      <a href={href} target="_blank" rel="noopener noreferrer" className={cn(LINK, className)}>
        <LinkWords>{children}</LinkWords>
      </a>
    ),
  code: ({ children }) => (
    <code className="font-mono rounded-sm bg-layer-3 px-1 py-0.5 text-12">
      {linkedParts(String(children).replace(/\n$/, ""))}
    </code>
  ),
  // tabIndex: the keyboard has no other way to scroll it
  pre: ({ children }) => (
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <pre
      tabIndex={0}
      className="font-mono overflow-x-auto overflow-y-hidden rounded-md bg-layer-3 p-2 text-12 [&_code]:p-0"
    >
      {children}
    </pre>
  ),
  strong: ({ children }) => <strong className="font-medium">{children}</strong>,
  ul: ({ children }) => <ul className="flex list-disc flex-col gap-1 pl-5">{children}</ul>,
  ol: ({ children, start }) => (
    <ol start={start} className="flex list-decimal flex-col gap-1 pl-5">
      {children}
    </ol>
  ),
  blockquote: ({ children }) => (
    <blockquote className="flex flex-col gap-2 border-l-2 border-strong pl-2">{children}</blockquote>
  ),
  hr: () => <hr className="border-subtle" />,
  h1: Heading,
  h2: Heading,
  h3: Heading,
  h4: Heading,
  h5: Heading,
  h6: Heading,
  table: ({ children, "data-wide": wide }: ComponentProps<"table"> & Marks) => (
    <div className="max-w-full overflow-x-auto overflow-y-hidden">
      <table
        className={cn("w-full border-collapse text-left", {
          "max-md:block max-md:[&_tbody]:block max-md:[&_thead]:hidden max-md:[&_tr]:block max-md:[&_tr]:py-1":
            wide !== undefined,
        })}
      >
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-layer-3">{children}</thead>,
  tr: ({ children }) => <tr className="border-b border-subtle">{children}</tr>,
  th: ({ children, className }) => <th className={cn("font-medium", className)}>{children}</th>,
  td: ({ children, className, "data-label": label }: ComponentProps<"td"> & Marks) => (
    <td className={className}>
      {label && (
        <span className="w-24 shrink-0 text-tertiary md:hidden">
          <LinkedText text={label} />
        </span>
      )}
      <div className="min-w-0">{children}</div>
    </td>
  ),
};

type Props = {
  text: string;
  /** A word before the first line, such as "Why:". */
  lead?: string;
  /** `folded` shows a title and a hint; `line` puts everything on one line. */
  shape?: "folded" | "line";
  className?: string;
};

/** An entry's words, formatted. Its HTML shows as text, nothing in it is loaded, and each address is a link. */
export const Markdown = memo(function Markdown({ text, lead, shape, className }: Props) {
  const plugins = [
    remarkGfm,
    asText,
    link(text),
    ...(shape === "folded" ? [fold] : []),
    ...(shape === "line" ? [oneLine] : []),
    ...(lead ? [leadWith(lead)] : []),
  ] as Options["remarkPlugins"];
  return (
    <div className={cn("min-w-0 break-words", shape === "line" ? "truncate" : "flex flex-col gap-2", className)}>
      {/* the tree holds only web and mail links by now, so none needs changing */}
      <ReactMarkdown remarkPlugins={plugins} components={COMPONENTS} urlTransform={(url) => url}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
