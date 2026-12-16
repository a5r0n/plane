/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TStepStatus = "pending" | "done" | "failed" | "skipped";

/** How an activity row was made (the history route's `provenance`; never the token). */
export type TProvenance = { channel: "api" | "app"; session: string | null; agent: string | null };

// A button on a step: pressing it finishes the step with outcome; note asks for one first.
export type TStepAction = { label: string; outcome: "done" | "failed"; note: boolean };

// The other end of a block on a step; step null means that whole item. Closed blocks stay, open false.
export type TStepBlock = {
  item: { id: string; identifier: string; name: string };
  step: TStepRef | null;
  open: boolean;
};
export type TStepRef = { id: string; title: string };

// What an outcome runs on the item: state=<name>, assign=next|previous|<member>, or comment.
export type TStepEffect = { effect: string; value: string | null };
export type TStepEffects = Record<TStepAction["outcome"], TStepEffect[]>;

export type TStep = {
  id: string;
  issue: string;
  title: string;
  detail: string;
  actor: string | null;
  status: TStepStatus;
  note: string;
  sort_order: number;
  not_before: string | null;
  created_at: string;
  updated_at: string;
  actions: TStepAction[];
  effects?: TStepEffects;
  // What this step waits on, and what waits on it.
  blocked_by?: TStepBlock[];
  blocks?: TStepBlock[];
};

export type TStepInput = Partial<Pick<TStep, "title" | "detail" | "actor" | "status" | "note" | "not_before">> & {
  action?: string;
};

export type TCurrentStep = Pick<TStep, "id" | "title" | "status" | "not_before" | "actor">;

// What list rows carry as `step_summary` (null when the item has no steps).
export type TStepSummary = { done: number; total: number; current: TCurrentStep | null };

// How a step reads to the viewer: their turn (amber), failed (red), waiting (grey), or neutral.
export type TStepTone = "turn" | "failed" | "waiting" | "neutral";

// A template step's actor: a member id, a role resolved when the template is applied, or nobody.
export type TTemplateRole = "owner" | "pilot" | "wingman";
export type TTemplateStep = { title: string; detail: string; actor: string | null };
export type TStepTemplate = { id: string; name: string; description: string; steps: TTemplateStep[] };
