/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
import { ChevronDown } from "lucide-react";
import useSWR from "swr";
import { cn } from "@plane/utils";
import { useMember } from "@/hooks/store/use-member";
import { AddressLink, TapTargets } from "../knowledge/linked-text";
import { ProposalCard } from "../knowledge/proposal-card";
import { RevisionBody } from "../knowledge/revision";
import { knowledge } from "../knowledge/service";
import type { TDecision, TEntry, TSpecPanel } from "../knowledge/types";
import { useSteps } from "../steps/use-steps";
import { useNarrow } from "../use-narrow";
import { EntryRow } from "./entry-row";
import { Sheet } from "./sheet";
import { changesLine, readinessLine, since } from "./words";

type Props = { workspaceSlug: string; projectId: string; issueId: string };

const ROW = "flex min-h-11 w-full min-w-0 items-center gap-2 rounded-md px-2 text-left text-13 md:min-h-8";

/** The item's spec above its steps, for the owner to read and judge on a phone. An empty spec shows nothing. */
export const SpecPanel = observer(function SpecPanel({ workspaceSlug, projectId, issueId }: Props) {
  const { data, mutate } = useSWR(
    ["SPEC_PANEL", workspaceSlug, projectId, issueId],
    () => knowledge.specPanel(workspaceSlug, projectId, issueId),
    { shouldRetryOnError: false, revalidateOnFocus: false }
  );
  useReloadOnSteps(issueId, mutate);
  const [isOpen, setOpen] = useState(true);
  const doc = data?.doc;
  if (!data || !doc || (!doc.entries.length && !data.proposals.length)) return null;
  const reload = () => mutate();
  const waiting = data.proposals.length;
  const summary = [`${doc.entries.length} ${doc.entries.length === 1 ? "entry" : "entries"}`];
  if (waiting) summary.push(`${waiting} waiting`);

  return (
    <TapTargets.Provider value>
      <section aria-label="Spec" data-squadron="spec-panel" className="flex min-w-0 flex-col py-2">
        <button
          type="button"
          aria-expanded={isOpen}
          className={cn(ROW, "font-medium text-primary hover:bg-layer-1")}
          onClick={() => setOpen(!isOpen)}
        >
          <span className="text-14">Spec</span>
          <span className="font-normal min-w-0 flex-1 truncate text-tertiary">{summary.join(" · ")}</span>
          <ChevronDown className={cn("size-4 shrink-0 transition-transform", { "-rotate-90": !isOpen })} />
        </button>
        {isOpen && <Body slug={workspaceSlug} panel={data} reload={reload} />}
      </section>
    </TapTargets.Provider>
  );
});

/** Reloads when the item's steps change on this page, since finishing one (an approval, a start) moves the baseline. */
const useReloadOnSteps = (issueId: string, reload: () => unknown) => {
  const steps = useSteps().steps(issueId);
  const stamp = steps?.map((step) => `${step.id}:${step.status}:${step.updated_at}`).join(",");
  const seen = useRef(stamp);
  useEffect(() => {
    const before = seen.current;
    seen.current = stamp;
    if (before !== undefined && stamp !== before) void reload();
  }, [stamp, reload]);
};

type BodyProps = { slug: string; panel: TSpecPanel; reload: () => unknown };

const Body = observer(function Body({ slug, panel, reload }: BodyProps) {
  const narrow = useNarrow();
  const { getUserDetails } = useMember();
  const [sheet, setSheet] = useState<string | null>(null); // "changes", or the entry whose sheet is open
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const doc = panel.doc!;
  const nameOf = (id: string) => getUserDetails(id)?.display_name;
  const toggle = (section: string) =>
    setOpened((now) => {
      const next = new Set(now);
      if (next.has(section)) next.delete(section);
      else next.add(section);
      return next;
    });
  const decide = async (id: string, decision: TDecision) => {
    await knowledge.decide(slug, id, decision);
    await reload();
  };
  const problems = readinessLine(panel.readiness);

  return (
    <div className="flex min-w-0 flex-col gap-2 pt-1">
      {problems && (
        <details className="border-warning-primary min-w-0 rounded-md border bg-warning-subtle text-13">
          <summary className={cn(ROW, "cursor-pointer text-warning-primary")}>
            <span className="min-w-0 flex-1 truncate">{problems}</span>
          </summary>
          <ul className="flex flex-col gap-1 px-2 pb-2 text-primary">
            {panel.readiness!.reasons.map((row) => (
              <li key={`${row.code} ${row.address ?? ""}`} className="break-words">
                {row.text} {row.address && <AddressLink address={row.address} />}
              </li>
            ))}
          </ul>
        </details>
      )}
      {panel.baseline &&
        (panel.changes.length ? (
          <button
            type="button"
            aria-expanded={sheet === "changes"}
            className={cn(ROW, "text-link-primary hover:bg-layer-1")}
            onClick={() => setSheet(sheet === "changes" ? null : "changes")}
          >
            {changesLine(panel.changes.length, panel.baseline, nameOf)}
          </button>
        ) : (
          <p className="px-2 text-13 text-tertiary">{changesLine(0, panel.baseline, nameOf)}</p>
        ))}
      {sheet === "changes" && panel.baseline && (
        <Sheet title={`Changes ${since(panel.baseline, nameOf)}`} narrow={narrow} onClose={() => setSheet(null)}>
          {panel.changes.map((change) => (
            <article
              key={change.id}
              aria-label={`Change to ${change.address}`}
              className="border-b border-subtle pb-3 last:border-0"
            >
              <RevisionBody revision={change} />
            </article>
          ))}
        </Sheet>
      )}
      {panel.proposals.length > 0 && (
        <div className="flex min-w-0 flex-col gap-2">
          <h4 className="px-2 text-13 font-medium text-secondary">Proposed changes</h4>
          {panel.proposals.map((proposal) => (
            <ProposalCard
              key={proposal.id}
              proposal={proposal}
              onDecide={(decision) => decide(proposal.id, decision)}
            />
          ))}
        </div>
      )}
      {doc.sections.map((section) => {
        const entries = doc.entries.filter((entry: TEntry) => entry.section === section);
        if (!entries.length) {
          return (
            <div key={section} className={cn(ROW, "text-tertiary")}>
              {section} <span className="text-12">· none</span>
            </div>
          );
        }
        const isOpen = opened.has(section);
        return (
          <div key={section} className="flex min-w-0 flex-col">
            <button
              type="button"
              aria-expanded={isOpen}
              className={cn(ROW, "font-medium text-secondary hover:bg-layer-1")}
              onClick={() => toggle(section)}
            >
              <ChevronDown className={cn("size-3.5 shrink-0 transition-transform", { "-rotate-90": !isOpen })} />
              <span className="min-w-0 flex-1 truncate">{section}</span>
              <span className="shrink-0 text-12 text-tertiary">{entries.length}</span>
            </button>
            {isOpen && (
              <ul className="flex min-w-0 flex-col gap-1 pl-4">
                {entries.map((entry) => (
                  <EntryRow
                    key={entry.id}
                    entry={entry}
                    doc={panel.address}
                    owner={panel.owner}
                    narrow={narrow}
                    open={sheet === entry.id}
                    onToggle={() => setSheet(sheet === entry.id ? null : entry.id)}
                    onChanged={async () => {
                      setSheet(null);
                      await reload();
                    }}
                  />
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
});
