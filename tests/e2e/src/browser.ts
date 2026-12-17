/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/// <reference lib="dom" />
/// <reference lib="dom.iterable" />
import { chromium, type Browser, type Page } from "playwright-core";
import { afterAll, beforeAll } from "vitest";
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

/** The boxes of the page itself that scroll or cut off sideways; text cut by an ellipsis is meant to. */
export const sidewaysOverflow = (page: Page) =>
  page.evaluate(() => {
    // the app's shell, with its top bar and sidebars, has a <main> around the page's own
    const main = [...document.querySelectorAll("main")].at(-1);
    if (!main) return ["no page"];
    return [document.documentElement, main, ...main.querySelectorAll("*")]
      .filter((el) => {
        const style = getComputedStyle(el);
        const clips = el === document.documentElement || style.overflowX !== "visible";
        return clips && style.textOverflow !== "ellipsis" && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1;
      })
      .map((el) => `${el.tagName}.${el.className} ${el.scrollWidth} > ${el.clientWidth}`);
  });
