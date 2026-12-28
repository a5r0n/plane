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
import { EditForm } from "../spec/entry-row";
import { addressPath, itemPath } from "./addresses";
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

/** The open dot of an entry nobody confirmed yet; the confirmed have none. */
export function Unconfirmed() {
  return (
    <span className="border-warning-primary mt-1.5 size-2.5 shrink-0 rounded-full border-[1.5px]">
      <span className="sr-only">Not confirmed</span>
    </span>
  );
}

const ACTION = "h-11 px-4 md:h-8";

type RowProps = {
  entry: TEntry;
  marked: boolean;
  canConfirm: boolean;
  onChanged: () => unknown;
};

/** An entry as its sentence, with its key faint at the side. A tap shows its address, kind, source and actions. */
export function EntryRow({ entry, marked, canConfirm, onChanged }: RowProps) {
  const { workspaceSlug = "" } = useParams();
  const row = useRef<HTMLElement>(null);
  const [open, setOpen] = useState(marked);
  const [fixing, setFixing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const doc = entry.address.split("#")[0];

  useEffect(() => {
    if (marked) row.current?.scrollIntoView({ block: "center" });
  }, [marked, entry.id]);

  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await knowledge.confirm(workspaceSlug, entry.address);
      await onChanged();
    } catch (caught) {
      setError(refusal(caught));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(entry.address);
      setCopied(true);
    } catch {
      setError("The address couldn't be copied: select it above.");
    }
  };

  return (
    <article
      ref={row}
      aria-label={entry.address}
      aria-current={marked || undefined}
      className={cn("min-w-0 border-b border-subtle", open && "my-1 rounded-md border bg-layer-1")}
    >
      {/* a tap anywhere on the line opens it, links aside; the key is its button for the keyboard */}
      {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions */}
      <div
        className="flex min-h-11 w-full min-w-0 cursor-pointer items-start gap-2 pl-2 text-13 text-primary"
        onClick={(event) => {
          if (!(event.target as HTMLElement).closest("a, button")) setOpen(!open);
        }}
      >
        <span className="flex w-3 shrink-0 justify-center pt-2">{!entry.confirmed && <Unconfirmed />}</span>
        <span className="min-w-0 flex-1 py-2">
          <LinkedText text={entry.body} />
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-label={`${entry.key}: ${open ? "close" : "open"} its details`}
          className="font-mono flex min-h-11 min-w-11 shrink-0 items-start justify-end px-2 py-2 text-12 text-placeholder"
          onClick={() => setOpen(!open)}
        >
          {entry.key}
        </button>
      </div>
      {open && (
        <div className="flex min-w-0 flex-col gap-2 px-2 pb-3 pl-7 text-13">
          {fixing ? (
            <EditForm
              entry={entry}
              doc={doc}
              onDone={async () => {
                setFixing(false);
                await onChanged();
              }}
              onCancel={() => setFixing(false)}
            />
          ) : (
            <>
              <EntryFacts entry={entry} />
              {error && (
                <p role="alert" className="text-danger-primary">
                  {error}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                {!entry.confirmed && canConfirm && (
                  <Button className={ACTION} disabled={busy} onClick={() => void confirm()}>
                    Confirm
                  </Button>
                )}
                <Button variant="secondary" className={ACTION} onClick={() => setFixing(true)}>
                  Suggest a fix
                </Button>
                <Button variant="secondary" className={ACTION} onClick={() => void copy()}>
                  {copied ? "Copied" : "Copy address"}
                </Button>
                <Link
                  href={addressPath(workspaceSlug, entry.address)}
                  className="flex h-11 items-center rounded-md border border-subtle px-4 text-13 text-secondary md:h-8"
                >
                  History
                </Link>
              </div>
            </>
          )}
        </div>
      )}
    </article>
  );
}

/** What an open entry says about itself: where it lives, what kind it is, why, and where it's from. */
export function EntryFacts({ entry }: { entry: TEntry }) {
  const { workspaceSlug = "" } = useParams();
  return (
    <>
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-12">
        <AddressLink address={entry.address} className="min-w-0" />
        <span className="text-tertiary">{words(entry.kind)}</span>
        <span className="text-tertiary">{entry.confirmed ? "confirmed" : "not confirmed"}</span>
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
    </>
  );
}

type EntriesProps = {
  sections: string[];
  entries: TEntry[];
  marked?: string;
  canConfirm: boolean;
  onConfirmed: () => unknown;
};

/** A doc's active entries, under its sections, each section with how many aren't confirmed. */
export function Entries({ sections, entries, marked, canConfirm, onConfirmed }: EntriesProps) {
  return sections.map((section) => {
    const here = entries.filter((entry) => entry.section === section);
    if (!here.length) return null;
    const open = here.filter((entry) => !entry.confirmed).length;
    return (
      <div key={section} className="flex min-w-0 flex-col">
        <div className="flex items-center gap-2 border-b border-subtle pb-1">
          <h3 className="flex-1 text-13 font-medium text-secondary">{section}</h3>
          {open > 0 && <span className="text-12 text-tertiary">{open} not confirmed</span>}
        </div>
        {here.map((entry) => (
          <EntryRow
            key={entry.id}
            entry={entry}
            marked={entry.address === marked}
            canConfirm={canConfirm}
            onChanged={onConfirmed}
          />
        ))}
      </div>
    );
  });
}
