/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { LinkedText } from "./linked-text";
import { Chip } from "./parts";
import type { TProposal } from "./types";

/** Whether the server would take an Accept: nothing it changes has changed, and no newer proposal changes it too. */
export const acceptable = (proposal: TProposal) =>
  proposal.can_decide && !proposal.out_of_date && !proposal.overlaps?.some((other) => other.newer);

/** What the owner should know about a waiting proposal before deciding it; nothing when there is nothing. */
export function Marks({ proposal }: { proposal: TProposal }) {
  const { out_of_date: outOfDate, overlaps = [], replaces } = proposal;
  if (!outOfDate && !overlaps.length && !replaces) return null;
  return (
    <span className="flex min-w-0 flex-col items-start gap-1 text-12 text-secondary">
      {outOfDate && (
        <>
          <Chip tone="warning">Out of date</Chip>
          <span>What it changes has changed since, so it can&apos;t be accepted.</span>
        </>
      )}
      {overlaps.map((other) => (
        <span key={other.id} className="flex min-w-0 flex-col items-start gap-1">
          <Chip tone="warning">
            {other.newer ? "A newer proposal changes this too" : "An older proposal changes this too"}
          </Chip>
          <LinkedText
            text={`${other.on.join(", ")}: “${other.reason}” ${
              other.newer ? "Decide that one first." : "Decide this one first."
            }`}
          />
        </span>
      ))}
      {replaces && <span>Replaces an earlier proposal, which waits again if you reject this one.</span>}
    </span>
  );
}
