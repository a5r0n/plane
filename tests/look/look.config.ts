/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { execFileSync } from "node:child_process";
import { defineAdapter, processHost } from "look";
import { here, signIn, workspace } from "./seed.ts";

/** Playwright gives the app's start 2 minutes, and a build can take longer. `look serve` has no limit, and no test. */
async function allowSlowStart() {
  const { test } = await import("look/test");
  try {
    test.info().setTimeout(1_200_000);
  } catch {}
}

const stack = processHost(
  {
    build: "./stack.sh build",
    command: "exec ./stack.sh up",
    health: "/api/instances/",
    env: ({ port }) => ({
      LOOK_STACK: `plane-look-${process.pid}-${port}`,
      E2E_WEB_PORT: String(port),
    }),
    // Every test makes a workspace of its own. Only Plane's limits on requests a minute, kept in Redis, would add up.
    reset: ({ env }) => {
      execFileSync("docker", ["--context", "default", "exec", `${env.LOOK_STACK}-redis-1`, "valkey-cli", "flushall"]);
    },
  },
  // the first start on a set of migrations runs them all
  { healthTimeout: 600_000, termTimeout: 30_000 }
);

export default defineAdapter({
  name: "plane",
  host: {
    ...stack,
    start: async (context) => {
      await allowSlowStart();
      return stack.start(context);
    },
  },
  // Getters, since each path holds the test's own workspace.
  screens: {
    get items() {
      return `/${here.slug}/projects/${here.projectId}/issues/`;
    },
    item: (number) => `/${here.slug}/browse/E2E-${number}/`,
    get epics() {
      return `/${here.slug}/projects/${here.projectId}/epics/`;
    },
    get knowledge() {
      return `/${here.slug}/projects/${here.projectId}/knowledge/`;
    },
    get inbox() {
      return `/${here.slug}/knowledge/inbox/`;
    },
    doc: (address) => `/${here.slug}/knowledge/?address=${encodeURIComponent(address)}`,
    get properties() {
      return `/${here.slug}/settings/projects/${here.projectId}/properties/`;
    },
  },
  factories: (env) => ({ workspace: () => workspace(env as Record<string, string>) }),
  signIn,
  scenarios: "scenarios",
});
