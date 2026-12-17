/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { Button } from "@plane/propel/button";
import { BottomSheet } from "../steps/track/bottom-sheet";

type Props = { title: string; narrow: boolean; onClose: () => void; children: ReactNode };

/** A bottom sheet on a phone; on a wider screen, the same content in place. */
export function Sheet({ title, narrow, onClose, children }: Props) {
  if (narrow) {
    return (
      <BottomSheet title={title} onClose={onClose}>
        <div className="flex min-w-0 flex-col gap-3">{children}</div>
      </BottomSheet>
    );
  }
  return (
    <div
      role="region"
      aria-label={title}
      className="flex min-w-0 flex-col gap-3 rounded-md border border-subtle bg-layer-1 p-3"
    >
      {children}
      <Button variant="secondary" className="h-8 self-start px-3" onClick={onClose}>
        Close
      </Button>
    </div>
  );
}
