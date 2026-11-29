/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const row = { id: "e", verb: "updated", field: "state", created_at: "2026-11-29T10:00:00Z", actor_detail: null };

vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ activity: { getActivityById: () => row } }),
}));
vi.mock("@/hooks/use-platform-os", () => ({ usePlatformOS: () => ({ isMobile: false }) }));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions", () => ({
  IssueUser: () => <span>USER</span>,
}));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/issue-creator", () => ({
  IssueCreatorDisplay: () => <span>USER</span>,
}));

const { IssueActivityBlockComponent } =
  await import("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block");
const { NestedActivity } = await import("../nested-context");

afterEach(cleanup);

describe("an effect row under its step", () => {
  it("renders only its text, with no tile, actor or time, even with no actor", () => {
    const { container } = render(
      <NestedActivity.Provider value>
        <IssueActivityBlockComponent activityId="e" ends={undefined}>
          set the state to In Review
        </IssueActivityBlockComponent>
      </NestedActivity.Provider>
    );
    expect(container.textContent).toBe("set the state to In Review");
    expect(container.querySelector(".rounded-lg")).toBeNull();
  });

  it("renders as before outside a step", () => {
    const { container } = render(
      <IssueActivityBlockComponent activityId="e" ends={undefined}>
        set the state
      </IssueActivityBlockComponent>
    );
    expect(container.textContent).toContain("USER");
    expect(container.querySelector(".rounded-lg")).not.toBeNull();
  });
});
