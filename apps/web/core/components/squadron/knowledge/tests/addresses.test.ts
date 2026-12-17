/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { addressPath, findAddresses, inboxPath } from "../addresses";

const EXT = path.resolve(__dirname, "../../../../../../api/plane/ext");
type TSample = { text: string; entries: string[]; docs: string[] };
const samples: TSample[] = JSON.parse(readFileSync(path.join(EXT, "tests/address_samples.json"), "utf8"));

describe("findAddresses", () => {
  it.each(samples)("reads what the server reads: $text", ({ text, entries, docs }) => {
    const found = findAddresses(text);
    expect(found.filter(({ address }) => address.includes("#")).map(({ address }) => address)).toEqual(entries);
    expect(found.filter(({ address }) => !address.includes("#")).map(({ address }) => address)).toEqual(docs);
    for (const { address, start, end } of found) expect(text.slice(start, end)).toBe(address);
  });
});

describe("paths", () => {
  it("keeps an entry's key in the address, not as a page anchor", () => {
    expect(addressPath("acme", "feature:EP/steps#R1")).toBe("/acme/knowledge/?address=feature%3AEP%2Fsteps%23R1");
  });

  it("serves the inbox where the push opens it", () => {
    const notify = readFileSync(path.join(EXT, "knowledge/notify.py"), "utf8");
    expect(notify).toContain(`INBOX = "${inboxPath("{slug}")}"`);
  });
});
