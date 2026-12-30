/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { cn } from "@plane/utils";

export const words = (value: string) => value.replaceAll("_", " ");

/** The knowledge pages' column: one readable width, and no sideways scroll on a phone. */
export function Column({ children }: { children: ReactNode }) {
  return (
    <div
      data-squadron="knowledge-page"
      className="mx-auto flex w-full max-w-3xl min-w-0 flex-col gap-6 p-4 pb-20 md:p-6"
    >
      {children}
    </div>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-2">
      <h2 className="text-14 font-semibold text-primary">{title}</h2>
      {children}
    </section>
  );
}

export function Chip({ children, tone }: { children: ReactNode; tone?: "warning" }) {
  return (
    <span
      className={cn("shrink-0 rounded-sm border px-1.5 py-0.5 text-11", {
        "border-warning-primary bg-warning-subtle text-warning-primary": tone === "warning",
        "border-subtle bg-layer-1 text-tertiary": !tone,
      })}
    >
      {children}
    </span>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  return <p className="text-13 text-tertiary">{children}</p>;
}
