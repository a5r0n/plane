/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import Link from "next/link";
import { cn } from "@plane/utils";
// local imports
import type { TStep, TStepBlock } from "../steps/types";
import { endLabel } from "./helpers";

type Props = { step: TStep; workspaceSlug?: string };

const chipText = (block: TStepBlock, side: "waits" | "held") => {
  const end = endLabel(block.item.identifier, block.step);
  if (side === "waits") return block.open ? `waiting on ${end}` : `waited on ${end}`;
  return block.open ? `${end} waits on this` : `${end} waited on this`;
};

function Chip({ block, side, workspaceSlug }: { block: TStepBlock; side: "waits" | "held"; workspaceSlug?: string }) {
  const className = cn(
    "max-w-full truncate rounded-sm px-1.5 py-0.5 text-12",
    block.open ? "bg-layer-2 text-secondary" : "text-placeholder line-through"
  );
  const text = chipText(block, side);
  if (!workspaceSlug)
    return (
      <span className={className} title={block.item.name}>
        {text}
      </span>
    );
  return (
    <Link
      href={`/${workspaceSlug}/browse/${block.item.identifier}/`}
      className={cn(className, "hover:underline")}
      title={block.item.name}
    >
      {text}
    </Link>
  );
}

const key = (block: TStepBlock) => `${block.item.id}-${block.step?.id ?? "item"}`;

/** The step's blocks: what it waits on and what waits on it; closed ones struck through. */
export function StepBlockChips({ step, workspaceSlug }: Props) {
  const waits = step.blocked_by ?? [];
  const held = step.blocks ?? [];
  if (waits.length === 0 && held.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1" data-testid="step-blocks">
      {waits.map((block) => (
        <Chip key={`w-${key(block)}`} block={block} side="waits" workspaceSlug={workspaceSlug} />
      ))}
      {held.map((block) => (
        <Chip key={`h-${key(block)}`} block={block} side="held" workspaceSlug={workspaceSlug} />
      ))}
    </div>
  );
}
