/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button } from "@plane/propel/button";
import { cn } from "@plane/utils";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useLocation } from "react-router";
import { EditForm } from "../spec/entry-row";
import { addressPath, itemPath } from "./addresses";
import { AddressLink, LINK, LinkedText, wide } from "./linked-text";
import { Markdown } from "./markdown";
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

/** Scrolls to the entry a link names, once the long entries around it are folded, and again each time it's followed. */
function useScrollTo(marked: boolean, id: string) {
  const { key } = useLocation();
  const element = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!marked) return;
    // the folds are drawn before the next frame, but after this effect
    const frame = requestAnimationFrame(() => element.current?.scrollIntoView({ block: "start" }));
    return () => cancelAnimationFrame(frame);
  }, [marked, id, key]);
  return element;
}

export function EntryCard({ entry, marked = false, canConfirm = false, onConfirmed }: Props) {
  const { workspaceSlug = "" } = useParams();
  const card = useScrollTo(marked, entry.id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
      <Markdown text={entry.body} className="text-primary" />
      {entry.reason && <Markdown lead="Why:" text={entry.reason} className="text-tertiary" />}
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
            className={cn(LINK, wide(entry.from.item))}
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
  open: boolean;
  onToggle: () => void;
  canConfirm: boolean;
  onChanged: () => unknown;
};

const LINES = 3;

/** Whether text needs more than three lines at the width it has. It is drawn whole to measure it, before it's shown. */
function useLong(open: boolean, text: string) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [measured, setMeasured] = useState({ at: "", long: false });
  const at = `${width} ${text}`;

  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const watch = new ResizeObserver(() => setWidth(element.clientWidth));
    setWidth(element.clientWidth);
    watch.observe(element);
    return () => watch.disconnect();
  }, []);

  useLayoutEffect(() => {
    const element = box.current;
    if (open || !element || measured.at === at) return;
    const line = parseFloat(getComputedStyle(element).lineHeight) || 20;
    // short of a fourth line, which leaves room for the gaps between three
    setMeasured({ at, long: element.clientHeight >= (LINES + 1) * line });
  }, [open, at, measured.at]);

  return { box, long: !open && measured.at === at && measured.long };
}

/** An entry as its words, or as a title and a hint when they are long, with its key faint at the side. A tap shows all
 * of it with its address, kind, source and actions. */
export function EntryRow({ entry, marked, open, onToggle, canConfirm, onChanged }: RowProps) {
  const { workspaceSlug = "" } = useParams();
  const row = useScrollTo(marked, entry.id);
  const { box, long } = useLong(open, entry.body);
  const [fixing, setFixing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const doc = entry.address.split("#")[0];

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
          // nor does marking its words, to copy them
          const marking = !!window.getSelection()?.toString();
          if (!marking && !(event.target as HTMLElement).closest("a, button")) onToggle();
        }}
      >
        <span className="flex w-3 shrink-0 justify-center pt-2">{!entry.confirmed && <Unconfirmed />}</span>
        <div className="min-w-0 flex-1 py-2">
          <div ref={box}>
            <Markdown text={entry.body} shape={long ? "folded" : undefined} />
          </div>
        </div>
        <button
          type="button"
          aria-expanded={open}
          aria-label={`${entry.key}: ${open ? "close" : "open"} its details`}
          className="font-mono flex min-h-11 min-w-11 shrink-0 items-start justify-end px-2 py-2 text-12 text-placeholder"
          onClick={onToggle}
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
      {entry.reason && <Markdown lead="Why:" text={entry.reason} className="text-tertiary" />}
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
            className={cn(LINK, wide(entry.from.item))}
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
  const [opened, setOpened] = useState(() => new Set(marked ? [marked] : []));
  const visit = `${useLocation().key} ${marked}`;
  const [last, setLast] = useState(visit);
  if (visit !== last) {
    // a link to an entry of the doc already shown: open it in the same drawing, before the scroll
    setLast(visit);
    if (marked) setOpened((now) => new Set(now).add(marked));
  }
  const toggle = (address: string) =>
    setOpened((now) => {
      const next = new Set(now);
      if (!next.delete(address)) next.add(address);
      return next;
    });
  const all = entries.every(({ address }) => opened.has(address));

  const parts = sections.map((section) => {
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
            open={opened.has(entry.address)}
            onToggle={() => toggle(entry.address)}
            canConfirm={canConfirm}
            onChanged={onConfirmed}
          />
        ))}
      </div>
    );
  });
  return (
    <>
      {entries.length > 0 && (
        <div className="flex items-center gap-3 text-13 text-tertiary">
          <span className="flex-1">
            {entries.length} {entries.length === 1 ? "entry" : "entries"}
          </span>
          <Button
            variant="secondary"
            className={ACTION}
            onClick={() => setOpened(new Set(all ? [] : entries.map(({ address }) => address)))}
          >
            {all ? "Close all" : "Open all"}
          </Button>
        </div>
      )}
      {parts}
    </>
  );
}
