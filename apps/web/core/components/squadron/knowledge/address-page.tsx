/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import useSWR from "swr";
import { useMember } from "@/hooks/store/use-member";
import { itemPath } from "./addresses";
import { Entries, EntryCard } from "./entry";
import { GoThrough, WaitsOnYou } from "./go-through";
import { History } from "./history";
import { LinkedText } from "./linked-text";
import { Chip, Column, Notice, Section, words } from "./parts";
import { knowledge, refusal } from "./service";
import type { TPage, TPolicyRule } from "./types";

function PolicyRules({ title, rules }: { title: string; rules: TPolicyRule[] }) {
  return (
    <Section title={title}>
      <ul className="flex flex-col gap-2 text-13 text-primary">
        {rules.map((rule) => (
          <li key={rule.id} className="flex min-w-0 items-start gap-2">
            {rule.level !== undefined && <Chip>L{rule.level}</Chip>}
            <LinkedText text={rule.text} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

const Levels = observer(function Levels({ levels }: { levels: NonNullable<TPage["levels"]> }) {
  const { getUserDetails } = useMember();
  const { merge, knowledge: rules, reviewers } = levels.policy;
  return (
    <>
      <h1 className="text-18 font-semibold text-primary">Levels</h1>
      <PolicyRules title="What a change to knowledge waits on" rules={rules} />
      <PolicyRules title="What a merge waits on the owner for" rules={merge} />
      <Section title="Reviewers">
        <p className="text-13 text-primary">
          {reviewers.map((id) => getUserDetails(id)?.display_name ?? id).join(", ") || "None"}
        </p>
      </Section>
    </>
  );
});

function File({ file }: { file: NonNullable<TPage["file"]> }) {
  return (
    <>
      <h1 className="text-18 font-semibold break-all text-primary">{file.path}</h1>
      <p className="text-13 text-secondary">A file in the repo {file.repo}.</p>
      {file.url ? (
        <a
          href={file.url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-13 text-link-primary hover:underline"
        >
          Open it on GitHub
        </a>
      ) : (
        <Notice>This repo has no GitHub address, so it can't be opened from here.</Notice>
      )}
    </>
  );
}

function Doc({ page, doc, reload }: { page: TPage; doc: NonNullable<TPage["doc"]>; reload: () => unknown }) {
  const { workspaceSlug = "" } = useParams();
  const { entry, items } = page;
  const named = page.address.includes("#");
  const [walking, setWalking] = useState(false);
  return (
    <>
      <header className="flex min-w-0 flex-col gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h1 className="min-w-0 text-18 font-semibold break-words text-primary">{doc.title}</h1>
          {doc.status !== "active" && <Chip>{words(doc.status)}</Chip>}
        </div>
        <span className="text-12 break-all text-tertiary">{doc.address}</span>
        {doc.summary && (
          <span className="text-13 text-secondary">
            <LinkedText text={doc.summary} />
          </span>
        )}
      </header>
      {page.owner && (
        <WaitsOnYou
          unconfirmed={doc.entries.filter((one) => !one.confirmed).length}
          onGoThrough={() => setWalking(true)}
        />
      )}
      {walking && <GoThrough entries={doc.entries} onChanged={reload} onClose={() => setWalking(false)} />}
      {named && !entry && <Notice>{page.address} doesn't exist. This is the doc it would be in.</Notice>}
      {entry && entry.status !== "active" && <EntryCard entry={entry} marked />}
      {doc.entries.length ? (
        <Entries
          sections={doc.sections}
          entries={doc.entries}
          marked={entry?.address}
          canConfirm={page.owner}
          onConfirmed={reload}
        />
      ) : (
        <Notice>This doc has no entries yet.</Notice>
      )}
      {items && (
        <Section title="Open items changing it">
          {items.length ? (
            <ul className="text-13">
              {items.map(({ item, name, state }) => (
                <li key={item} className="flex min-h-11 min-w-0 flex-wrap items-center gap-2 md:min-h-8">
                  <Link href={itemPath(workspaceSlug, item)} className="min-w-0 break-words text-link-primary">
                    {item} {name}
                  </Link>
                  {state && <Chip>{state}</Chip>}
                </li>
              ))}
            </ul>
          ) : (
            <Notice>None.</Notice>
          )}
        </Section>
      )}
    </>
  );
}

/** The page every address opens. */
export function AddressPage() {
  const { workspaceSlug = "" } = useParams();
  const address = useSearchParams().get("address") ?? "";
  const { data, error, mutate } = useSWR(address ? ["KNOWLEDGE_PAGE", workspaceSlug, address] : null, ([, slug, at]) =>
    knowledge.page(slug, at)
  );
  const doc = data?.doc?.address ?? (data?.levels ? "levels" : address.split("#")[0]);
  const missing = /not found|no levels policy/i.test(error?.error ?? "");
  let body = <Notice>Loading…</Notice>;
  if (!address) body = <Notice>No address was given.</Notice>;
  else if (data?.doc) body = <Doc page={data} doc={data.doc} reload={() => mutate()} />;
  else if (data?.levels) body = <Levels levels={data.levels} />;
  else if (data?.file) body = <File file={data.file} />;
  else if (error)
    body = (
      <Notice>
        {missing ? `Nothing to show at ${address}: it doesn't exist yet, or you can't open it.` : refusal(error)}
      </Notice>
    );
  return (
    <Column>
      {body}
      {(data || missing) && !data?.file && <History key={doc} address={doc} />}
    </Column>
  );
}
