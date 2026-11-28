/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { GithubIcon } from "lucide-react";
// components
import { IssueActivityBlockComponent } from "@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
// local imports
import { describeGithubActivity } from "./activity";

type Props = { activityId: string; ends: "top" | "bottom" | undefined };

/** A `field: github` row in the item's history; hidden verbs render nothing. */
export const IssueGithubActivity = observer(function IssueGithubActivity({ activityId, ends }: Props) {
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  const activity = getActivityById(activityId);
  const row = activity ? describeGithubActivity(activity) : null;
  if (!row) return null;
  return (
    <IssueActivityBlockComponent
      icon={<GithubIcon size={14} className="text-secondary" aria-hidden="true" />}
      activityId={activityId}
      ends={ends}
      customUserName={row.who}
    >
      <>
        {row.action}
        {row.pr && (
          <>
            {" "}
            <a
              href={row.pr.url}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-primary hover:underline"
            >
              {row.pr.label}
            </a>
          </>
        )}
        {row.suffix && ` ${row.suffix}`}
        {row.sha && (
          <>
            {" "}
            <code className="font-mono">{row.sha}</code>
          </>
        )}
        {row.tail}
      </>
    </IssueActivityBlockComponent>
  );
});
