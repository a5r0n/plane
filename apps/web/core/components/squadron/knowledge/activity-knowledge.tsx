/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { BookOpen } from "lucide-react";
import { useParams } from "next/navigation";
import useSWR from "swr";
// components
import { IssueActivityBlockComponent } from "@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
// local imports
import { AddressLink, LinkedText } from "./linked-text";
import { knowledge } from "./service";

type Props = { activityId: string; ends: "top" | "bottom" | undefined };

/** The revision and address a knowledge row names; its text is never in the row. */
export const parseKnowledgeRow = (value?: string | null) => {
  try {
    const parsed = JSON.parse(value ?? "") as { revision?: unknown; address?: unknown };
    if (typeof parsed.revision === "string" && typeof parsed.address === "string")
      return { revision: parsed.revision, address: parsed.address };
  } catch {
    // an old or foreign row: no revision to read
  }
  return null;
};

/** A `field: knowledge` row: the doc a revision changed, with its reason once the revision is read. */
export const IssueKnowledgeActivity = observer(function IssueKnowledgeActivity({ activityId, ends }: Props) {
  const { workspaceSlug = "" } = useParams();
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  const activity = getActivityById(activityId);
  const row = parseKnowledgeRow(activity?.new_value);
  const { data } = useSWR(
    row ? ["KNOWLEDGE_REVISION", workspaceSlug, row.revision] : null,
    () => knowledge.revision(workspaceSlug, row!.revision),
    { shouldRetryOnError: false, revalidateOnFocus: false }
  );
  if (!activity) return null;
  return (
    <IssueActivityBlockComponent
      icon={<BookOpen size={14} className="text-secondary" aria-hidden="true" />}
      activityId={activityId}
      ends={ends}
    >
      {row ? (
        <>
          changed <AddressLink address={row.address} className="font-medium" />
          {data?.reason && (
            <>
              : <LinkedText text={data.reason} />
            </>
          )}
        </>
      ) : (
        <span>{activity.comment}</span>
      )}
    </IssueActivityBlockComponent>
  );
});
