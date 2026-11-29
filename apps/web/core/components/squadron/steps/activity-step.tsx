/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { ListChecks } from "lucide-react";
// components
import { IssueActivityBlockComponent } from "@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
// local imports
import { describeStepActivity } from "./activity";

const HTTPS = /^https:\/\//;

type Props = { activityId: string; ends: "top" | "bottom" | undefined };

/** A `field: step` row in the item's history. */
export const IssueStepActivity = observer(function IssueStepActivity({ activityId, ends }: Props) {
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  const activity = getActivityById(activityId);
  if (!activity) return null;
  const { text, title, note, label, byAgent, session, byWait } = describeStepActivity(activity);
  return (
    <IssueActivityBlockComponent
      icon={<ListChecks size={14} className="text-secondary" aria-hidden="true" />}
      activityId={activityId}
      ends={ends}
    >
      <>
        {byAgent && <span className="text-tertiary">(agent) </span>}
        <span>{text} </span>
        {label && (
          <>
            <span className="font-medium text-primary">{label}</span>
            <span> on </span>
          </>
        )}
        {title && <span className="font-medium text-primary">{title}</span>}
        {byWait && <span> by a wait</span>}
        {note && <span> · {note}</span>}
        {session && (
          <span className="text-tertiary">
            {" · "}
            {HTTPS.test(session) ? (
              <a href={session} target="_blank" rel="noopener noreferrer" className="hover:underline">
                session
              </a>
            ) : (
              session
            )}
          </span>
        )}
      </>
    </IssueActivityBlockComponent>
  );
});
