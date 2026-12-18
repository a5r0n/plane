/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useContext } from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { cn } from "@plane/utils";
import { addressPath, findAddresses } from "./addresses";

/** Inside it, links are 44px touch targets on a phone. */
export const TapTargets = createContext(false);
export const TAP =
  "inline-flex min-h-11 min-w-11 max-w-full items-center [overflow-wrap:anywhere] md:min-h-0 md:min-w-0";

/** The classes a link takes where it is: a touch target inside TapTargets. */
export const useTap = () => (useContext(TapTargets) ? TAP : "");

type LinkProps = { address: string; children?: ReactNode; className?: string };

/** A link to the page that opens an address. */
export function AddressLink({ address, children, className }: LinkProps) {
  const { workspaceSlug } = useParams();
  const tap = useTap();
  return (
    <Link
      href={addressPath(workspaceSlug ?? "", address)}
      className={cn("break-words text-link-primary hover:underline", tap, className)}
    >
      {children ?? address}
    </Link>
  );
}

/** Text as it was written, with every address in it a link. */
export function LinkedText({ text }: { text: string }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const { address, start, end } of findAddresses(text)) {
    parts.push(text.slice(last, start), <AddressLink key={start} address={address} />);
    last = end;
  }
  return (
    <span className="break-words whitespace-pre-wrap">
      {parts}
      {text.slice(last)}
    </span>
  );
}
