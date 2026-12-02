/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { blocksStore } from "../store";
import { row, wholeRow } from "./fixtures";

const m = vi.hoisted(() => ({
  rows: {} as Record<string, object>,
  relations: {} as Record<string, string[]>,
  list: vi.fn(),
  createRelation: vi.fn(),
  toast: vi.fn(),
}));

vi.mock("@plane/propel/toast", () => ({ TOAST_TYPE: { ERROR: "error" }, setToast: m.toast }));
vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block", () => ({
  IssueActivityBlockComponent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({
    activity: { getActivityById: (id: string) => m.rows[id] },
    comment: {},
    issue: { getIssueById: () => ({ project_id: "p1" }) },
    relation: { getRelationsByIssueId: () => m.relations, removeRelation: vi.fn() },
    toggleDeleteIssueModal: vi.fn(),
    toggleCreateIssueModal: vi.fn(),
    relationKey: "blocked_by",
    isRelationModalOpen: { issueId: "i1", relationType: "blocked_by" },
    setRelationKey: vi.fn(),
    setLastWidgetAction: vi.fn(),
    toggleRelationModal: vi.fn(),
    createRelation: m.createRelation,
  }),
}));
vi.mock("@/hooks/store/use-project", () => ({ useProject: () => ({ getProjectIdentifierById: () => "KEY" }) }));
vi.mock("../use-blocks", () => ({ useBlocks: () => ({ waitOn: vi.fn(), remove: vi.fn() }) }));
vi.mock("@/services/issue", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  IssueRelationService: class {
    listIssueRelations = m.list;
  },
}));
// the panel's and modals' own pieces, beside the point here
vi.mock("@/components/issues/relations/issue-list", () => ({
  RelationIssueList: ({ issueIds }: { issueIds: string[] }) => (
    <div>{issueIds.map((id) => `item ${id}`).join(",")}</div>
  ),
}));
vi.mock("@/components/issues/issue-detail-widgets/relations/helper", () => ({ useRelationOperations: () => ({}) }));
vi.mock("@/components/issues/issue-modal/modal", () => ({ CreateUpdateIssueModal: () => null }));
vi.mock("@/components/epic-modal", () => ({ CreateUpdateEpicModal: () => null }));
vi.mock("@/components/issues/delete-issue-modal", () => ({ DeleteIssueModal: () => null }));
vi.mock("@/components/issues/issue-detail/links/create-update-link-modal", () => ({
  IssueLinkCreateUpdateModal: () => null,
}));
vi.mock("@/components/issues/issue-detail-widgets/links/helper", () => ({ useLinkOperations: () => ({}) }));
vi.mock("@/components/issues/issue-detail-widgets/sub-issues/helper", () => ({ useSubIssueOperations: () => ({}) }));
vi.mock("@/components/core/modals/existing-issues-list-modal", () => ({
  ExistingIssuesListModal: ({
    isOpen,
    handleOnSubmit,
  }: {
    isOpen: boolean;
    handleOnSubmit: (d: object[]) => Promise<void>;
  }) =>
    isOpen ? (
      <button type="button" onClick={() => void handleOnSubmit([{ id: "i2" }])}>
        submit relation
      </button>
    ) : null,
}));

const { ActivityMessage } = await import("@/components/core/activity");
const { IssueActivityItem } = await import("@/components/issues/issue-detail/issue-activity/activity/activity-list");
const { IssueRelationStore } = await import("@/store/issue/issue-details/relation.store");
const { RelationsCollapsibleContent } = await import("@/components/issues/issue-detail-widgets/relations/content");
const { IssueDetailWidgetModals } = await import("@/components/issues/issue-detail-widgets/issue-detail-widget-modals");

afterEach(cleanup);
beforeEach(() => {
  m.toast.mockReset();
  blocksStore.take("i1", { blocked_by: [], blocking: [] });
});

describe("the activity list", () => {
  it("renders a block's row by its text", () => {
    m.rows.r = {
      field: "blocked_by",
      verb: "updated",
      comment: "block closed: KEY-2 › Release is done",
      old_value: null,
    };
    const { container } = render(<IssueActivityItem activityId="r" ends={undefined} />);
    expect(container.textContent).toBe("block closed: KEY-2 › Release is done");
  });
});

describe("the profile and workspace feeds", () => {
  const message = (activity: object) =>
    render(
      <MemoryRouter>
        <ActivityMessage activity={activity as never} />
      </MemoryRouter>
    ).container.textContent;

  it("show a block's row by its text, and upstream's relation rows as before", () => {
    expect(
      message({ field: "blocking", comment: "removed a block: KEY-1 › Build waits on KEY-2", old_value: "KEY-1" })
    ).toBe("removed a block: KEY-1 › Build waits on KEY-2");
    expect(
      message({ field: "blocked_by", comment: "added blocked_by relation", old_value: "", new_value: "KEY-2" })
    ).toBe("marked this work item is being blocked by KEY-2.");
  });
});

describe("the relations store", () => {
  const options = { blocked_by: {}, blocking: {}, relates_to: {} } as never;
  const store = () => {
    const addIssue = vi.fn();
    const s = new IssueRelationStore({ rootIssueStore: { issues: { addIssue } } } as never);
    return { s, addIssue };
  };

  it("keeps step blocks out of the whole-item relations and counts them", async () => {
    m.list.mockResolvedValue({ blocked_by: [wholeRow(), row()], blocking: [], relates_to: [] });
    const { s, addIssue } = store();
    await s.fetchRelations("ws", "p1", "i1");
    expect(s.getRelationsByIssueId("i1")?.blocked_by).toEqual(["i3"]);
    expect(addIssue).toHaveBeenCalledTimes(1);
    expect(blocksStore.rows("i1", "blocked_by")).toEqual([row()]);
    expect(s.getRelationCountByIssueId("i1", options)).toBe(2);
  });

  it("counts an item with only step blocks, so its panel shows", async () => {
    m.list.mockResolvedValue({ blocked_by: [], blocking: [row({ relation_type: "blocking" })], relates_to: [] });
    const { s } = store();
    await s.fetchRelations("ws", "p1", "i1");
    expect(s.getRelationCountByIssueId("i1", options)).toBe(1);
  });
});

describe("the relations panel", () => {
  const show = () =>
    render(
      <MemoryRouter>
        <RelationsCollapsibleContent workspaceSlug="ws" issueId="i1" disabled={false} />
      </MemoryRouter>
    );

  it("shows a group that holds only step blocks, with its rows", () => {
    m.relations = { blocked_by: [], blocking: [], relates_to: [] };
    blocksStore.take("i1", { blocked_by: [row()], blocking: [] });
    show();
    expect(screen.getByText("Build ← KEY-2 › Release")).toBeTruthy();
    expect(screen.queryByText("Blocking")).toBeNull();
  });

  it("shows whole-item relations as before", () => {
    m.relations = { blocked_by: ["i3"], blocking: [], relates_to: ["i4"] };
    show();
    expect(screen.getByText("item i3")).toBeTruthy();
    expect(screen.getByText("item i4")).toBeTruthy();
    expect(screen.queryAllByRole("link")).toEqual([]);
  });
});

describe("adding a whole-item relation", () => {
  it("toasts the API's reason when it's refused", async () => {
    m.createRelation.mockRejectedValue({ error: "That block would make a loop: KEY-1 → KEY-2 → KEY-1" });
    render(
      <IssueDetailWidgetModals workspaceSlug="ws" projectId="p1" issueId="i1" issueServiceType={"ISSUE" as never} />
    );
    await userEvent.click(screen.getByRole("button", { name: "submit relation" }));
    await vi.waitFor(() =>
      expect(m.toast).toHaveBeenCalledWith({
        type: "error",
        title: "Relation not saved",
        message: "That block would make a loop: KEY-1 → KEY-2 → KEY-1",
      })
    );
  });
});
