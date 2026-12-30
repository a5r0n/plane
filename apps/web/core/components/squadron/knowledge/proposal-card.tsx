/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Button } from "@plane/propel/button";
import { FinishForm } from "../steps/track/finish-form";
import { AddressLink } from "./linked-text";
import { acceptable, Marks } from "./marks";
import { Chip } from "./parts";
import { RevisionBody } from "./revision";
import { refusal } from "./service";
import type { TDecision, TProposal } from "./types";

type Props = { proposal: TProposal; onDecide: (decision: TDecision) => Promise<unknown> };

/** One proposal. A refused decision says why and leaves the card. */
export function ProposalCard({ proposal, onDecide }: Props) {
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const decide = async (decision: TDecision) => {
    setBusy(true);
    setError("");
    try {
      await onDecide(decision);
    } catch (caught) {
      setError(refusal(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <article
      aria-label={`Proposal for ${proposal.address}`}
      className="flex min-w-0 flex-col gap-3 rounded-md border border-subtle bg-layer-1 p-3"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-13">
        <AddressLink address={proposal.address} className="min-w-0 font-medium" />
        {proposal.waits_on === "review" && <Chip>Waits on a review</Chip>}
      </div>
      <Marks proposal={proposal} />
      <RevisionBody revision={proposal} />
      {error && (
        <p role="alert" className="text-13 text-danger-primary">
          {error}
        </p>
      )}
      {proposal.can_decide &&
        (rejecting ? (
          <fieldset disabled={busy}>
            <FinishForm
              outcome="failed"
              label="Reject"
              onSubmit={(note) => void decide({ decision: "reject", note })}
              onCancel={() => setRejecting(false)}
            />
          </fieldset>
        ) : (
          <div className="flex gap-2">
            {acceptable(proposal) && (
              <Button className="h-11 px-4 md:h-8" disabled={busy} onClick={() => void decide({ decision: "accept" })}>
                Accept
              </Button>
            )}
            <Button variant="secondary" className="h-11 px-4 md:h-8" disabled={busy} onClick={() => setRejecting(true)}>
              Reject
            </Button>
          </div>
        ))}
    </article>
  );
}
