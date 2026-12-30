/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { execFileSync } from "node:child_process";
import { writeFile } from "node:fs/promises";
import type { Page } from "@playwright/test";
import type { ApiClient, BrowserSession } from "../e2e/src/plane";

type Item = { id: string; sequence_id: number };
type Revision = { id: string; status: string };

/** The test's workspace, which the screens' paths are in. */
export const here = { slug: "-", projectId: "-", url: "", cookie: "" };

export type Factories = { workspace: () => Promise<Awaited<ReturnType<typeof workspace>>> };

const patch = (session: BrowserSession, path: string, body: object) =>
  session.json<{ id: string }>(path, { method: "PATCH", body: JSON.stringify(body) });

/** A workspace of the owner's, with the project E2E and an agent, and what fills it. Its names are the same in every run. */
export async function workspace(env: Record<string, string>) {
  const url = `http://127.0.0.1:${env.E2E_WEB_PORT}`;
  // the e2e helpers read these as they load, so not before look has picked the port
  Object.assign(process.env, { E2E_API_URL: url, E2E_WEB_URL: url });
  const { signInAdmin } = await import("../e2e/src/global-setup");
  const { ApiClient: Client, BrowserSession: Session } = await import("../e2e/src/plane");
  const { createWorkspace, PASSWORD } = await import("../e2e/src/workspace");

  const { user, userId } = await signInAdmin();
  // Redis holds the limits on requests a minute, which tests would use up, and an answer that Plane isn't set up yet,
  // when a health check asked during the sign-up.
  execFileSync("docker", ["--context", "default", "exec", `${env.LOOK_STACK}-redis-1`, "valkey-cli", "flushall"]);
  await writeFile(`/tmp/${env.LOOK_STACK}/config/step-effects.json`, JSON.stringify({ owners: [userId] }));
  const { workspaceSlug: slug, projectId, apiKey, agentKey } = await createWorkspace(user);
  await patch(user, `/api/workspaces/${slug}/`, { name: "Look" });
  // the web app shows a project without one with a random icon
  await patch(user, `/api/workspaces/${slug}/projects/${projectId}/`, {
    logo_props: { in_use: "icon", icon: { name: "Folder", color: "#6d7b8a", background_color: "#6d7b8a" } },
  });
  const member = new Session();
  await member.submitForm("/auth/sign-in/", { email: `agent-${slug}@plane.local`, password: PASSWORD });
  const { id: agentId } = await patch(member, "/api/users/me/", { first_name: "Agent", display_name: "agent" });
  Object.assign(here, { slug, projectId, url, cookie: user.cookieHeader });

  const owner: ApiClient = new Client(apiKey, slug);
  const agent: ApiClient = new Client(agentKey, slug);
  const project = `projects/${projectId}/`;
  const propose = (address: string, reason: string, ...operations: object[]) =>
    agent.call<Revision>("POST", "knowledge/revisions/", { address, reason, operations });

  return {
    owner,
    agent,
    /** A change the agent proposes to a doc. */
    propose,
    /** A change the owner accepted, where it waits on them. */
    settle: async (address: string, ...operations: object[]) => {
      const { id, status } = await propose(address, "Setup.", ...operations);
      if (status === "proposed") await owner.call("POST", `knowledge/revisions/${id}/decide/`, { decision: "accept" });
    },

    item: (name: string, fields: object = {}) => owner.call<Item>("POST", `${project}work-items/`, { name, ...fields }),

    epic: (name: string) => owner.call<Item>("POST", `${project}epics/`, { name }),

    /** The item's path: its first step done, the second waiting on the owner. */
    path: async ({ id }: Item) => {
      const steps = `${project}work-items/${id}/steps/`;
      const [plan] = await agent.call<{ id: string }[]>("POST", `${steps}set-path/`, {
        steps: [
          { title: "Plan", actor: agentId },
          { title: "Approve plan", actor: userId, detail: "The plan is in the comments." },
          { title: "Build", actor: agentId },
        ],
      });
      await agent.call("PATCH", `${steps}${plan.id}/`, { status: "done", note: "Posted." });
    },

    spec: ({ sequence_id }: Item) =>
      propose(
        `E2E-${sequence_id}/spec`,
        "What the item asks for.",
        { op: "add", kind: "goal", section: "Goal", body: "Anyone can export a report." },
        { op: "add", kind: "must_hold", section: "Must hold", body: "Old links work.", reason: "People saved them." },
        { op: "add", kind: "done", section: "Done", body: "A report downloads as a file." }
      ),

    comment: ({ id }: Item, text: string) =>
      agent.call("POST", `${project}work-items/${id}/comments/`, { comment_html: `<p>${text}</p>` }),

    property: (fields: object) => owner.call("POST", `${project}properties/`, fields),
  };
}

/** Signs the page in as the workspace's owner. */
export async function signIn(page: Page) {
  const pairs = here.cookie
    .split("; ")
    .map((pair) => [pair.slice(0, pair.indexOf("=")), pair.slice(pair.indexOf("=") + 1)]);
  await page.context().addCookies(pairs.map(([name, value]) => ({ name, value, url: here.url })));
  // on a first visit Plane's sidebar covers most of a phone; it remembers being closed
  if ((page.viewportSize()?.width ?? 0) < 768)
    await page.addInitScript(() => localStorage.setItem("app_sidebar_collapsed", "true"));
}
