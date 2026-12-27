/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useParams } from "next/navigation";
import useSWR from "swr";
import { QuickGroup, ReadCard } from "./inbox-groups";
import { Column, Notice, Section } from "./parts";
import { ProposalCard } from "./proposal-card";
import { knowledge, refusal } from "./service";
import type { TDecision, TWaiting } from "./types";

/** What waits on the owner, by how much reading it takes, then what waits on a review. */
export function KnowledgeInbox() {
  const { workspaceSlug = "" } = useParams();
  const { data, error, mutate } = useSWR(["KNOWLEDGE_INBOX", workspaceSlug], ([, slug]) => knowledge.inbox(slug));

  const decide = async (id: string, decision: TDecision) => {
    await knowledge.decide(workspaceSlug, id, decision);
    const without = (list: TWaiting) => {
      const left = list.results.filter((row) => row.id !== id);
      return { ...list, total: list.total - (list.results.length - left.length), results: left };
    };
    await mutate((now) => now && { owner: without(now.owner), review: without(now.review) });
  };

  if (!data)
    return (
      <Column>
        <Notice>{error ? refusal(error) : "Loading…"}</Notice>
      </Column>
    );
  const { owner, review } = data;
  const of = (group: string) => owner.results.filter((row) => (row.group ?? "read") === group);
  const status = of("status");
  const retire = of("retire");
  const read = of("read");
  return (
    <Column>
      {owner.total > 0 && (
        <header className="flex flex-col gap-1">
          <h1 className="text-18 font-semibold text-primary">{owner.total} waiting on the owner</h1>
          <p className="text-13 text-secondary">The ones that take least reading come first.</p>
        </header>
      )}
      {status.length > 0 && (
        <QuickGroup
          title="Status changes"
          about="Each only moves a doc's or a feature's status, shown as one line from the old status to the new one."
          proposals={status}
          onDecide={decide}
        />
      )}
      {retire.length > 0 && (
        <QuickGroup
          title="Retirements"
          about="Each only takes entries away; what goes is struck through."
          proposals={retire}
          onDecide={decide}
        />
      )}
      {read.length > 0 && (
        <Section title={`Read before you accept · ${read.length}`}>
          <Notice>These add or change what binds agents. Untick any line to send it back with your note.</Notice>
          {read.map((row) => (
            <ReadCard key={row.id} proposal={row} onDecide={decide} />
          ))}
        </Section>
      )}
      {owner.total > owner.results.length && <Notice>Only the newest {owner.results.length} are shown.</Notice>}
      {review.total > 0 && (
        <Section title={`Waiting on a review (${review.total})`}>
          {review.results.map((row) => (
            <ProposalCard key={row.id} proposal={row} onDecide={(decision) => decide(row.id, decision)} />
          ))}
          {review.total > review.results.length && <Notice>Only the newest {review.results.length} are shown.</Notice>}
        </Section>
      )}
      {owner.total + review.total === 0 && <Notice>Nothing is waiting.</Notice>}
    </Column>
  );
}
