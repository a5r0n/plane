/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import useSWR from "swr";
import { inboxPath } from "./addresses";
import { Entries } from "./entry";
import { GoThrough, WaitsOnYou } from "./go-through";
import { AddressLink, LinkedText } from "./linked-text";
import { Chip, Column, Notice, Section } from "./parts";
import { knowledge, refusal } from "./service";
import type { TDocRow, TFeatureRow } from "./types";

const GROUPS: [string, string[]][] = [
  ["Charter", ["charter"]],
  ["Profiles", ["project_profile", "repo_profile"]],
  ["Active designs", ["design"]],
  ["References", ["reference"]],
];

function FeatureTree({ features, parent = null }: { features: TFeatureRow[]; parent?: string | null }) {
  const known = new Set(features.map(({ slug }) => slug));
  // one whose parent was removed sits at the top
  const here = features.filter((row) => (row.parent && known.has(row.parent) ? row.parent : null) === parent);
  if (!here.length) return null;
  return (
    <ul className={parent ? "ml-3 border-l border-subtle pl-3" : undefined}>
      {here.map((row) => (
        <li key={row.slug}>
          <div className="flex min-h-11 min-w-0 flex-wrap items-center gap-2 py-1 text-13 md:min-h-8">
            <AddressLink address={row.address}>{row.name}</AddressLink>
            <Chip>{row.status}</Chip>
            {row.summary && <span className="min-w-0 break-words text-tertiary">{row.summary}</span>}
          </div>
          <FeatureTree features={features} parent={row.slug} />
        </li>
      ))}
    </ul>
  );
}

function DocRow({ row }: { row: TDocRow }) {
  return (
    <li className="flex min-h-11 min-w-0 flex-wrap items-center gap-2 py-1 text-13 md:min-h-8">
      <AddressLink address={row.address}>{row.title}</AddressLink>
      <span className="text-12 break-all text-tertiary">{row.address}</span>
      {row.summary && <span className="min-w-0 break-words text-tertiary">{row.summary}</span>}
    </li>
  );
}

const waitingText = (owner: boolean, waiting: { owner: number; review: number }) =>
  [
    waiting.owner && `${waiting.owner} waiting on ${owner ? "you" : "the owner"}`,
    waiting.review && `${waiting.review} waiting on a review`,
  ]
    .filter(Boolean)
    .join(", ") || "nothing is waiting";

/** A project's knowledge: its product doc and features, then the docs that govern it. */
export function KnowledgeIndex() {
  const { workspaceSlug = "", projectId = "" } = useParams();
  const [walking, setWalking] = useState(false);
  const { data, error, mutate } = useSWR(["KNOWLEDGE_INDEX", workspaceSlug, projectId], ([, slug, project]) =>
    knowledge.index(slug, project)
  );
  if (!data)
    return (
      <Column>
        <Notice>{error ? refusal(error) : "Loading…"}</Notice>
      </Column>
    );
  const entries = data.product?.entries ?? [];
  const unconfirmed = entries.filter((entry) => !entry.confirmed).length;
  const waits = unconfirmed > 0 || data.waiting.owner > 0 || data.waiting.review > 0;
  return (
    <Column>
      {data.owner && waits ? (
        <WaitsOnYou inbox={data.waiting} unconfirmed={unconfirmed} onGoThrough={() => setWalking(true)} />
      ) : (
        <Link
          href={inboxPath(workspaceSlug)}
          className="flex min-h-11 items-center gap-2 rounded-md border border-subtle bg-layer-1 px-3 text-13 text-link-primary"
        >
          Inbox: {waitingText(data.owner, data.waiting)}
        </Link>
      )}
      {walking && <GoThrough entries={entries} onChanged={() => mutate()} onClose={() => setWalking(false)} />}
      <Section title="Product">
        {data.product ? (
          <>
            <AddressLink address={data.product.address} className="text-13" />
            {data.product.summary && <LinkedText text={data.product.summary} />}
            <Entries
              sections={data.product.sections}
              entries={data.product.entries}
              canConfirm={data.owner}
              onConfirmed={() => mutate()}
            />
          </>
        ) : (
          <Notice>This project has no product doc yet.</Notice>
        )}
      </Section>
      <Section title="Features">
        {data.features.length ? <FeatureTree features={data.features} /> : <Notice>No features yet.</Notice>}
      </Section>
      {GROUPS.map(([title, kinds]) => {
        const rows = data.docs.filter(({ kind }) => kinds.includes(kind));
        return (
          rows.length > 0 && (
            <Section key={title} title={title}>
              <ul>
                {rows.map((row) => (
                  <DocRow key={row.address} row={row} />
                ))}
              </ul>
            </Section>
          )
        );
      })}
    </Column>
  );
}
