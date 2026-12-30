/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useParams } from "next/navigation";
import useSWRInfinite from "swr/infinite";
import { Button } from "@plane/propel/button";
import { Chip, Notice, Section } from "./parts";
import { LABELS, RevisionBody } from "./revision";
import { knowledge } from "./service";
import type { TRevisionPage } from "./types";

/** A doc's revisions, newest first; nothing at all when it has none. */
export function History({ address }: { address: string }) {
  const { workspaceSlug = "" } = useParams();
  const { data, error, size, setSize, isValidating } = useSWRInfinite(
    (index: number, previous: TRevisionPage | null) =>
      previous && !previous.next_page_results
        ? null
        : ["KNOWLEDGE_REVISIONS", workspaceSlug, address, index ? previous?.next_cursor : undefined],
    ([, slug, at, cursor]: [string, string, string, string | undefined]) => knowledge.revisions(slug, at, cursor)
  );
  const rows = data?.flatMap((page) => page.results) ?? [];
  if (error && !/nothing found/i.test(error.error ?? ""))
    return (
      <Section title="Revisions">
        <Notice>The revisions couldn't be loaded.</Notice>
      </Section>
    );
  if (!rows.length) return null;
  return (
    <Section title="Revisions">
      {rows.map((row) => (
        <details
          key={row.id}
          id={`revision-${row.id}`}
          className="min-w-0 scroll-mt-4 rounded-md border border-subtle bg-layer-1"
        >
          <summary className="flex min-h-11 cursor-pointer items-center gap-2 p-2 text-13 text-primary">
            <Chip tone={row.status === "proposed" ? "warning" : undefined}>{LABELS[row.status]}</Chip>
            <span className="min-w-0 flex-1 truncate">{row.reason}</span>
            <span className="shrink-0 text-12 text-tertiary">{new Date(row.created_at).toLocaleDateString()}</span>
          </summary>
          <div className="border-t border-subtle p-3">
            <RevisionBody revision={row} />
          </div>
        </details>
      ))}
      {data?.at(-1)?.next_page_results && (
        <Button
          variant="ghost"
          className="h-11 self-start md:h-8"
          disabled={isValidating}
          onClick={() => void setSize(size + 1)}
        >
          Show more
        </Button>
      )}
    </Section>
  );
}
