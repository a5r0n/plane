/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TBaseline, TReadiness } from "../knowledge/types";

/** What the baseline stands for, in words that are true of how it was set. */
export const since = (baseline: TBaseline, nameOf: (id: string) => string | undefined) => {
  if (baseline.via === "approval" && baseline.by_owner && baseline.by) {
    if (baseline.by_you) return "since you approved";
    const name = nameOf(baseline.by);
    if (name) return `since ${name} approved`;
  }
  if (baseline.via === "start") return "since work started";
  return "since its baseline";
};

export const changesLine = (count: number, baseline: TBaseline, nameOf: (id: string) => string | undefined) => {
  const when = since(baseline, nameOf);
  if (count === 0) return `No changes ${when}`;
  return `${count} ${count === 1 ? "change" : "changes"} ${when}`;
};

/** Every readiness problem on one line. */
export const readinessLine = (readiness: TReadiness | null) =>
  readiness?.reasons.length ? `Not ready: ${readiness.reasons.map((row) => row.text).join(" · ")}` : "";
