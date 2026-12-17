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

type LinkProps = { address: string; children?: ReactNode; className?: string };

/** A link to the page that opens an address. */
export function AddressLink({ address, children, className }: LinkProps) {
  const { workspaceSlug } = useParams();
  return (
    <Link
      href={addressPath(workspaceSlug ?? "", address)}
      className={cn("break-words text-link-primary hover:underline", className)}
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
