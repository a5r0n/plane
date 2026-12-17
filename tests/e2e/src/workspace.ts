/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { randomBytes } from "node:crypto";
import { ApiClient, BrowserSession } from "./plane";

export const PASSWORD = "Plane-e2e-correct-horse-42";

export type Workspace = {
  workspaceSlug: string;
  projectId: string;
  apiKey: string;
  agentKey: string; // a second user's, a plain member of the workspace and project
};

/** Signs up a second user, adds them to the workspace and project as a member, and returns their API key. */
async function addAgent(owner: BrowserSession, slug: string, projectId: string): Promise<string> {
  const email = `agent-${slug}@plane.local`;
  const agent = new BrowserSession();
  const signedUp = await agent.submitForm("/auth/sign-up/", { email, password: PASSWORD });
  const error = signedUp.searchParams.get("error_code");
  if (error) throw new Error(`agent sign-up failed: ${error} ${signedUp.searchParams.get("error_message")}`);

  const invitations = `/api/workspaces/${slug}/invitations/`;
  await owner.json(invitations, { method: "POST", body: JSON.stringify({ emails: [{ email, role: 15 }] }) });
  const [invitation] = await agent.json<{ id: string }[]>("/api/users/me/workspaces/invitations/");
  const joined = await agent.request("/api/users/me/workspaces/invitations/", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ invitations: [invitation.id] }),
  });
  if (!joined.ok) throw new Error(`agent join failed: ${joined.status} ${await joined.text()}`);

  const me = await agent.json<{ id: string }>("/api/users/me/");
  await owner.json(`/api/workspaces/${slug}/projects/${projectId}/members/`, {
    method: "POST",
    body: JSON.stringify({ members: [{ member_id: me.id, role: 15 }] }),
  });
  const { token } = await agent.json<{ token: string }>("/api/users/api-tokens/", {
    method: "POST",
    body: JSON.stringify({ label: slug }),
  });
  return token;
}

/** A new workspace of `owner`, with the project E2E and an agent. A file whose flows need an empty one makes its own. */
export async function createWorkspace(owner: BrowserSession): Promise<Workspace> {
  const slug = `e2e-${randomBytes(4).toString("hex")}`;
  await owner.json("/api/workspaces/", { method: "POST", body: JSON.stringify({ name: slug, slug }) });
  const { token } = await owner.json<{ token: string }>("/api/users/api-tokens/", {
    method: "POST",
    body: JSON.stringify({ label: slug }),
  });
  const project = await new ApiClient(token, slug).call<{ id: string }>("POST", "projects/", {
    name: "E2E",
    identifier: "E2E",
  });
  return {
    workspaceSlug: slug,
    projectId: project.id,
    apiKey: token,
    agentKey: await addAgent(owner, slug, project.id),
  };
}
