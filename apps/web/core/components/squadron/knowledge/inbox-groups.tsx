/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Button } from "@plane/propel/button";
import { FinishForm } from "../steps/track/finish-form";
import { changesOf } from "./changes";
import { AddressLink, LinkedText } from "./linked-text";
import { Markdown } from "./markdown";
import { acceptable, Marks } from "./marks";
import { ChangeView, RevisionBody } from "./revision";
import { refusal } from "./service";
import type { TDecision, TOperation, TProposal } from "./types";

const ACTION = "h-11 px-4 md:h-8";
const TICK = "flex min-h-11 min-w-0 cursor-pointer items-start gap-3 py-2";
const BOX = "mt-0.5 size-4 shrink-0";

/** Operations with their index, which is what an accept leaves out by. */
const numbered = (operations: TOperation[]) =>
  operations.map((operation, at) => ({ operation, at, key: `line ${at}` }));

export type TDecide = (id: string, decision: TDecision) => Promise<unknown>;

/** One operation as it reads: a new entry as its sentence with its reason, anything else as its changes. */
function OperationLine({ operation, doc }: { operation: TOperation; doc: string }) {
  if (operation.op === "add")
    return (
      <span className="flex min-w-0 flex-col gap-0.5">
        <Markdown text={String(operation.body ?? "")} />
        {operation.reason ? (
          <Markdown lead="Why:" text={String(operation.reason)} className="text-12 text-tertiary" />
        ) : null}
      </span>
    );
  return (
    <span className="flex min-w-0 flex-col gap-1">
      {changesOf(operation, doc).map((change) => (
        <ChangeView key={`${change.label} ${change.address ?? ""}`} change={change} />
      ))}
    </span>
  );
}

type GroupProps = {
  title: string;
  /** What the group holds, in a line. */
  about: string;
  proposals: TProposal[];
  onDecide: TDecide;
};

/** Proposals that need little reading: one Accept for every ticked one, and each can be left out. */
export function QuickGroup({ title, about, proposals, onDecide }: GroupProps) {
  const [unticked, setUnticked] = useState<string[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const decidable = proposals.filter((one) => one.can_decide);
  const ticked = decidable.filter((one) => !unticked.includes(one.id));
  const accepted = ticked.filter(acceptable);

  const run = async (decision: TDecision) => {
    setBusy(true);
    const refused: Record<string, string> = {};
    for (const one of decision.decision === "accept" ? accepted : ticked) {
      try {
        // one at a time: each decision changes the inbox the next one is read against
        // oxlint-disable-next-line no-await-in-loop
        await onDecide(one.id, decision);
      } catch (caught) {
        refused[one.id] = refusal(caught);
      }
    }
    setErrors(refused);
    setRejecting(false);
    setBusy(false);
  };

  return (
    <section aria-label={title} className="flex min-w-0 flex-col rounded-md border border-subtle bg-layer-1">
      <div className="flex min-w-0 flex-col gap-1 border-b border-subtle p-3">
        <h2 className="text-14 font-semibold text-primary">
          {title} · {proposals.length}
        </h2>
        <p className="text-13 text-secondary">{about}</p>
      </div>
      <ul className="flex min-w-0 flex-col px-3">
        {proposals.map((one) => {
          const line = (
            <span className="flex min-w-0 flex-1 flex-col gap-1 text-13 text-primary">
              <AddressLink address={one.address} className="text-12" />
              <Marks proposal={one} />
              {numbered(one.operations).map(({ operation, key }) => (
                <OperationLine key={key} operation={operation} doc={one.address} />
              ))}
              <span className="text-12 text-tertiary">
                <LinkedText text={one.reason} />
              </span>
              {errors[one.id] && (
                <span role="alert" className="text-12 text-danger-primary">
                  {errors[one.id]}
                </span>
              )}
            </span>
          );
          return (
            <li key={one.id} className="border-b border-subtle last:border-b-0">
              {one.can_decide ? (
                <label className={TICK}>
                  <input
                    type="checkbox"
                    className={BOX}
                    aria-label={`Include ${one.address}`}
                    checked={!unticked.includes(one.id)}
                    onChange={(event) =>
                      setUnticked((now) =>
                        event.target.checked ? now.filter((id) => id !== one.id) : [...now, one.id]
                      )
                    }
                  />
                  {line}
                </label>
              ) : (
                <div className="py-2">{line}</div>
              )}
            </li>
          );
        })}
      </ul>
      {decidable.length > 0 && (
        <div className="flex min-w-0 flex-col gap-2 border-t border-subtle p-3">
          {rejecting ? (
            <fieldset disabled={busy}>
              <FinishForm
                outcome="failed"
                label={`Reject ${ticked.length}`}
                onSubmit={(note) => void run({ decision: "reject", note })}
                onCancel={() => setRejecting(false)}
              />
            </fieldset>
          ) : (
            <div className="flex flex-wrap gap-2">
              {decidable.some(acceptable) && (
                <Button
                  className={ACTION}
                  disabled={busy || !accepted.length}
                  onClick={() => void run({ decision: "accept" })}
                >
                  {accepted.length === proposals.length ? `Accept all ${accepted.length}` : `Accept ${accepted.length}`}
                </Button>
              )}
              <Button
                variant="secondary"
                className={ACTION}
                disabled={busy || !ticked.length}
                onClick={() => setRejecting(true)}
              >
                Reject {ticked.length}
              </Button>
            </div>
          )}
          {ticked.length < decidable.length && (
            <p className="text-12 text-tertiary">Unticked ones stay in your inbox.</p>
          )}
        </div>
      )}
    </section>
  );
}

/** A proposal to read: each line ticked, with its reason. Accept applies the ticked lines; the rest go back. */
export function ReadCard({ proposal, onDecide }: { proposal: TProposal; onDecide: TDecide }) {
  const [unticked, setUnticked] = useState<number[]>([]);
  const [note, setNote] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const count = proposal.operations.length;
  const kept = count - unticked.length;
  const canAccept = acceptable(proposal);
  const blocked = busy || kept === 0 || (unticked.length > 0 && !note.trim());

  const decide = async (decision: TDecision) => {
    setBusy(true);
    setError("");
    try {
      await onDecide(proposal.id, decision);
    } catch (caught) {
      setError(refusal(caught));
    } finally {
      setBusy(false);
    }
  };

  const accept = () =>
    decide(
      unticked.length
        ? {
            decision: "accept",
            leave_out: proposal.operations.map((_, at) => at).filter((at) => unticked.includes(at)),
            note: note.trim(),
          }
        : { decision: "accept" }
    );

  return (
    <article
      aria-label={`Proposal for ${proposal.address}`}
      className="flex min-w-0 flex-col gap-3 rounded-md border border-subtle bg-layer-1 p-3"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-13">
        <AddressLink address={proposal.address} className="min-w-0 font-medium" />
        <span className="text-12 text-tertiary">
          {count} {count === 1 ? "line" : "lines"}
        </span>
      </div>
      <Marks proposal={proposal} />
      <ul className="flex min-w-0 flex-col">
        {numbered(proposal.operations).map(({ operation, at, key: id }) => {
          const line = (
            <span className="min-w-0 flex-1 text-13 text-primary">
              <OperationLine operation={operation} doc={proposal.address} />
            </span>
          );
          return (
            <li key={id} className="border-b border-subtle last:border-b-0">
              {canAccept ? (
                <label className={TICK}>
                  <input
                    type="checkbox"
                    className={BOX}
                    aria-label={`Include line ${at + 1}`}
                    checked={!unticked.includes(at)}
                    onChange={(event) =>
                      setUnticked((now) => (event.target.checked ? now.filter((i) => i !== at) : [...now, at]))
                    }
                  />
                  {line}
                </label>
              ) : (
                <div className="py-2">{line}</div>
              )}
            </li>
          );
        })}
      </ul>
      <RevisionBody revision={proposal} bare />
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
              onSubmit={(text) => void decide({ decision: "reject", note: text })}
              onCancel={() => setRejecting(false)}
            />
          </fieldset>
        ) : (
          <div className="flex min-w-0 flex-col gap-2">
            {canAccept && unticked.length > 0 && kept > 0 && (
              <textarea
                aria-label="Note for the lines left out"
                className="min-h-16 w-full rounded-md border border-subtle bg-layer-1 p-2 text-13 text-primary outline-none placeholder:text-placeholder"
                placeholder="Why these lines go back (required)"
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
            )}
            <div className="flex flex-wrap items-center gap-2">
              {canAccept && (
                <Button className={ACTION} disabled={blocked} onClick={() => void accept()}>
                  {unticked.length ? `Accept ${kept} of ${count}` : "Accept"}
                </Button>
              )}
              <Button variant="secondary" className={ACTION} disabled={busy} onClick={() => setRejecting(true)}>
                Reject
              </Button>
              {canAccept && unticked.length > 0 && (
                <span className="text-12 text-tertiary">Unticked lines go back with your note.</span>
              )}
            </div>
          </div>
        ))}
    </article>
  );
}
