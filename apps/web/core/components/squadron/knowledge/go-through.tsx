/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Button } from "@plane/propel/button";
import { EditForm } from "../spec/entry-row";
import { inboxPath } from "./addresses";
import { EntryFacts } from "./entry";
import { LinkedText } from "./linked-text";
import { knowledge, refusal } from "./service";
import type { TEntry, TGroupCounts } from "./types";

const ACTION = "h-11 px-4 md:h-8";

const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

/** "2 status changes, 1 retirement and 4 to read", leaving out the empty groups. */
export const groupsText = (groups: TGroupCounts) => {
  const parts = [
    groups.status && plural(groups.status, "status change"),
    groups.retire && plural(groups.retire, "retirement"),
    groups.read && `${groups.read} to read`,
  ].filter(Boolean) as string[];
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : (parts[0] ?? "");
};

type BoxProps = {
  /** What waits in the inbox; left out on a page that shows only the entries. */
  inbox?: { owner: number; review: number; groups?: TGroupCounts };
  unconfirmed: number;
  onGoThrough: () => void;
};

/** What on this page waits on the owner: the inbox, by group, and the entries nobody confirmed. */
export function WaitsOnYou({ inbox, unconfirmed, onGoThrough }: BoxProps) {
  const { workspaceSlug = "" } = useParams();
  if (!unconfirmed && !inbox?.owner && !inbox?.review) return null;
  return (
    <section
      aria-label="Waits on you"
      className="border-warning-primary flex min-w-0 flex-col gap-3 rounded-md border bg-warning-subtle p-3"
    >
      <h2 className="text-12 font-semibold tracking-wide text-warning-primary uppercase">Waits on you</h2>
      {inbox && (inbox.owner > 0 || inbox.review > 0) && (
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1">
            <div className="text-13 font-medium text-primary">{plural(inbox.owner, "proposal")} in your inbox</div>
            <div className="text-12 text-secondary">
              {[inbox.groups && groupsText(inbox.groups), inbox.review > 0 && `${inbox.review} waiting on a review`]
                .filter(Boolean)
                .join("; ")}
            </div>
          </div>
          <Link
            href={inboxPath(workspaceSlug)}
            className="flex h-11 items-center rounded-md border border-subtle bg-layer-1 px-4 text-13 text-primary md:h-8"
          >
            Open inbox
          </Link>
        </div>
      )}
      {unconfirmed > 0 && (
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1 text-13 font-medium text-primary">
            {plural(unconfirmed, "entry", "entries")} on this page {unconfirmed === 1 ? "is" : "are"} not confirmed
          </div>
          <Button className={ACTION} onClick={onGoThrough}>
            Go through them
          </Button>
        </div>
      )}
    </section>
  );
}

type WalkProps = { entries: TEntry[]; onChanged: () => unknown; onClose: () => void };

/** The page's unconfirmed entries, one at a time: Confirm, Suggest a fix or Skip. Never a whole section at once. */
export function GoThrough({ entries, onChanged, onClose }: WalkProps) {
  const { workspaceSlug = "" } = useParams();
  const [skipped, setSkipped] = useState<string[]>([]);
  const [fixing, setFixing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const left = entries.filter((entry) => !entry.confirmed && !skipped.includes(entry.address));
  const total = entries.filter((entry) => !entry.confirmed).length;
  const current = left[0];

  const next = () => {
    setError("");
    setFixing(false);
    setSkipped((now) => [...now, current.address]);
  };

  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await knowledge.confirm(workspaceSlug, current.address);
      await onChanged();
    } catch (caught) {
      setError(refusal(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label="Go through them"
      className="flex min-w-0 flex-col gap-3 rounded-md border border-strong bg-layer-1 p-3 text-13"
    >
      {current ? (
        <>
          <div className="text-12 text-tertiary">
            {total - left.length + 1} of {total} not confirmed
          </div>
          <p className="text-14 text-primary">
            <LinkedText text={current.body} />
          </p>
          {fixing ? (
            <EditForm
              entry={current}
              doc={current.address.split("#")[0]}
              onDone={async () => {
                await onChanged();
                next();
              }}
              onCancel={() => setFixing(false)}
            />
          ) : (
            <>
              <EntryFacts entry={current} />
              {error && (
                <p role="alert" className="text-danger-primary">
                  {error}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                <Button className={ACTION} disabled={busy} onClick={() => void confirm()}>
                  Confirm
                </Button>
                <Button variant="secondary" className={ACTION} disabled={busy} onClick={() => setFixing(true)}>
                  Suggest a fix
                </Button>
                <Button variant="secondary" className={ACTION} disabled={busy} onClick={next}>
                  Skip
                </Button>
              </div>
            </>
          )}
        </>
      ) : (
        <p className="text-primary">
          {skipped.length ? "Only skipped entries are left." : "Every entry is confirmed."}
        </p>
      )}
      <Button variant="ghost" className={`${ACTION} self-start`} onClick={onClose}>
        Close
      </Button>
    </section>
  );
}
