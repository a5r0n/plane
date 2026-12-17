/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { cn } from "@plane/utils";
import { useMember } from "@/hooks/store/use-member";
import { itemPath } from "./addresses";
import { changesOf } from "./changes";
import { AddressLink, LinkedText, useTap } from "./linked-text";
import type { TRevision } from "./types";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

function Side({ label, text }: { label: string; text: string | null }) {
  return (
    <div className="min-w-0 flex-1 rounded-md bg-layer-2 p-2">
      <div className="text-11 text-tertiary">{label}</div>
      {text === null ? <span className="text-tertiary">Nothing</span> : <LinkedText text={text} />}
    </div>
  );
}

/** What a revision changes, why, and what caused it. */
export const RevisionBody = observer(function RevisionBody({ revision }: { revision: TRevision }) {
  const { workspaceSlug = "" } = useParams();
  const { getUserDetails } = useMember();
  const tap = useTap();
  const nameOf = (id: string | null) => (id && getUserDetails(id)?.display_name) || "someone";
  const { cause, challenge, item } = revision;
  const from = cause?.item ?? item;
  return (
    <div className="flex min-w-0 flex-col gap-3 text-13 text-primary">
      {revision.operations.flatMap((operation, at) =>
        changesOf(operation, revision.address).map((change) => (
          <div key={`${at} ${change.label} ${change.address ?? ""}`} className="flex min-w-0 flex-col gap-1">
            <div className="text-12 text-secondary">
              {change.label} {change.address && <AddressLink address={change.address} />}
            </div>
            <div className="flex min-w-0 flex-col gap-2 md:flex-row">
              <Side label="Before" text={change.before} />
              <Side label="After" text={change.after} />
            </div>
          </div>
        ))
      )}
      <div>
        <span className="text-tertiary">Reason:</span> <LinkedText text={revision.reason} />
      </div>
      {challenge && (
        <div className="flex flex-col gap-1">
          <div>
            <span className="text-tertiary">Challenges</span>{" "}
            {challenge.rule ? <AddressLink address={challenge.rule} /> : "a rule"}
          </div>
          {challenge.why && <LinkedText text={`Why: ${challenge.why}`} />}
          {challenge.alternative && <LinkedText text={`Instead: ${challenge.alternative}`} />}
          {challenge.improves && <LinkedText text={`Improves: ${challenge.improves}`} />}
        </div>
      )}
      {cause?.quote && (
        <blockquote className="border-l-2 border-strong pl-2 text-secondary">
          <LinkedText text={cause.quote} />
        </blockquote>
      )}
      <div className="text-12 text-tertiary">
        Proposed by {nameOf(revision.proposed_by)} on {day(revision.created_at)}
        {from && (
          <>
            , from{" "}
            <Link
              href={itemPath(workspaceSlug, from, cause?.comment)}
              className={cn("text-link-primary hover:underline", tap)}
            >
              {cause?.comment ? `a comment on ${from}` : from}
            </Link>
          </>
        )}
      </div>
      {revision.status !== "proposed" && (
        <div className="text-12 text-tertiary">
          {revision.status === "applied" ? "Applied" : "Rejected"}
          {revision.decided_by ? ` by ${nameOf(revision.decided_by)}` : ""}
          {revision.decided_at ? ` on ${day(revision.decided_at)}` : ""}
          {revision.note && (
            <>
              : <LinkedText text={revision.note} />
            </>
          )}
        </div>
      )}
    </div>
  );
});
