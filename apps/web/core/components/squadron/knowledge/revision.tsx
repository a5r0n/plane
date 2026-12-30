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
import type { TChange } from "./changes";
import { AddressLink, LINK, LinkedText, wide } from "./linked-text";
import { Markdown } from "./markdown";
import type { TRevision } from "./types";

/** A revision's status, for people. */
export const LABELS: Record<TRevision["status"], string> = {
  proposed: "Proposed",
  applied: "Applied",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
  replaced: "Replaced",
};

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

function Side({ label, text, words }: { label: string; text: string | null; words?: boolean }) {
  return (
    <div className="min-w-0 flex-1 rounded-md bg-layer-2 p-2">
      <div className="text-11 text-tertiary">{label}</div>
      {text === null && <span className="text-tertiary">Nothing</span>}
      {text !== null && (words ? <Markdown text={text} /> : <LinkedText text={text} />)}
    </div>
  );
}

/** One change: a retirement struck through, a status as one line, anything else as Before and After. */
export function ChangeView({ change }: { change: TChange }) {
  const where = change.address && <AddressLink address={change.address} />;
  if (change.shape === "retire")
    return (
      <div className="flex min-w-0 flex-col gap-1">
        <div className="text-12 text-secondary">
          {change.label} {where}
        </div>
        <Markdown text={change.before ?? ""} className="text-secondary line-through" />
      </div>
    );
  if (change.shape === "status")
    return (
      <div className="min-w-0 break-words">
        <span className="text-secondary">{change.label}:</span> {change.before ?? "none"} → {change.after ?? "none"}
      </div>
    );
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="text-12 text-secondary">
        {change.label} {where}
      </div>
      <div className="flex min-w-0 flex-col gap-2 md:flex-row">
        <Side label="Before" text={change.before} words={change.words} />
        <Side label="After" text={change.after} words={change.words} />
      </div>
    </div>
  );
}

/** What a revision changes, why, and what caused it. */
type BodyProps = { revision: TRevision; /** Leave out the changes, shown elsewhere. */ bare?: boolean };

export const RevisionBody = observer(function RevisionBody({ revision, bare = false }: BodyProps) {
  const { workspaceSlug = "" } = useParams();
  const { getUserDetails } = useMember();
  const nameOf = (id: string | null) => (id && getUserDetails(id)?.display_name) || "someone";
  const { cause, challenge, item } = revision;
  const from = cause?.item ?? item;
  return (
    <div className="flex min-w-0 flex-col gap-3 text-13 text-primary">
      {!bare &&
        revision.operations.flatMap((operation, at) =>
          changesOf(operation, revision.address).map((change) => (
            <ChangeView key={`${at} ${change.label} ${change.address ?? ""}`} change={change} />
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
          <Markdown text={cause.quote} />
        </blockquote>
      )}
      <div className="text-12 text-tertiary">
        Proposed by {nameOf(revision.proposed_by)} on {day(revision.created_at)}
        {from && (
          <>
            , from{" "}
            <Link href={itemPath(workspaceSlug, from, cause?.comment)} className={cn(LINK, wide(from))}>
              {cause?.comment ? `a comment on ${from}` : from}
            </Link>
          </>
        )}
      </div>
      {revision.status !== "proposed" && (
        <div className="text-12 text-tertiary">
          {LABELS[revision.status]}
          {revision.decided_by ? ` by ${nameOf(revision.decided_by)}` : ""}
          {revision.decided_at ? ` on ${day(revision.decided_at)}` : ""}
          {revision.note && (
            <>
              : <LinkedText text={revision.note} />
            </>
          )}
          {revision.replaced_by && (
            <>
              , with{" "}
              <a href={`#revision-${revision.replaced_by}`} className={LINK}>
                a later proposal
              </a>
            </>
          )}
        </div>
      )}
    </div>
  );
});
