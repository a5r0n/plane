/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/// <reference lib="dom" />
/// <reference lib="dom.iterable" />
import { chromium, type Browser, type Locator, type Page } from "playwright-core";
import { afterAll, beforeAll, expect } from "vitest";
import { WEB_URL } from "./plane";

export const DESKTOP = { width: 1280, height: 800 };
export const PHONE = { width: 390, height: 844 };

/** A real browser for the calling file. `open` gives a fresh page of the web app, signed in by `cookie`. */
export const useBrowser = () => {
  let browser: Browser;
  beforeAll(async () => {
    browser = await chromium.launch();
  });
  afterAll(() => browser?.close());

  const open = async (cookie: string, path: string, viewport = DESKTOP): Promise<Page> => {
    const phone = viewport.width < 768;
    const context = await browser.newContext({ baseURL: WEB_URL, viewport, isMobile: phone, hasTouch: phone });
    context.setDefaultTimeout(20_000);
    await context.addCookies(
      cookie.split("; ").map((pair) => {
        const at = pair.indexOf("=");
        return { name: pair.slice(0, at), value: pair.slice(at + 1), url: WEB_URL };
      })
    );
    // on a first visit Plane's sidebar covers most of a phone; it remembers being closed
    if (phone) await context.addInitScript(() => localStorage.setItem("app_sidebar_collapsed", "true"));
    const page = await context.newPage();
    await page.goto(path);
    return page;
  };
  return { open };
};

/** The boxes in `root`, and the page itself, that scroll or cut off sideways. Text cut by an ellipsis is meant to,
 * a code block scrolls in its own box, and a box of 1px is a label for screen readers. */
export const overflowIn = (root: Locator) =>
  root.evaluate((top) =>
    [document.documentElement, top, ...top.querySelectorAll("*")]
      .filter((el) => {
        const style = getComputedStyle(el);
        const clips = el === document.documentElement || style.overflowX !== "visible";
        const meant = style.textOverflow === "ellipsis" || el.tagName === "PRE";
        return clips && !meant && el.clientWidth > 1 && el.scrollWidth > el.clientWidth + 1;
      })
      .map((el) => `${el.tagName}.${el.className} ${el.scrollWidth} > ${el.clientWidth}`)
  );

/** The same for all of a page: the app's shell, with its top bar and sidebars, has a <main> around the page's own. */
export const sidewaysOverflow = (page: Page) => overflowIn(page.locator("main").last());

/** Every control in `root` that shows, with its size on screen. */
export const controlsIn = (root: Locator) =>
  root.evaluate((top) =>
    [...top.querySelectorAll('button, a, summary, input, textarea, select, [role="button"]')]
      .map((el) => {
        const box = el.getBoundingClientRect();
        const name = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 60);
        return { tag: el.tagName.toLowerCase(), name, width: box.width, height: box.height };
      })
      .filter((box) => box.width > 0 && box.height > 0)
  );

/** At phone width, in this state: nothing to tap in `root` is under 44px either way, and nothing scrolls sideways. */
export const expectFits = async (root: Locator, state: string) => {
  const boxes = await controlsIn(root);
  expect(boxes.length, state).toBeGreaterThan(0);
  expect(
    boxes.filter((box) => box.width < 44 || box.height < 44),
    state
  ).toEqual([]);
  expect(await overflowIn(root), state).toEqual([]);
  return boxes;
};
