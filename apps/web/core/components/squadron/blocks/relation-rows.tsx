/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { CloseIcon } from "@plane/propel/icons";
import { cn } from "@plane/utils";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
// local imports
import { endLabel, toastNotSaved } from "./helpers";
import { blocksStore } from "./store";
import type { TBlockKey, TBlockRow } from "./types";
import { useBlocks } from "./use-blocks";

type Props = { workspaceSlug: string; issueId: string; relationKey: string; disabled: boolean };

/** Both ends of a block, waiter first: "Build ← KEY-2 › Release" on the waiter, "KEY-3 › Build ← Release" on the target. */
const ownEnd = (step: TBlockRow["step"]) => step?.title ?? "This item";

export const blockRowText = (row: TBlockRow, key: TBlockKey, identifier: string) =>
  key === "blocked_by"
    ? `${ownEnd(row.step)} ← ${endLabel(identifier, row.related_step)}`
    : `${endLabel(identifier, row.step)} ← ${ownEnd(row.related_step)}`;

/** True when the item has step blocks of this relation type. */
export const hasStepBlocks = (issueId: string, relationKey: string) =>
  (relationKey === "blocked_by" || relationKey === "blocking") && blocksStore.rows(issueId, relationKey).length > 0;

/** Step blocks under the item's blocked-by and blocking relations, one row and one remove per block. */
export const StepBlockRows = observer(function StepBlockRows(props: Props) {
  const { workspaceSlug, issueId, relationKey, disabled } = props;
  const { getProjectIdentifierById } = useProject();
  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const projectId = getIssueById(issueId)?.project_id ?? "";
  const blocks = useBlocks();
  if (relationKey !== "blocked_by" && relationKey !== "blocking") return null;
  const key: TBlockKey = relationKey;
  const rows = blocksStore.rows(issueId, key);
  if (rows.length === 0) return null;
  const ref = { slug: workspaceSlug, projectId, issueId };
  return (
    <div className="flex flex-col">
      {rows.map((row) => {
        const identifier = `${getProjectIdentifierById(row.project_id)}-${row.sequence_id}`;
        const text = blockRowText(row, key, identifier);
        return (
          <div
            key={`${row.id}-${row.step?.id ?? "item"}-${row.related_step?.id ?? "item"}`}
            className="group flex min-h-9 items-center gap-2 px-2.5 hover:bg-layer-transparent-hover"
          >
            <Link
              href={`/${workspaceSlug}/browse/${identifier}/`}
              className={cn(
                "min-w-0 flex-1 truncate text-13",
                row.open ? "text-primary" : "text-placeholder line-through"
              )}
              title={`${row.name}${row.open ? "" : " (done)"}`}
            >
              {text}
            </Link>
            {!disabled && (
              <button
                type="button"
                aria-label={`Remove block ${text}`}
                className="shrink-0 text-placeholder hover:text-secondary"
                onClick={() =>
                  void blocks.remove(ref, row).catch((error: unknown) => toastNotSaved("Block not removed", error))
                }
              >
                <CloseIcon className="size-3.5" />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
});
