/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { expect, test } from "look/test";
import type { Factories } from "../seed";

const text = (section: string, body: string) => ({ op: "add", kind: "text", section, body });

const WHY = `**Why an export fails**

| Reason | When | Mail sent |
|---|---|---|
| \`expired\` | Nobody opened the file in time, or the link was replaced by a newer one | yes |
| \`refused\` | The reader may not see the report (feature:E2E/exports#T1) | yes |
| \`cancelled\` | Somebody stopped it | |`;

const CALL = `**Asking for an export**

The answer is in \`feature:E2E/exports#T1\`, and the call is:

\`\`\`json
{ "report": "weekly", "format": "pdf", "link": "https://files.example/a/very/long/path/that/does/not/fit/on/a/phone" }
\`\`\`

- **One at a time:** a new export replaces the last one.
- An export is kept for a week.

| Field | Meaning |
|---|---|
| \`report\` | The name of the report, as its page shows it in the address bar |`;

test("A doc with long entries, tables and code", async ({ app, page, look }) => {
  const plane = await app.seed(({ workspace }: Factories) => workspace());
  await plane.settle(
    "feature:E2E/exports",
    { op: "feature", name: "Exports", status: "live" },
    { op: "doc", summary: "How a report leaves as a file." },
    text("What it does", "**Who may export**\n\nAnyone who can open the report."),
    text("What it does", CALL),
    text("Rules and decisions", WHY),
    text(
      "Rules and decisions",
      `${"An old entry with no title goes on for a while. ".repeat(8)}\nIt ends on its own line.`
    )
  );
  await app.signIn("owner");
  await look("doc:feature:E2E/exports");
  await expect(page.getByRole("article")).toHaveCount(4);
});
