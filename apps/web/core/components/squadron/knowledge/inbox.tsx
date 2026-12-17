/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useParams } from "next/navigation";
import useSWR from "swr";
import { Column, Notice, Section } from "./parts";
import { ProposalCard } from "./proposal-card";
import { knowledge, refusal } from "./service";
import type { TDecision, TWaiting } from "./types";

/** Every proposal that waits: the owner's first, then those waiting on a review. */
export function KnowledgeInbox() {
  const { workspaceSlug = "" } = useParams();
  const { data, error, mutate } = useSWR(["KNOWLEDGE_INBOX", workspaceSlug], ([, slug]) => knowledge.inbox(slug));

  const decide = async (id: string, decision: TDecision) => {
    await knowledge.decide(workspaceSlug, id, decision);
    const without = ({ total, results }: TWaiting) => {
      const left = results.filter((row) => row.id !== id);
      return { total: total - (results.length - left.length), results: left };
    };
    await mutate((now) => now && { owner: without(now.owner), review: without(now.review) });
  };

  if (!data)
    return (
      <Column>
        <Notice>{error ? refusal(error) : "Loading…"}</Notice>
      </Column>
    );
  const list = (title: string, { total, results }: TWaiting) =>
    total > 0 && (
      <Section title={`${title} (${total})`}>
        {results.map((row) => (
          <ProposalCard key={row.id} proposal={row} onDecide={(decision) => decide(row.id, decision)} />
        ))}
        {total > results.length && <Notice>Only the newest {results.length} are shown.</Notice>}
      </Section>
    );
  return (
    <Column>
      {list("Waiting on the owner", data.owner)}
      {list("Waiting on a review", data.review)}
      {data.owner.total + data.review.total === 0 && <Notice>Nothing is waiting.</Notice>}
    </Column>
  );
}
