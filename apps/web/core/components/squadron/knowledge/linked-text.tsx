/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { cn } from "@plane/utils";
import { addressPath, findAddresses } from "./addresses";

/** A link in the text: on a phone its touch area is 44px high, and the lines keep their spacing. */
export const LINK = "text-link-primary hover:underline max-md:py-4";

/** Added to a link of few letters, to make its touch area 44px wide too. */
export const wide = (words: string) => (words.length < 8 ? "max-md:-my-4 max-md:inline-block max-md:min-w-11" : "");

/** A link's words, above the touch areas of the links on the lines around it. */
export const LinkWords = ({ children }: { children: ReactNode }) => (
  <span className="relative z-[1] [overflow-wrap:anywhere]">{children}</span>
);

type LinkProps = { address: string; children?: ReactNode; className?: string };

/** A link to the page that opens an address. */
export function AddressLink({ address, children, className }: LinkProps) {
  const { workspaceSlug } = useParams();
  return (
    <Link href={addressPath(workspaceSlug ?? "", address)} className={cn(LINK, !children && wide(address), className)}>
      <LinkWords>{children ?? address}</LinkWords>
    </Link>
  );
}

/** Text in parts, with every address in it a link. */
export const linkedParts = (text: string): ReactNode[] => {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const { address, start, end } of findAddresses(text)) {
    parts.push(text.slice(last, start), <AddressLink key={start} address={address} />);
    last = end;
  }
  return [...parts, text.slice(last)];
};

/** Text as it was written, with every address in it a link. */
export const LinkedText = ({ text }: { text: string }) => (
  <span className="break-words whitespace-pre-wrap">{linkedParts(text)}</span>
);
