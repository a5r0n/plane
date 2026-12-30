/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { writeFile } from "node:fs/promises";
import type { TestProject } from "vitest/node";
import { BrowserSession } from "./plane";
import { createWorkspace, PASSWORD, type Workspace } from "./workspace";

export type Stack = Workspace & { cookie: string; userId: string };

declare module "vitest" {
  export interface ProvidedContext {
    stack: Stack;
  }
}

const EMAIL = "e2e@plane.local";

// mounted into the API and the GitHub worker by docker-compose-e2e.yml
const STEP_EFFECTS = new URL("../.config/step-effects.json", import.meta.url);
const GITHUB_REPOS = new URL("../.config/github-repos", import.meta.url);
/** The repo whose webhook events land in the suite's project. */
export const REPO = "e2e/app";

/** Signs in as the instance's admin, signed up the way a new user would; reruns against the same stack reuse them. */
export async function signInAdmin(): Promise<{ user: BrowserSession; userId: string }> {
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
  // the web app sends a user who hasn't finished these to its welcome pages
  const finish = (route: string, done: string) =>
    user.json(`/api/users/me/${route}/`, { method: "PATCH", body: JSON.stringify({ [done]: true }) });
  await finish("onboard", "is_onboarded");
  await finish("tour-completed", "is_tour_completed");
  return { user, userId: me.id };
}

/** Sets the stack up over HTTP as a new user would. */
export default async function setup(project: TestProject) {
  const { user, userId } = await signInAdmin();
  const workspace = await createWorkspace(user);
  await writeFile(STEP_EFFECTS, JSON.stringify({ owners: [userId] }), { mode: 0o644 });
  await writeFile(GITHUB_REPOS, `${REPO}=${workspace.projectId}`, { mode: 0o644 });

  project.provide("stack", {
    cookie: user.cookieHeader,
    userId,
    ...workspace,
  });
}
