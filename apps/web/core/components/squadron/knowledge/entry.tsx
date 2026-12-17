/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import { Button } from "@plane/propel/button";
import { cn } from "@plane/utils";
import { useParams } from "next/navigation";
import Link from "next/link";
import { itemPath } from "./addresses";
import { AddressLink, LinkedText } from "./linked-text";
import { Chip, words } from "./parts";
import { knowledge, refusal } from "./service";
import type { TEntry } from "./types";

type Props = {
  entry: TEntry;
  /** The entry the page was opened at: marked and scrolled to. */
  marked?: boolean;
  canConfirm?: boolean;
  onConfirmed?: () => unknown;
};

export function EntryCard({ entry, marked = false, canConfirm = false, onConfirmed }: Props) {
  const { workspaceSlug = "" } = useParams();
  const card = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (marked) card.current?.scrollIntoView({ block: "center" });
  }, [marked, entry.id]);

  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await knowledge.confirm(workspaceSlug, entry.address);
      await onConfirmed?.();
    } catch (caught) {
      setError(refusal(caught));
    } finally {
      setBusy(false);
    }
  };

  const active = entry.status === "active";
  return (
    <article
      ref={card}
      aria-label={entry.address}
      aria-current={marked || undefined}
      className={cn(
        "flex min-w-0 flex-col gap-1.5 rounded-md border p-3 text-13",
        marked ? "border-accent-strong bg-accent-subtle" : "border-subtle bg-layer-1"
      )}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-12">
        <AddressLink address={entry.address} className="min-w-0" />
        <span className="text-tertiary">{words(entry.kind)}</span>
        {entry.status === "retired" && <Chip tone="warning">Retired</Chip>}
        {entry.status === "superseded" && <Chip tone="warning">Replaced</Chip>}
        {active && (entry.confirmed ? <Chip>Confirmed</Chip> : <Chip tone="warning">Not confirmed</Chip>)}
      </div>
      {entry.superseded_by && (
        <p className="text-secondary">
          Replaced by <AddressLink address={entry.superseded_by} />
        </p>
      )}
      <div className="text-primary">
        <LinkedText text={entry.body} />
      </div>
      {entry.reason && (
        <div className="text-tertiary">
          Why: <LinkedText text={entry.reason} />
        </div>
      )}
      {entry.source?.target && (
        <div className="break-words text-tertiary">
          Source: <LinkedText text={entry.source.target} />
        </div>
      )}
      {entry.overrides && (
        <div className="text-tertiary">
          Overrides <AddressLink address={entry.overrides} />
        </div>
      )}
      {entry.from.source && (
        <div className="break-words text-tertiary">
          Where it&apos;s from: <LinkedText text={entry.from.source} />
        </div>
      )}
      {entry.from.item && (
        <div className="text-12 text-tertiary">
          From{" "}
          <Link
            href={itemPath(workspaceSlug, entry.from.item, entry.from.comment)}
            className="text-link-primary hover:underline"
          >
            {entry.from.item}
          </Link>
        </div>
      )}
      {error && (
        <p role="alert" className="text-danger-primary">
          {error}
        </p>
      )}
      {active && !entry.confirmed && canConfirm && (
        <Button
          variant="secondary"
          className="h-11 self-start px-4 md:h-8"
          disabled={busy}
          onClick={() => void confirm()}
        >
          Confirm
        </Button>
      )}
    </article>
  );
}

type EntriesProps = {
  sections: string[];
  entries: TEntry[];
  marked?: string;
  canConfirm: boolean;
  onConfirmed: () => unknown;
};

/** A doc's active entries, under its sections. */
export function Entries({ sections, entries, marked, canConfirm, onConfirmed }: EntriesProps) {
  return sections.map((section) => {
    const here = entries.filter((entry) => entry.section === section);
    if (!here.length) return null;
    return (
      <div key={section} className="flex min-w-0 flex-col gap-2">
        <h3 className="text-13 font-medium text-secondary">{section}</h3>
        {here.map((entry) => (
          <EntryCard
            key={entry.id}
            entry={entry}
            marked={entry.address === marked}
            canConfirm={canConfirm}
            onConfirmed={onConfirmed}
          />
        ))}
      </div>
    );
  });
}
