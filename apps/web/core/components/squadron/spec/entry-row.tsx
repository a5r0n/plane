/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Button } from "@plane/propel/button";
import { cn } from "@plane/utils";
import { itemPath } from "../knowledge/addresses";
import { AddressLink, LINK, wide } from "../knowledge/linked-text";
import { Markdown } from "../knowledge/markdown";
import { Chip, words } from "../knowledge/parts";
import { knowledge, refusal } from "../knowledge/service";
import type { TEntry } from "../knowledge/types";
import { Sheet } from "./sheet";

const FIELD =
  "w-full rounded-md border border-subtle bg-layer-1 p-2 text-13 text-primary outline-none placeholder:text-placeholder";
const ACTION = "h-11 px-4 md:h-8";

type Props = {
  entry: TEntry;
  /** The spec's address, which a proposal names. */
  doc: string;
  owner: boolean;
  narrow: boolean;
  open: boolean;
  onToggle: () => void;
  onChanged: () => unknown;
};

/** One entry on one line; a tap shows its reason, whether it's confirmed, and what the owner may do with it. */
export function EntryRow({ entry, doc, owner, narrow, open, onToggle, onChanged }: Props) {
  return (
    <li className="flex min-w-0 flex-col gap-2">
      {/* the button lies under the words, since a button can't hold the links in them */}
      <div className="relative flex min-h-11 w-full min-w-0 items-center gap-2 rounded-md px-2 text-13 text-primary hover:bg-layer-1 md:min-h-8">
        <button
          type="button"
          aria-expanded={open}
          aria-label={`${entry.key}: ${entry.body}`}
          className="absolute inset-0 rounded-md"
          onClick={onToggle}
        />
        <Markdown
          text={entry.body}
          shape="line"
          className="pointer-events-none relative flex-1 [&_a]:pointer-events-auto"
        />
        {!entry.confirmed && <Chip tone="warning">Not confirmed</Chip>}
      </div>
      {open && (
        <Sheet title={entry.address} narrow={narrow} onClose={onToggle}>
          <EntryDetail entry={entry} doc={doc} owner={owner} onChanged={onChanged} />
        </Sheet>
      )}
    </li>
  );
}

type DetailProps = { entry: TEntry; doc: string; owner: boolean; onChanged: () => unknown };

function EntryDetail({ entry, doc, owner, onChanged }: DetailProps) {
  const { workspaceSlug = "" } = useParams();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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

  if (editing) {
    return <EditForm entry={entry} doc={doc} onDone={onChanged} onCancel={() => setEditing(false)} />;
  }
  return (
    <article aria-label={entry.address} className="flex min-w-0 flex-col gap-2 text-13">
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-12">
        <AddressLink address={entry.address} className="min-w-0" />
        <span className="text-tertiary">{words(entry.kind)}</span>
        {entry.confirmed ? <Chip>Confirmed</Chip> : <Chip tone="warning">Not confirmed</Chip>}
      </div>
      <Markdown text={entry.body} className="text-primary" />
      <Markdown lead="Why:" text={entry.reason || "no reason is written."} className="text-tertiary" />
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
      {owner && (
        <div className="flex flex-wrap gap-2">
          {!entry.confirmed && (
            <Button variant="secondary" className={ACTION} disabled={busy} onClick={() => void confirm()}>
              Confirm
            </Button>
          )}
          <Button variant="secondary" className={ACTION} disabled={busy} onClick={() => setEditing(true)}>
            Edit
          </Button>
        </div>
      )}
    </article>
  );
}

type EditProps = { entry: TEntry; doc: string; onDone: () => unknown; onCancel: () => void };

/** The owner's change to an entry. New words replace the entry with a new one, as the server requires. */
export function EditForm({ entry, doc, onDone, onCancel }: EditProps) {
  const { workspaceSlug = "" } = useParams();
  const [body, setBody] = useState(entry.body);
  const [why, setWhy] = useState(entry.reason);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reworded = body.trim() !== entry.body;
  const rereasoned = why.trim() !== entry.reason;
  const blocked = !body.trim() || !reason.trim() || (!reworded && !rereasoned);

  const save = async () => {
    const operation = reworded
      ? { op: "supersede", keys: [entry.key], body: body.trim(), reason: why.trim() }
      : { op: "edit", key: entry.key, reason: why.trim() };
    setBusy(true);
    setError("");
    try {
      await knowledge.propose(workspaceSlug, { address: doc, reason: reason.trim(), operations: [operation] });
      await onDone();
    } catch (caught) {
      setError(refusal(caught));
      setBusy(false);
    }
  };

  return (
    <form
      aria-label={`Edit ${entry.address}`}
      className="flex min-w-0 flex-col gap-2 text-13"
      onSubmit={(event) => {
        event.preventDefault();
        if (!blocked) void save();
      }}
    >
      <label className="flex flex-col gap-1 text-secondary">
        Text
        <textarea className={cn(FIELD, "min-h-20")} value={body} onChange={(event) => setBody(event.target.value)} />
      </label>
      <label className="flex flex-col gap-1 text-secondary">
        Why
        <textarea className={cn(FIELD, "min-h-16")} value={why} onChange={(event) => setWhy(event.target.value)} />
      </label>
      <label className="flex flex-col gap-1 text-secondary">
        Reason for the change
        <textarea
          className={cn(FIELD, "min-h-11")}
          placeholder="Required"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </label>
      {reworded && <p className="text-12 text-tertiary">New text replaces {entry.address} with a new entry.</p>}
      {error && (
        <p role="alert" className="text-danger-primary">
          {error}
        </p>
      )}
      <fieldset disabled={busy} className="flex justify-end gap-2">
        <Button type="button" variant="ghost" className={ACTION} onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" className={ACTION} disabled={blocked}>
          Save
        </Button>
      </fieldset>
    </form>
  );
}
