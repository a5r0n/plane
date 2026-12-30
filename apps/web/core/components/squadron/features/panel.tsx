/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { ChevronDown } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { cn } from "@plane/utils";
import { itemPath } from "../knowledge/addresses";
import { AddressLink } from "../knowledge/linked-text";
import { Chip } from "../knowledge/parts";
import { knowledge } from "../knowledge/service";
import type { TFeaturesPanel, TItemRow } from "../knowledge/types";

type Props = { workspaceSlug: string; projectId: string; issueId: string };

/** The features an item changes, to read. On an epic, those that it and the items below it change. */
export function FeaturesPanel({ workspaceSlug, projectId, issueId }: Props) {
  const { data } = useSWR(
    ["FEATURES_PANEL", workspaceSlug, projectId, issueId],
    () => knowledge.featuresPanel(workspaceSlug, projectId, issueId),
    { shouldRetryOnError: false, revalidateOnFocus: false }
  );
  const [isOpen, setOpen] = useState(false);
  if (!data?.features.length) return null;
  const title = data.epic ? "Features its items change" : "Features";
  return (
    <section
      aria-label={title}
      data-squadron="features-panel"
      className="my-2 flex min-w-0 flex-col rounded-md border border-subtle"
    >
      <button
        type="button"
        aria-expanded={isOpen}
        className="flex min-h-11 w-full min-w-0 items-center gap-2 rounded-md px-3 text-left text-13 hover:bg-layer-1"
        onClick={() => setOpen(!isOpen)}
      >
        <span className="shrink-0 text-14 font-medium text-primary">{title}</span>
        <span className="min-w-0 flex-1 truncate text-tertiary">
          {!isOpen && data.features.map(({ name }) => name).join(", ")}
        </span>
        <ChevronDown className={cn("size-4 shrink-0 transition-transform", { "-rotate-90": !isOpen })} />
      </button>
      {isOpen && (
        <ul className="flex min-w-0 flex-col border-t border-subtle px-3 text-13">
          {data.features.map((feature) => (
            <FeatureRow key={feature.address} slug={workspaceSlug} feature={feature} epic={data.epic} />
          ))}
        </ul>
      )}
      {isOpen && data.without.length > 0 && (
        <div className="min-w-0 border-t border-subtle px-3 py-2 text-13 text-tertiary">
          Open items that name no feature:
          <Items slug={workspaceSlug} items={data.without} />
        </div>
      )}
    </section>
  );
}

type RowProps = { slug: string; feature: TFeaturesPanel["features"][number]; epic: boolean };

function FeatureRow({ slug, feature, epic }: RowProps) {
  const [isOpen, setOpen] = useState(false);
  const { address, name, status, summary, items } = feature;
  return (
    <li className="flex min-w-0 flex-col border-b border-subtle py-1 last:border-b-0">
      <div className="flex min-h-11 min-w-0 items-center gap-2 md:min-h-8">
        <div className="flex min-w-0 flex-1 flex-col md:flex-row md:items-baseline md:gap-2">
          <AddressLink address={address} className="min-w-11 max-md:-mb-4 md:shrink-0">
            {name}
          </AddressLink>
          {summary && <span className="min-w-0 break-words text-tertiary">{summary}</span>}
        </div>
        <Chip>{status}</Chip>
        {epic && (
          <button
            type="button"
            aria-expanded={isOpen}
            aria-label={`Items that change ${name}: ${items.length}`}
            className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1 rounded-md px-2 text-secondary hover:bg-layer-1 md:h-8"
            onClick={() => setOpen(!isOpen)}
          >
            {items.length}
            <ChevronDown className={cn("size-3.5 shrink-0 transition-transform", { "-rotate-90": !isOpen })} />
          </button>
        )}
      </div>
      {isOpen && <Items slug={slug} items={items} />}
    </li>
  );
}

const Items = ({ slug, items }: { slug: string; items: TItemRow[] }) => (
  <ul className="flex min-w-0 flex-col">
    {items.map(({ item, name, state }) => (
      <li key={item} className="flex min-w-0 items-center gap-2">
        <Link
          href={itemPath(slug, item)}
          className="flex min-h-11 min-w-0 flex-1 items-center text-link-primary hover:underline md:min-h-8"
        >
          <span className="min-w-0 break-words">
            {item} {name}
          </span>
        </Link>
        {state && <Chip>{state}</Chip>}
      </li>
    ))}
  </ul>
);
