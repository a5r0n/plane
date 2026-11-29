/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable, runInAction } from "mobx";
// local imports
import { summarize } from "./helpers";
import type { TStepsApi } from "./service";
import type { TStep, TStepAction, TStepInput, TStepSummary, TStepTemplate } from "./types";

type TRef = { slug: string; projectId: string; issueId: string };
// Statuses that end a step, so effects may run or the next step (maybe a decided wait) becomes current.
const ENDED = new Set(["done", "failed", "skipped"]);

/** Each work item's path, with optimistic writes that roll back on failure. */
export class StepsStore {
  stepsByIssue: Record<string, TStep[]> = {};
  // Items whose panel has an editor open for a new step (from "Add steps").
  adding: Record<string, boolean> = {};
  templatesByProject: Record<string, TStepTemplate[]> = {};

  constructor(
    private api: TStepsApi,
    private onSummary: (issueId: string, summary: TStepSummary | null) => void = () => {},
    // A step write can run effects, or start a wait whose effects run, that change the item itself.
    private onItemChanged: (ref: TRef) => Promise<unknown> | void = () => {}
  ) {
    makeObservable(this, {
      stepsByIssue: observable,
      adding: observable,
      templatesByProject: observable,
      setAdding: action,
      fetch: action,
      add: action,
      update: action,
      press: action,
      remove: action,
      reorder: action,
      fetchTemplates: action,
      applyTemplate: action,
    });
  }

  setAdding = (issueId: string, value: boolean) => {
    this.adding[issueId] = value;
  };

  steps = (issueId: string): TStep[] | undefined => this.stepsByIssue[issueId];

  private set(issueId: string, steps: TStep[]) {
    runInAction(() => {
      this.stepsByIssue[issueId] = steps;
    });
    this.onSummary(issueId, summarize(steps));
  }

  // Apply now, call the server, roll back if it refuses.
  private async optimistic<T>(issueId: string, next: TStep[], call: () => Promise<T>): Promise<T> {
    const before = this.stepsByIssue[issueId] ?? [];
    this.set(issueId, next);
    try {
      return await call();
    } catch (error) {
      this.set(issueId, before);
      throw error;
    }
  }

  fetch = async ({ slug, projectId, issueId }: TRef) => {
    const steps = await this.api.list(slug, projectId, issueId);
    this.set(issueId, steps);
    return steps;
  };

  add = async ({ slug, projectId, issueId }: TRef, data: TStepInput, position?: number) => {
    const step = await this.api.create(slug, projectId, issueId, { ...data, position });
    const steps = [...(this.stepsByIssue[issueId] ?? [])];
    steps.splice(position ?? steps.length, 0, step);
    this.set(issueId, steps);
    this.itemChanged({ slug, projectId, issueId });
    return step;
  };

  update = async ({ slug, projectId, issueId }: TRef, stepId: string, data: TStepInput) => {
    const steps = this.stepsByIssue[issueId] ?? [];
    const before = steps.find((step) => step.id === stepId)?.status;
    const next = steps.map((step) => (step.id === stepId ? Object.assign({}, step, data) : step));
    const saved = await this.optimistic(issueId, next, () => this.api.update(slug, projectId, issueId, stepId, data));
    this.set(
      issueId,
      (this.stepsByIssue[issueId] ?? []).map((step) => (step.id === stepId ? saved : step))
    );
    // A status write that ends the step (a decided wait retried ends again), or any edit that newly ends it.
    if (ENDED.has(saved.status) && (data.status !== undefined || saved.status !== before))
      this.itemChanged({ slug, projectId, issueId });
    return saved;
  };

  press = async (ref: TRef, stepId: string, button: TStepAction, note?: string) => {
    const { slug, projectId, issueId } = ref;
    const steps = this.stepsByIssue[issueId] ?? [];
    const next = steps.map((step) =>
      step.id === stepId ? Object.assign({}, step, { status: button.outcome, note: note ?? "" }) : step
    );
    const body = note ? { action: button.label, note } : { action: button.label };
    const saved = await this.optimistic(issueId, next, () => this.api.update(slug, projectId, issueId, stepId, body));
    this.set(
      issueId,
      (this.stepsByIssue[issueId] ?? []).map((step) => (step.id === stepId ? saved : step))
    );
    this.itemChanged(ref);
    return saved;
  };

  // Refetch the item in the background; a failed refetch leaves the saved step alone.
  private itemChanged(ref: TRef) {
    void Promise.resolve()
      .then(() => this.onItemChanged(ref))
      .catch(() => undefined);
  }

  remove = async ({ slug, projectId, issueId }: TRef, stepId: string) => {
    const next = (this.stepsByIssue[issueId] ?? []).filter((step) => step.id !== stepId);
    await this.optimistic(issueId, next, () => this.api.remove(slug, projectId, issueId, stepId));
    this.itemChanged({ slug, projectId, issueId });
  };

  reorder = async ({ slug, projectId, issueId }: TRef, ordered: TStep[]) => {
    const saved = await this.optimistic(issueId, ordered, () =>
      this.api.reorder(
        slug,
        projectId,
        issueId,
        ordered.map((step) => step.id)
      )
    );
    this.set(issueId, saved);
    this.itemChanged({ slug, projectId, issueId });
  };

  templates = (projectId: string): TStepTemplate[] | undefined => this.templatesByProject[projectId];

  fetchTemplates = async (slug: string, projectId: string) => {
    const templates = await this.api.templates(slug, projectId);
    runInAction(() => {
      this.templatesByProject[projectId] = templates;
    });
    return templates;
  };

  // Appended at the end of the path; the server answers with the whole path.
  applyTemplate = async ({ slug, projectId, issueId }: TRef, templateId: string) => {
    const steps = await this.api.applyTemplate(slug, projectId, issueId, templateId);
    this.set(issueId, steps);
    this.itemChanged({ slug, projectId, issueId });
    return steps;
  };
}
