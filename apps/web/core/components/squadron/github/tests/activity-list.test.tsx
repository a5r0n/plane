/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const rows = vi.hoisted(() => ({}) as Record<string, object>);

vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block", () => ({
  IssueActivityBlockComponent: ({ children, customUserName }: { children: ReactNode; customUserName?: string }) => (
    <div>
      <b>{customUserName}</b> {children}
    </div>
  ),
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ activity: { getActivityById: (id: string) => rows[id] }, comment: {} }),
}));
vi.mock("@/components/relations", () => ({ useTimeLineRelationOptions: () => ({}) }));

const { IssueActivityItem } = await import("@/components/issues/issue-detail/issue-activity/activity/activity-list");

afterEach(cleanup);

const text = (verb: string, value: object) => {
  rows.r = {
    field: "github",
    verb,
    new_value: JSON.stringify({
      pr: "https://github.com/Acme/App/pull/7",
      head_sha: "4".repeat(40),
      login: "octo",
      ...value,
    }),
  };
  return render(<IssueActivityItem activityId="r" ends={undefined} />).container.textContent;
};

describe("the activity list's github case", () => {
  it("renders a github row through the GitHub renderer", () => {
    expect(text("closed", {})).toBe("octo closed #7 without merging");
  });

  it("renders nothing for a hidden github verb", () => {
    expect(text("pushed", {})).toBe("");
  });
});
