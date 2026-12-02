/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { BlockedIcon } from "@plane/propel/icons";
// components
import { IssueActivityBlockComponent } from "@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";

type Props = { activityId: string; ends: "top" | "bottom" | undefined };

/** A block's row in the item's history: added, removed, closed, or the state it set. */
export const IssueBlockActivity = observer(function IssueBlockActivity({ activityId, ends }: Props) {
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  const activity = getActivityById(activityId);
  if (!activity) return null;
  return (
    <IssueActivityBlockComponent
      icon={<BlockedIcon height="14" width="14" className="text-secondary" aria-hidden="true" />}
      activityId={activityId}
      ends={ends}
    >
      <span>{activity.comment}</span>
    </IssueActivityBlockComponent>
  );
});
