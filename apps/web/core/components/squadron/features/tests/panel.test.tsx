/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { openedBy, renderAt } from "../../knowledge/tests/fixtures";
import type { TFeaturesPanel } from "../../knowledge/types";

const api = vi.hoisted(() => ({ featuresPanel: vi.fn() }));
vi.mock("../../knowledge/service", async (original) => ({ ...(await original<object>()), knowledge: api }));

const { FeaturesPanel } = await import("../panel");

beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

const row = (item: string, name: string, state = "Doing") => ({ item, name, state });
const exports = { address: "feature:EP/exports", name: "Exports", status: "live", summary: "As a file.", items: [] };
const sharing = { address: "feature:EP/sharing", name: "Sharing", status: "beta", summary: "", items: [] };

const open = (data: Partial<TFeaturesPanel>) => {
  api.featuresPanel.mockResolvedValue({ epic: false, features: [], without: [], ...data });
  return renderAt("/acme/browse/EP-1/", <FeaturesPanel workspaceSlug="acme" projectId="p1" issueId="i1" />);
};

it("shows nothing for an item that names no feature, or an epic with only bare items", async () => {
  const { container } = open({ epic: true, without: [row("EP-2", "Bare")] });
  await waitFor(() => expect(api.featuresPanel).toHaveBeenCalledWith("acme", "p1", "i1"));
  await new Promise((resolve) => setTimeout(resolve, 50)); // its answer has rendered
  expect(container.querySelector("[data-squadron]")).toBeNull();
});

it("lists an item's features by name, then with their status and a link each", async () => {
  const { router } = open({ features: [exports, sharing] });
  const head = await screen.findByRole("button", { name: /^Features/ });
  expect(head.textContent).toBe("FeaturesExports, Sharing");
  expect(screen.queryByRole("link")).toBeNull();
  await userEvent.click(head);
  const [first] = screen.getAllByRole("listitem");
  expect(first.textContent).toBe("ExportsAs a file.live");
  expect(screen.getAllByRole("button")).toEqual([head]); // no counts, and nothing to edit
  await userEvent.click(within(first).getByRole("link", { name: "Exports" }));
  await waitFor(() => expect(openedBy(router)).toBe("feature:EP/exports"));
});

it("opens the items behind an epic's count, and names those with no feature", async () => {
  const items = [row("EP-2", "Child"), row("EP-3", "Deep", "Done")];
  open({ epic: true, features: [{ ...exports, items }, sharing], without: [row("EP-4", "Bare")] });
  await userEvent.click(await screen.findByRole("button", { name: /^Features its items change/ }));
  expect(screen.getByText(/name no feature/).textContent).toContain("EP-4 Bare");
  expect(screen.queryByRole("link", { name: "EP-2 Child" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Items that change Exports: 2" }));
  expect(screen.getByRole("link", { name: "EP-3 Deep" }).getAttribute("href")).toBe("/acme/browse/EP-3/");
  expect(screen.getByRole("link", { name: "EP-3 Deep" }).closest("li")?.textContent).toBe("EP-3 DeepDone");
});
