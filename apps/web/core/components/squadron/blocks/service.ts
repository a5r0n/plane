/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
// services
import { APIService } from "@/services/api.service";
// local imports
import type { TBlockRow } from "./types";

export type TBlockEnds = { step?: string | null; related_step?: string | null };

export type TBlocksApi = {
  create(slug: string, projectId: string, issueId: string, other: string, ends: TBlockEnds): Promise<TBlockRow[]>;
  remove(slug: string, projectId: string, issueId: string, other: string, ends: TBlockEnds): Promise<void>;
};

// The web app's relation routes, with a step at either end of a block.
export class BlocksService extends APIService implements TBlocksApi {
  constructor() {
    super(API_BASE_URL);
  }

  private url(slug: string, projectId: string, issueId: string, tail: string) {
    return `/api/workspaces/${slug}/projects/${projectId}/issues/${issueId}/${tail}/`;
  }

  private unwrap<T>(request: Promise<{ data: T }>): Promise<T> {
    return request
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  create(slug: string, projectId: string, issueId: string, other: string, ends: TBlockEnds) {
    const body = { relation_type: "blocked_by", issues: [other], ...ends };
    return this.unwrap<TBlockRow[]>(this.post(this.url(slug, projectId, issueId, "issue-relation"), body));
  }

  remove(slug: string, projectId: string, issueId: string, other: string, ends: TBlockEnds) {
    const body = { related_issue: other, ...ends };
    return this.unwrap<void>(this.post(this.url(slug, projectId, issueId, "remove-relation"), body));
  }
}
