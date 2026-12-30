/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { defineAdapter, processHost } from "look";
import { here, signIn, workspace } from "./seed.ts";

const SLOW_START = 1_200_000;

/** Playwright gives the app's start 2 minutes, and a build can take longer. `look serve` has no limit, and no test. */
async function allowSlowStart() {
  const { test } = await import("look/test");
  try {
    test.info().setTimeout(SLOW_START);
  } catch {}
}

const stack = processHost(
  {
    command: "exec ./stack.sh",
    health: "/api/instances/",
    env: ({ port }) => ({
      LOOK_STACK: `plane-look-${process.pid}-${port}`,
      E2E_WEB_PORT: String(port),
    }),
    // every test makes a workspace of its own
    reset: () => {},
  },
  // builds the images, and the first start on a set of migrations runs them all
  { healthTimeout: SLOW_START, termTimeout: 30_000 }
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
