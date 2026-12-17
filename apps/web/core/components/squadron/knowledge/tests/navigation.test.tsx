/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { EUserPermissions } from "@plane/constants";

const now = vi.hoisted(() => ({ role: 0, guestsSeeAll: false }));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/hooks/store/use-app-theme", () => ({ useAppTheme: () => ({}) }));
vi.mock("@/hooks/store/use-issue-detail", () => ({ useIssueDetail: () => ({ issue: {} }) }));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ getPartialProjectById: () => ({ id: "p1", guest_view_all_features: now.guestsSeeAll }) }),
}));
vi.mock("@/hooks/store/user", () => ({
  useUserPermissions: () => ({ allowPermissions: (access: number[]) => access.includes(now.role) }),
}));

const { ProjectNavigation } = await import("@/components/workspace/sidebar/project-navigation");

afterEach(cleanup);

it.each([
  [EUserPermissions.MEMBER, false, true],
  [EUserPermissions.GUEST, true, true],
  [EUserPermissions.GUEST, false, false],
])("role %s, guests see everything %s: Knowledge in the sidebar is %s", (role, guestsSeeAll, shown) => {
  Object.assign(now, { role, guestsSeeAll });
  const element = <ProjectNavigation workspaceSlug="acme" projectId="p1" />;
  render(<RouterProvider router={createMemoryRouter([{ path: "/", element }])} />);
  expect(screen.getByText("sidebar.work_items")).toBeTruthy();
  const link = screen.queryByRole("link", { name: "sidebar.knowledge" });
  expect(link?.getAttribute("href") ?? null).toBe(shown ? "/acme/projects/p1/knowledge/" : null);
});
