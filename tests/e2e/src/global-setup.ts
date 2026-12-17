/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { randomBytes } from "node:crypto";
import { writeFile } from "node:fs/promises";
import type { TestProject } from "vitest/node";
import { ApiClient, BrowserSession } from "./plane";

export type Stack = {
  cookie: string;
  userId: string;
  workspaceSlug: string;
  projectId: string;
  apiKey: string;
  agentKey: string; // a second user's, a plain member of the workspace and project
};

declare module "vitest" {
  export interface ProvidedContext {
    stack: Stack;
  }
}

const EMAIL = "e2e@plane.local";
const PASSWORD = "Plane-e2e-correct-horse-42";

// mounted into the API and the GitHub worker by docker-compose-e2e.yml
const STEP_EFFECTS = new URL("../.config/step-effects.json", import.meta.url);
const GITHUB_REPOS = new URL("../.config/github-repos", import.meta.url);
/** The repo whose webhook events land in the suite's project. */
export const REPO = "e2e/app";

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

/** Sets the stack up over HTTP as a new user would; reruns against the same stack reuse the admin. */
export default async function setup(project: TestProject) {
  // an instance set up by an earlier run refuses a second admin; signing in then is enough
  await new BrowserSession().submitForm("/api/instances/admins/sign-up/", {
    email: EMAIL,
    password: PASSWORD,
    first_name: "E2E",
    company_name: "E2E",
  });
  const user = new BrowserSession();
  const signedIn = await user.submitForm("/auth/sign-in/", { email: EMAIL, password: PASSWORD });
  const error = signedIn.searchParams.get("error_code");
  if (error) throw new Error(`sign-in failed: ${error} ${signedIn.searchParams.get("error_message")}`);

  const me = await user.json<{ id: string }>("/api/users/me/");
  const slug = `e2e-${randomBytes(4).toString("hex")}`;
  await user.json("/api/workspaces/", { method: "POST", body: JSON.stringify({ name: slug, slug }) });
  const { token } = await user.json<{ token: string }>("/api/users/api-tokens/", {
    method: "POST",
    body: JSON.stringify({ label: slug }),
  });
  const project_ = await new ApiClient(token, slug).call<{ id: string }>("POST", "projects/", {
    name: "E2E",
    identifier: "E2E",
  });

  const agentKey = await addAgent(user, slug, project_.id);
  await writeFile(STEP_EFFECTS, JSON.stringify({ owners: [me.id] }), { mode: 0o644 });
  await writeFile(GITHUB_REPOS, `${REPO}=${project_.id}`, { mode: 0o644 });

  project.provide("stack", {
    cookie: user.cookieHeader,
    userId: me.id,
    workspaceSlug: slug,
    projectId: project_.id,
    apiKey: token,
    agentKey,
  });
}
