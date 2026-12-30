/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { addressPath, findAddresses } from "../addresses";
import { Markdown } from "../markdown";
import { renderAt } from "./fixtures";

afterEach(cleanup);

const draw = (text: string, props: Partial<Parameters<typeof Markdown>[0]> = {}) =>
  renderAt("/acme/knowledge/", <Markdown text={text} {...props} />).container;
const links = (root: HTMLElement) => [...root.querySelectorAll("a")].map((link) => link.getAttribute("href"));
const texts = (root: HTMLElement, selector: string) =>
  [...root.querySelectorAll(selector)].map((element) => element.textContent);

describe("what it formats", () => {
  it("draws bold, lists, code and a code block", () => {
    const root = draw('**Bold** and `code`\n\n- one\n- two\n\n3. three\n\n```json\n{ "a": 1,\n  "b": 2 }\n```');
    expect(texts(root, "strong")).toEqual(["Bold"]);
    expect(texts(root, "ul li")).toEqual(["one", "two"]);
    expect(root.querySelector("ol")?.getAttribute("start")).toBe("3");
    expect(texts(root, "p code")).toEqual(["code"]);
    expect(texts(root, "pre")).toEqual(['{ "a": 1,\n  "b": 2 }']);
    expect(root.querySelector("pre")?.className).toContain("overflow-x-auto");
  });

  it("names the cells of a table of three columns after them, for a phone, and leaves out the empty ones", () => {
    const root = draw("| Reason | When | Sent |\n|---|---|---|\n| late | after a day | yes |\n| gone | | no |");
    expect(root.querySelector("table")?.className).toContain("max-md:block");
    const [first, second] = [...root.querySelectorAll("tbody tr")].map((row) => Array.from(row.querySelectorAll("td")));
    expect(first.map((cell) => cell.textContent)).toEqual(["late", "Whenafter a day", "Sentyes"]);
    expect(first.every((cell) => cell.className.includes("max-md:flex"))).toBe(true);
    expect(second[1].className).toContain("max-md:hidden");
  });

  it("keeps a table of two columns a table", () => {
    const root = draw("| Field | Meaning |\n|---|---|\n| a | b |");
    expect(root.querySelector("table")?.className).not.toContain("max-md:block");
    expect(texts(root, "td")).toEqual(["a", "b"]);
    expect(root.querySelector("td")?.className).not.toContain("max-md:flex");
  });

  it("opens a web link in a new tab", () => {
    const link = draw("See [the site](https://site.example/a).").querySelector("a");
    expect([link?.textContent, link?.getAttribute("href")]).toEqual(["the site", "https://site.example/a"]);
    expect([link?.target, link?.rel]).toEqual(["_blank", "noopener noreferrer"]);
  });

  it("puts its lead word on the first line", () => {
    expect(texts(draw("It helps.\n\nA lot.", { lead: "Why:" }), "p")).toEqual(["Why: It helps.", "A lot."]);
    expect(texts(draw("- one", { lead: "Why:" }), "p")).toEqual(["Why: "]);
  });
});

describe("what it never does", () => {
  it.each([
    '<img src="https://elsewhere.example/a.png" onerror="alert(1)">',
    "<script>alert(1)</script>",
    "a <b onclick=alert(1)>bold</b> <!-- word -->",
    '<iframe src="https://elsewhere.example"></iframe>',
  ])("runs or hides the HTML %s", (html) => {
    const root = draw(html);
    expect(root.textContent).toBe(html);
    expect(root.querySelector("img, script, b, iframe")).toBeNull();
  });

  it.each([
    "![A photo](https://elsewhere.example/a.png)",
    "![A photo][one]\n\n[one]: https://elsewhere.example/a.png",
    "[![A photo](https://elsewhere.example/a.png)](https://elsewhere.example)",
    "![ref:terms#S1](https://elsewhere.example/a.png)",
  ])("loads the image in %s", (text) => {
    const root = draw(text);
    expect(root.querySelector("img, picture, video, source, link, object, [src], [style]")).toBeNull();
    expect(root.textContent).toContain(text.includes("A photo") ? "A photo" : "ref:terms#S1");
  });

  it.each(["[go](javascript:alert(1))", "<javascript:alert(1)>", "[go](data:text/html,x)", "[go](docs/a.md)"])(
    "makes a link of %s",
    (text) => {
      const root = draw(text);
      expect(links(root)).toEqual([]);
      expect(root.textContent).toBe(text);
    }
  );

  it.each(["[^1]: A note.", "Text[^1]\n\n[^1]: A note.", "| a | b |\n|---|---|\n| 1 | 2 | lost |"])(
    "drops a part of %s",
    (text) => expect(draw(text).textContent?.replaceAll("\n", "")).toBe(text.replaceAll("\n", ""))
  );
});

const EXT = path.resolve(__dirname, "../../../../../../api/plane/ext");
const samples: { text: string; entries: string[]; docs: string[] }[] = JSON.parse(
  readFileSync(path.join(EXT, "tests/address_samples.json"), "utf8")
);
const paths = (text: string) => findAddresses(text).map(({ address }) => addressPath("acme", address));

describe("the addresses in it", () => {
  const fence = "```";
  const wraps: [string, (text: string) => string][] = [
    ["plain", (text) => text],
    ["in code marks", (text) => `\`\` ${text} \`\``],
    ["in a code block", (text) => `${fence}\n${text}\n${fence}`],
    ["after a fence", (text) => `${fence}${text.replaceAll("`", "")}\nx\n${fence}`],
    ["in a cell", (text) => `| a |\n|---|\n| ${text.replaceAll("\n", " ")} |`],
    ["in a list", (text) => `- ${text}`],
  ];
  for (const [name, wrap] of wraps)
    it.each(samples)(`are all links, ${name}: $text`, ({ text }) => {
      expect(links(draw(wrap(text))).filter((href) => href?.startsWith("/acme/"))).toEqual(paths(wrap(text)));
    });

  it.each(["[the rule](charter#R1)", "[the rule](feature:EP/steps#R1)", "<feature:EP/steps#R1>"])(
    "stay links written as %s",
    (text) => {
      const root = draw(text);
      expect(links(root)).toEqual(paths(text));
      expect(root.querySelector("a")?.target).toBe("");
    }
  );

  it("stay links in the head of a wide table, which a phone hides", () => {
    const root = draw("| charter#R1 | b | charter#R2 |\n|---|---|---|\n| 1 | 2 | 3 |");
    expect(links(root.querySelector("tbody") as HTMLElement)).toEqual(paths("charter#R1 charter#R2"));
  });
});

describe("its line breaks", () => {
  it("keeps a single one, and starts a paragraph at an empty line", () => {
    const root = draw("one\ntwo\n\nthree");
    expect(root.querySelectorAll("br")).toHaveLength(1);
    expect(texts(root, "p").map((text) => text?.replace(/\s/, ""))).toEqual(["onetwo", "three"]);
  });

  it("makes no heading of a line above dashes, and no code of an indented one", () => {
    const root = draw("one\n---\n    two");
    expect(root.querySelector("h2, pre, code")).toBeNull();
    expect(texts(root, "p")).toEqual(["one", "two"]);
  });
});

describe("a long entry, folded", () => {
  const folded = (text: string) => texts(draw(text, { shape: "folded" }), "p");

  it.each([
    ["**Title**\n\nOne.\n\nTwo.", ["Title", "2 paragraphs"]],
    ["**Title**\nmore words", ["Title", "1 paragraph"]],
    ["**A phrase.** And then more.\n\nTwo.", ["A phrase.", "2 paragraphs"]],
    ["**A phrase**: and more.", ["A phrase", "1 paragraph"]],
    ["# Title\n\n- one\n- two", ["Title", "A list with 2 items"]],
    ["**T**\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\nOne.\n\nTwo.", ["T", "A table with 2 rows, 2 paragraphs"]],
    ["**T**\n\n```\nx\n```\n\n```\ny\n```", ["T", "2 code blocks"]],
    ["| a | b |\n|---|---|\n| 1 | 2 |", ["A table with 1 row"]],
    ["No title here.\n\nMore.", ["No title here.", "2 paragraphs"]],
    ["**Bold** words that aren't a title.", ["Bold words that aren't a title.", "1 paragraph"]],
  ])("%j shows %j", (text, shown) => expect(folded(text)).toEqual(shown));

  it("cuts one with no title at two lines", () => {
    expect(draw("No title.", { shape: "folded" }).querySelector(".line-clamp-2")?.textContent?.trim()).toBe(
      "No title."
    );
  });
});

it("puts all of an entry on one line, with its code and links", () => {
  const root = draw("Keep `this` and\ncharter#R1.\n\n- one\n- two", { shape: "line" });
  expect(root.querySelectorAll("p, li, br")).toHaveLength(1);
  expect(root.textContent?.trim()).toBe("Keep this and charter#R1. one two");
  expect(texts(root, "code")).toEqual(["this"]);
  expect(links(root)).toEqual(paths("charter#R1"));
});
