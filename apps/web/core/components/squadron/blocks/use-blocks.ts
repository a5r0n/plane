/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { rootStore } from "@/lib/store-context";
// local imports
import { useSteps } from "../steps/use-steps";
import { blockActions } from "./actions";
import type { TBlockActions } from "./actions";
import { BlocksService } from "./service";

let actions: TBlockActions | undefined;

/** Block writes, refetching the item (relations, activity, state) and its steps after each. */
export const useBlocks = (): TBlockActions => {
  actions ??= blockActions(new BlocksService(), ({ slug, projectId, issueId }) =>
    Promise.allSettled([
      rootStore.issue.issueDetail.fetchIssue(slug, projectId, issueId),
      useSteps().fetch({ slug, projectId, issueId }),
    ])
  );
  return actions;
};
