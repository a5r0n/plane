/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const rows = vi.hoisted(() => ({}) as Record<string, Record<string, unknown>>);

vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({
    activity: {
      getActivityById: (id: string) => rows[id],
      getActivityAndCommentsByIssueId: () =>
        Object.keys(rows).map((id) => ({ id, activity_type: "ACTIVITY", created_at: rows[id].created_at })),
    },
    comment: { getCommentById: () => undefined },
  }),
}));
vi.mock("@/hooks/use-platform-os", () => ({ usePlatformOS: () => ({ isMobile: false }) }));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions", () => ({
  IssueUser: () => <span>USER </span>,
}));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/issue-creator", () => ({
  IssueCreatorDisplay: () => <span>USER </span>,
}));
vi.mock("@/components/comments/card/root", () => ({ CommentCard: () => null }));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/activity-list", async () => {
  const { IssueStepActivity } = await import("../activity-step");
  const { IssueActivityBlockComponent } =
    await import("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block");
  return {
    IssueActivityItem: ({ activityId, ends }: { activityId: string; ends: "top" | "bottom" | undefined }) =>
      rows[activityId].field === "step" ? (
        <IssueStepActivity activityId={activityId} ends={ends} />
      ) : (
        <IssueActivityBlockComponent activityId={activityId} ends={ends}>
          {String(rows[activityId].text)}
        </IssueActivityBlockComponent>
      ),
  };
});

const { IssueStepActivity } = await import("../activity-step");
const { IssueActivityCommentRoot } =
  await import("@/components/issues/issue-detail/issue-activity/activity-comment-root");

afterEach(() => {
  cleanup();
  for (const id of Object.keys(rows)) delete rows[id];
});

const AT = "2026-11-29T10:00:00Z";
const finish = (id: string, provenance: object | null, note = "", title = "Build") => {
  rows[id] = {
    id,
    field: "step",
    verb: "updated",
    created_at: AT,
    old_value: JSON.stringify({ id: "s1", title, status: "pending" }),
    new_value: JSON.stringify({ id: "s1", title, status: "done", note }),
    provenance,
  };
};
const text = (id: string) =>
  render(<IssueStepActivity activityId={id} ends={undefined} />)
    .container.textContent?.replace(/\s+/g, " ")
    .trim();

describe("a step row reads its cause", () => {
  it("an agent's finish, with its note and session", () => {
    finish("r", { channel: "api", session: "S", agent: "pilot" }, "green");
    expect(text("r")).toMatch(/^USER finished Build · green · S /);
  });

  it("a press, with the note quoted", () => {
    finish("r", { channel: "app", session: null, agent: "button:Approve" }, "ok", "Design");
    expect(text("r")).toMatch(/^USER pressed Approve on Design · "ok" /);
  });

  it("a wait", () => {
    finish("r", { channel: "api", session: null, agent: "wait:merge" }, "", "Wait for merge");
    expect(text("r")).toMatch(/^USER finished Wait for merge by a wait /);
  });

  it("a merge", () => {
    finish("r", { channel: "api", session: null, agent: "wait:merged" }, "PR 53 merged as abc1234", "Merge");
    expect(text("r")).toMatch(/^USER finished Merge by a merge · PR 53 merged as abc1234 /);
  });

  it("links only an https session", () => {
    finish("a", { channel: "api", session: "https://claude.ai/code/x", agent: "pilot" });
    finish("b", { channel: "api", session: "javascript:alert(1)", agent: "pilot" });
    expect(render(<IssueStepActivity activityId="a" ends={undefined} />).container.querySelector("a")?.href).toBe(
      "https://claude.ai/code/x"
    );
    cleanup();
    expect(render(<IssueStepActivity activityId="b" ends={undefined} />).container.querySelector("a")).toBeNull();
  });
});

describe("the activity list", () => {
  it("shows an effect once, under the step that caused it; a row without provenance stays its own", () => {
    finish("step", { channel: "app", session: null, agent: null });
    rows.effect = {
      id: "effect",
      field: "state",
      created_at: AT,
      text: "set the state to In Review",
      provenance: { channel: "app", session: null, agent: "effect:app" },
    };
    rows.plain = { id: "plain", field: "priority", created_at: AT, text: "set the priority" };
    const { container } = render(
      <IssueActivityCommentRoot
        workspaceSlug="w"
        projectId="p"
        issueId="i"
        isIntakeIssue={false}
        selectedFilters={["ACTIVITY" as never]}
        activityOperations={{} as never}
        sortOrder={"asc" as never}
      />
    );
    const lines = [...container.firstElementChild!.children].map((el) => el.textContent?.replace(/\s+/g, " ").trim());
    expect(lines).toHaveLength(3);
    expect(lines[0]).toMatch(/^USER finished Build/);
    expect(lines[1]).toBe("set the state to In Review");
    expect(lines[2]).toMatch(/^USER set the priority/);
  });
});
