/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

type TRow = { verb?: string; new_value?: string | null };

type TValue = {
  pr?: string;
  login?: string | null;
  head_sha?: string | null;
  merge_sha?: string | null;
  state?: string;
  has_body?: boolean;
  verdict?: string;
  failed?: string[];
};

export type TGithubActivity = {
  /** Shown in place of the Plane actor: the GitHub login, or "CI". */
  who: string;
  action: string;
  pr?: { url: string; label: string };
  suffix?: string;
  sha?: string;
  /** Shown after the sha, so a long list can't push the link and sha out of the one-line row. */
  tail?: string;
};

const PR_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/(\d+)$/;
const SHA = /^[0-9a-f]{7,40}$/i;

const REVIEW: Record<string, string> = {
  approved: "approved",
  changes_requested: "requested changes on",
  commented: "commented on",
};

const parse = (value?: string | null): TValue | null => {
  if (!value) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as TValue) : null;
  } catch {
    return null;
  }
};

const short = (sha?: string | null) => (sha && SHA.test(sha) ? sha.slice(0, 7) : undefined);

const link = (url?: string) => {
  const match = url ? PR_URL.exec(url) : null;
  return match && url ? { url, label: `#${match[1]}` } : undefined;
};

/** A `field: github` activity row as parts to render, or null for verbs that stay hidden. */
export const describeGithubActivity = (row: TRow): TGithubActivity | null => {
  const value = parse(row.new_value);
  if (!value) return null;
  const who = value.login || "GitHub";
  const pr = link(value.pr);
  switch (row.verb) {
    case "merged":
      return { who, action: "merged", pr, suffix: short(value.merge_sha) && "as", sha: short(value.merge_sha) };
    case "closed":
      return { who, action: "closed", pr, suffix: "without merging" };
    case "reopened":
      return { who, action: "reopened", pr };
    case "review": {
      const action = value.state ? REVIEW[value.state] : undefined;
      // a comment review with no body is the wrapper GitHub sends around inline comments
      if (!action || (value.state === "commented" && !value.has_body)) return null;
      return { who, action, pr };
    }
    case "ci": {
      const sha = short(value.head_sha);
      const at = sha ? "at" : undefined;
      if (value.verdict === "passed") return { who: "CI", action: "passed on", pr, suffix: at, sha };
      if (value.verdict === "didn't run") return { who: "CI", action: "didn't run on", pr, suffix: at, sha };
      if (value.verdict === "failed") {
        const names = (value.failed ?? []).join(", ");
        return { who: "CI", action: "failed on", pr, suffix: at, sha, tail: names ? `: ${names}` : undefined };
      }
      return null;
    }
    default:
      return null;
  }
};
