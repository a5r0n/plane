/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { IssueBlockActivity } from "./blocks/activity-block";
import { isBlockActivity } from "./blocks/helpers";
import { IssueKnowledgeActivity } from "./knowledge/activity-knowledge";

type Row = { field?: string | null; comment?: string | null };
type Props = { activityId: string; ends: "top" | "bottom" | undefined };

/** Whether the fork renders this history row itself, before the upstream cases. */
export const isSquadronActivity = (row?: Row) => isBlockActivity(row) || row?.field === "knowledge";

export const SquadronActivity = observer(function SquadronActivity(props: Props) {
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  if (isBlockActivity(getActivityById(props.activityId))) return <IssueBlockActivity {...props} />;
  return <IssueKnowledgeActivity {...props} />;
});
