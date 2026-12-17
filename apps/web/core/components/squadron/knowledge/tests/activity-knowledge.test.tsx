/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { cleanup, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proposal, renderAt } from "./fixtures";

const rows = vi.hoisted(() => ({}) as Record<string, object>);
const api = vi.hoisted(() => ({ revision: vi.fn() }));

vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block", () => ({
  IssueActivityBlockComponent: ({ children, icon }: { children: ReactNode; icon: ReactNode }) => (
    <div data-testid="row">
      <i data-testid="icon">{icon}</i>
      {children}
    </div>
  ),
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ activity: { getActivityById: (id: string) => rows[id] }, comment: {} }),
}));
vi.mock("@/components/relations", () => ({ useTimeLineRelationOptions: () => ({}) }));
vi.mock("../service", async (original) => ({ ...(await original<object>()), knowledge: api }));

const { IssueActivityItem } = await import("@/components/issues/issue-detail/issue-activity/activity/activity-list");

beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

const knowledgeRow = (value: object | string) => {
  rows.k = {
    field: "knowledge",
    verb: "updated",
    comment: "changed EP-1/spec",
    new_value: typeof value === "string" ? value : JSON.stringify(value),
  };
  return renderAt("/acme/browse/EP-1/", <IssueActivityItem activityId="k" ends={undefined} />);
};

const NAMED = { revision: "r7", address: "EP-1/spec", entries: ["EP-1/spec#M1"] };

describe("a knowledge row in the item's activity", () => {
  it("names the doc and gives the revision's reason", async () => {
    api.revision.mockResolvedValue(proposal({ id: "r7", reason: "The owner asked for phone width." }));
    knowledgeRow(NAMED);
    const row = await screen.findByTestId("row");
    await waitFor(() => expect(row.textContent).toBe("changed EP-1/spec: The owner asked for phone width."));
    expect(api.revision).toHaveBeenCalledWith("acme", "r7");
    expect(screen.getByRole("link", { name: "EP-1/spec" })).toBeTruthy();
    expect(screen.getByTestId("icon").querySelector(".lucide-book-open")).toBeTruthy();
  });

  it("still names the doc when the revision can't be read", async () => {
    api.revision.mockRejectedValue({ error: "Not found" });
    knowledgeRow(NAMED);
    await waitFor(() => expect(api.revision).toHaveBeenCalled());
    expect((await screen.findByTestId("row")).textContent).toBe("changed EP-1/spec");
  });

  it("shows the row's own words when it names no revision", async () => {
    knowledgeRow("not json");
    expect((await screen.findByTestId("row")).textContent).toBe("changed EP-1/spec");
    expect(api.revision).not.toHaveBeenCalled();
  });

  it("still renders a step block's row through the same hook", async () => {
    rows.b = { field: "blocked_by", verb: "updated", comment: "added a block on its step Build: waits on EP-2" };
    renderAt("/acme/browse/EP-1/", <IssueActivityItem activityId="b" ends={undefined} />);
    expect((await screen.findByTestId("row")).textContent).toBe("added a block on its step Build: waits on EP-2");
    expect(screen.getByTestId("icon").querySelector(".lucide-book-open")).toBeNull(); // the block's own renderer
  });
});
