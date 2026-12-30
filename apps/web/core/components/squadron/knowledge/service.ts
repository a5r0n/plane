/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
// services
import { APIService } from "@/services/api.service";
// local imports
import type {
  TDecision,
  TFeaturesPanel,
  TIndex,
  TInbox,
  TPage,
  TProposalInput,
  TRevision,
  TRevisionPage,
  TSpecPanel,
} from "./types";

/** Session routes from plane/ext; a refusal throws the API's body, `{ error }`. */
export class KnowledgeService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  private unwrap<T>(request: Promise<{ data: T }>): Promise<T> {
    return request
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? {};
      });
  }

  private read<T>(slug: string, route: string, params = {}) {
    return this.unwrap<T>(this.get(`/api/workspaces/${slug}/knowledge/${route}/`, { params }));
  }

  index(slug: string, project: string) {
    return this.read<TIndex>(slug, "index", { project });
  }

  page(slug: string, address: string) {
    return this.read<TPage>(slug, "page", { address });
  }

  inbox(slug: string) {
    return this.read<TInbox>(slug, "inbox");
  }

  revisions(slug: string, address: string, cursor?: string) {
    return this.read<TRevisionPage>(slug, "revisions", { address, per_page: 20, cursor });
  }

  decide(slug: string, id: string, data: TDecision) {
    return this.unwrap<TRevision>(this.post(`/api/workspaces/${slug}/knowledge/revisions/${id}/decide/`, data));
  }

  revision(slug: string, id: string) {
    return this.unwrap<TRevision>(this.get(`/api/workspaces/${slug}/knowledge/revisions/${id}/`));
  }

  propose(slug: string, data: TProposalInput) {
    return this.unwrap<TRevision>(this.post(`/api/workspaces/${slug}/knowledge/revisions/`, data));
  }

  specPanel(slug: string, projectId: string, issueId: string) {
    return this.unwrap<TSpecPanel>(
      this.get(`/api/workspaces/${slug}/projects/${projectId}/issues/${issueId}/spec-panel/`)
    );
  }

  featuresPanel(slug: string, projectId: string, issueId: string) {
    return this.unwrap<TFeaturesPanel>(
      this.get(`/api/workspaces/${slug}/projects/${projectId}/issues/${issueId}/features-panel/`)
    );
  }

  confirm(slug: string, address: string) {
    return this.unwrap<unknown>(this.post(`/api/workspaces/${slug}/knowledge/confirm/`, { address }));
  }
}

export const knowledge = new KnowledgeService();

/** What a refused request says, for a person. */
export const refusal = (error: unknown) =>
  (error as { error?: string } | undefined)?.error ?? "The server didn't answer. Try again.";
