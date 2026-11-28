/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const rows = vi.hoisted(() => ({}) as Record<string, object>);

vi.mock("@/components/issues/issue-detail/issue-activity/activity/actions/helpers/activity-block", () => ({
  IssueActivityBlockComponent: ({ children, customUserName }: { children: ReactNode; customUserName?: string }) => (
    <div>
      <b>{customUserName}</b> {children}
    </div>
  ),
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ activity: { getActivityById: (id: string) => rows[id] } }),
}));

const { IssueGithubActivity } = await import("../activity-github");
const { describeGithubActivity } = await import("../activity");

afterEach(cleanup);

const URL = "https://github.com/a5r0n/plane/pull/32";
const HEAD = "a".repeat(40);
const MERGE = "bf9ae004a62539bd9c649fbe96cf21b5e3c42ea4";
const row = (verb: string, value: object) => ({
  field: "github",
  verb,
  new_value: JSON.stringify({ pr: URL, head_sha: HEAD, repo: "a5r0n/plane", login: "octo", ...value }),
});
const text = (verb: string, value: object = {}) => {
  rows.r = row(verb, value);
  return render(<IssueGithubActivity activityId="r" ends={undefined} />).container.textContent;
};

describe("shown verbs", () => {
  it("merged names the PR, the merge sha and who merged", () => {
    expect(text("merged", { merge_sha: MERGE, base: "squadron" })).toBe("octo merged #32 as bf9ae00");
  });

  it("closed says without merging, and by whom", () => {
    expect(text("closed")).toBe("octo closed #32 without merging");
  });

  it("reopened", () => {
    expect(text("reopened", { draft: false })).toBe("octo reopened #32");
  });

  it("reviews: approved, changes requested, and a comment with a body", () => {
    expect(text("review", { state: "approved", has_body: false })).toBe("octo approved #32");
    expect(text("review", { state: "changes_requested", has_body: true })).toBe("octo requested changes on #32");
    expect(text("review", { state: "commented", has_body: true })).toBe("octo commented on #32");
  });

  it("ci: passed, failed with names, didn't run, each with the head sha", () => {
    expect(text("ci", { verdict: "passed", failed: [] })).toBe("CI passed on #32 at aaaaaaa");
    expect(text("ci", { verdict: "failed", failed: ["lint", "test"] })).toBe("CI failed: lint, test on #32 at aaaaaaa");
    expect(text("ci", { verdict: "didn't run", failed: [] })).toBe("CI didn't run on #32 at aaaaaaa");
  });

  it("links the PR in a new tab", () => {
    rows.l = row("reopened", {});
    const { container } = render(<IssueGithubActivity activityId="l" ends={undefined} />);
    const a = container.querySelector("a");
    expect(a?.getAttribute("href")).toBe(URL);
    expect(a?.getAttribute("target")).toBe("_blank");
    expect(a?.getAttribute("rel")).toBe("noopener noreferrer");
  });
});

describe("rows as the webhook writes them", () => {
  it("a merged row", () => {
    const parts = describeGithubActivity({
      verb: "merged",
      new_value:
        '{"pr": "https://github.com/a5r0n/squadron/pull/94", "head_sha": "d67dc774e19bf7f83740c1c57e09a250ca8d7d2b", "repo": "a5r0n/squadron", "login": "squadronapp[bot]", "merge_sha": "5170df439dcdb8220630c47c0281ff668a58e3af", "base": "main"}',
    });
    expect(parts).toEqual({
      who: "squadronapp[bot]",
      action: "merged",
      pr: { url: "https://github.com/a5r0n/squadron/pull/94", label: "#94" },
      suffix: "as",
      sha: "5170df4",
    });
  });

  it("a failed ci row", () => {
    const parts = describeGithubActivity({
      verb: "ci",
      new_value:
        '{"pr": "https://github.com/a5r0n/plane/pull/34", "head_sha": "f2b5f4717d5da331830f85a079d02ed02d2162d3", "verdict": "failed", "failed": ["E2E"]}',
    });
    expect(parts).toMatchObject({ who: "CI", action: "failed: E2E on", suffix: "at", sha: "f2b5f47" });
  });
});

describe("hidden verbs", () => {
  it.each(["pushed", "draft", "comment", "checks", "base-moved", "something-new"])("%s renders nothing", (verb) => {
    expect(describeGithubActivity(row(verb, {}))).toBeNull();
    expect(text(verb)).toBe("");
  });

  it("a comment review without a body renders nothing, including older rows without has_body", () => {
    expect(text("review", { state: "commented", has_body: false })).toBe("");
    expect(text("review", { state: "commented" })).toBe("");
  });

  it("an unknown review state or ci verdict renders nothing", () => {
    expect(text("review", { state: "dismissed", has_body: true })).toBe("");
    expect(text("ci", { verdict: "pending" })).toBe("");
  });
});

describe("unexpected values", () => {
  it("bad JSON renders nothing", () => {
    expect(describeGithubActivity({ verb: "merged", new_value: "{not json" })).toBeNull();
    expect(describeGithubActivity({ verb: "merged", new_value: null })).toBeNull();
  });

  it("a PR url that isn't github.com is not linked", () => {
    const parts = describeGithubActivity(row("closed", { pr: "javascript:alert(1)" }));
    expect(parts?.pr).toBeUndefined();
  });

  it("falls back to GitHub when the login is missing", () => {
    expect(text("closed", { login: null })).toBe("GitHub closed #32 without merging");
  });
});
