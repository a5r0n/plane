/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TEntry = {
  id: string;
  address: string;
  key: string;
  kind: string;
  section: string;
  body: string;
  reason: string;
  status: "active" | "superseded" | "retired";
  superseded_by: string | null;
  confirmed: boolean;
  from: { item: string | null; comment: string | null; step: string | null; source: string };
  overrides: string | null;
  source?: { target: string };
};

export type TDoc = {
  address: string;
  kind: string;
  title: string;
  summary: string;
  status: string;
  sections: string[];
  entries: TEntry[];
};

export type TOperation = {
  op: string;
  before: Record<string, unknown> | null;
  touches: string[];
  [field: string]: unknown;
};

export type TRevision = {
  id: string;
  address: string;
  status: "proposed" | "applied" | "rejected" | "withdrawn" | "replaced";
  level: number | null;
  waits_on: "owner" | "review" | null;
  item: string | null;
  reason: string;
  operations: TOperation[];
  /** The proposal this one is a later version of. */
  replaces?: string | null;
  /** The later version that stands for this one now. */
  replaced_by?: string | null;
  challenge: { rule: string | null; why?: string; alternative?: string; improves?: string } | null;
  cause: { item: string; comment: string | null; step: string | null; quote: string } | null;
  proposed_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  note: string;
  created_at: string;
};

/** How much reading a proposal takes: only statuses, only retirements, or anything else. */
export type TGroup = "status" | "retire" | "read";
export type TGroupCounts = Record<TGroup, number>;

/** Another waiting proposal that changes the same thing. */
export type TOverlap = { id: string; newer: boolean; on: string[]; reason: string };

export type TProposal = TRevision & {
  can_decide: boolean;
  group?: TGroup;
  /** What it changes has changed since it was made. */
  out_of_date?: boolean;
  overlaps?: TOverlap[];
};
export type TWaiting = { total: number; results: TProposal[]; groups?: TGroupCounts };
export type TInbox = { owner: TWaiting; review: TWaiting };

export type TFeatureRow = {
  address: string;
  slug: string;
  name: string;
  status: string;
  parent: string | null;
  summary: string;
};
export type TDocRow = { address: string; kind: string; title: string; summary: string; status: string };

export type TIndex = {
  owner: boolean;
  waiting: { owner: number; review: number; groups?: TGroupCounts };
  product: Omit<TDoc, "title"> | null;
  features: TFeatureRow[];
  docs: TDocRow[];
};

export type TPolicyRule = { id: string; text: string; level?: number };
export type TPage = {
  address: string;
  owner: boolean;
  doc?: TDoc;
  entry?: TEntry | null;
  items?: TItemRow[] | null;
  levels?: { policy: { merge: TPolicyRule[]; knowledge: TPolicyRule[]; reviewers: string[] } };
  file?: { repo: string; path: string; url: string | null };
};

export type TBaseline = {
  revision: string;
  at: string | null;
  /** What set it; null when nobody recorded it. */
  via: "approval" | "start" | "import" | null;
  by: string | null;
  by_owner: boolean;
  by_you: boolean;
};

export type TReadinessRow = { code: string; text: string; address: string | null };
export type TReadiness = { ok: boolean; reasons: TReadinessRow[]; warnings: TReadinessRow[] };

/** The item page's Spec panel. */
export type TSpecPanel = {
  address: string;
  owner: boolean;
  doc: Omit<TDoc, "title"> | null;
  baseline: TBaseline | null;
  changes: TRevision[];
  proposals: TProposal[];
  readiness: TReadiness | null;
};

export type TItemRow = { item: string; name: string; state: string | null };

/** The item page's Features panel. */
export type TFeaturesPanel = {
  epic: boolean;
  /** `items` is empty unless the page is an epic's. */
  features: { address: string; name: string; status: string; summary: string; items: TItemRow[] }[];
  /** An epic's open items that name no feature. */
  without: TItemRow[];
};

/** What a proposal sends: one doc, why, and its operations. */
export type TProposalInput = { address: string; reason: string; operations: Record<string, unknown>[] };

export type TRevisionPage = { results: TRevision[]; next_cursor: string; next_page_results: boolean };
/** An accept may leave operations out, by index: they go back to the proposer with the note. */
export type TDecision =
  | { decision: "accept"; leave_out?: number[]; note?: string }
  | { decision: "reject"; note: string };
