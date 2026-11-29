/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { keyBytes, updatePushWorker } from "../device";
import { PushSettings } from "../push-settings";
import type { TPushApi, TPushSettings } from "../service";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const SETTINGS: TPushSettings = { needs_you: true, finished: true, lead_finished: true, leads_projects: false };

const fakeApi = (enabled: boolean, settings: Partial<TPushSettings> = {}, endpoints: string[] = []) =>
  ({
    config: vi.fn().mockResolvedValue({ enabled, public_key: enabled ? "BAEC" : null }),
    endpoints: vi.fn().mockResolvedValue(endpoints),
    settings: vi.fn().mockResolvedValue({ ...SETTINGS, ...settings }),
    updateSettings: vi.fn().mockImplementation((data) => Promise.resolve({ ...SETTINGS, ...settings, ...data })),
    subscribe: vi.fn().mockResolvedValue(undefined),
    unsubscribe: vi.fn().mockResolvedValue(undefined),
  }) satisfies TPushApi;

describe("keyBytes", () => {
  it("decodes base64url without padding", () => {
    expect(Array.from(keyBytes("BAEC_-8"))).toEqual([4, 1, 2, 255, 239]);
  });
});

describe("PushSettings", () => {
  it("renders nothing when the server has no push keys", async () => {
    const api = fakeApi(false);
    const { container } = render(<PushSettings api={api} />);
    await waitFor(() => expect(api.config).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
    expect(api.settings).not.toHaveBeenCalled();
  });

  it("says when the browser can't receive push and still shows the kinds", async () => {
    render(<PushSettings api={fakeApi(true)} />);
    expect(await screen.findByText(/can't receive push/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Enable" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Needs you" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Finished" })).toBeTruthy();
  });

  it("shows the lead switch only to a project lead", async () => {
    render(<PushSettings api={fakeApi(true)} />);
    await screen.findByRole("heading", { name: "Needs you" });
    expect(screen.queryByRole("heading", { name: "Finished in projects I lead" })).toBeNull();
    cleanup();
    render(<PushSettings api={fakeApi(true, { leads_projects: true })} />);
    expect(await screen.findByRole("heading", { name: "Finished in projects I lead" })).toBeTruthy();
  });

  it("saves a kind switch", async () => {
    const api = fakeApi(true);
    render(<PushSettings api={api} />);
    await screen.findByRole("heading", { name: "Needs you" });
    fireEvent.click(screen.getAllByRole("switch")[0]);
    await waitFor(() => expect(api.updateSettings).toHaveBeenCalledWith({ needs_you: false }));
  });

  it.each([
    [["https://fcm.googleapis.com/x"], "On for this device."],
    [[], "Off on this device."],
  ])("with server endpoints %j a subscribed browser shows %s", async (endpoints, shown) => {
    const subscription = { endpoint: "https://fcm.googleapis.com/x" };
    vi.stubGlobal("PushManager", function PushManager() {});
    vi.stubGlobal(
      "Notification",
      Object.assign(function Notification() {}, { permission: "granted" })
    );
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: {
        getRegistration: vi.fn().mockResolvedValue({
          active: { scriptURL: "https://plane.example/push-sw.js" },
          pushManager: { getSubscription: vi.fn().mockResolvedValue(subscription) },
        }),
      },
    });
    render(<PushSettings api={fakeApi(true, {}, endpoints)} />);
    expect(await screen.findByText(shown)).toBeTruthy();
    Reflect.deleteProperty(navigator, "serviceWorker");
  });

  it("enables push: permission, the push worker at /, then the subscription", async () => {
    const subscription = {
      endpoint: "https://fcm.googleapis.com/x",
      options: { applicationServerKey: null },
      toJSON: () => ({ endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "p", auth: "a" } }),
    };
    const pushManager = {
      getSubscription: vi.fn().mockResolvedValue(null),
      subscribe: vi.fn().mockResolvedValue(subscription),
    };
    const register = vi.fn().mockResolvedValue({});
    vi.stubGlobal("PushManager", function PushManager() {});
    vi.stubGlobal(
      "Notification",
      Object.assign(function Notification() {}, {
        permission: "default",
        requestPermission: vi.fn().mockResolvedValue("granted"),
      })
    );
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: {
        register,
        getRegistration: vi.fn().mockResolvedValue(undefined),
        ready: Promise.resolve({ pushManager }),
      },
    });
    const api = fakeApi(true);
    render(<PushSettings api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Enable" }));

    await screen.findByText("On for this device.");
    expect(register).toHaveBeenCalledWith("/push-sw.js", { scope: "/" });
    expect(pushManager.subscribe).toHaveBeenCalledWith(expect.objectContaining({ userVisibleOnly: true }));
    expect(api.subscribe).toHaveBeenCalledWith(subscription.toJSON());
    Reflect.deleteProperty(navigator, "serviceWorker");
  });
});

describe("push-sw.js", () => {
  const load = () => {
    const handlers: Record<string, (event: unknown) => void> = {};
    const self = {
      location: { origin: "https://plane.example" },
      addEventListener: (name: string, fn: (event: unknown) => void) => (handlers[name] = fn),
      skipWaiting: vi.fn(),
      registration: { showNotification: vi.fn() },
      clients: { matchAll: vi.fn().mockResolvedValue([]), openWindow: vi.fn() },
    };
    const source = readFileSync(resolve(__dirname, "../../../../../public/push-sw.js"), "utf8");
    new Function("self", source)(self);
    return { handlers, self };
  };

  it("has no fetch handler", () => {
    expect(new Set(Object.keys(load().handlers))).toEqual(new Set(["install", "notificationclick", "push"]));
  });

  const show = (data: Record<string, unknown>) => {
    const { handlers, self } = load();
    handlers.push({ data: { json: () => data }, waitUntil: vi.fn() });
    return self.registration.showNotification.mock.calls[0];
  };

  it("shows the push's title, body, item tag, icon, badge and sound", () => {
    const data = {
      title: "Ship push",
      body: "PU-1 · Done by Pilot",
      url: "/ws/browse/PU-1/",
      tag: "i1",
      icon: "/push/done.png",
      badge: "/push/badge.png",
      silent: true,
    };
    expect(show(data)).toEqual([
      "Ship push",
      {
        body: "PU-1 · Done by Pilot",
        tag: "i1",
        renotify: true,
        icon: "https://plane.example/push/done.png",
        badge: "https://plane.example/push/badge.png",
        silent: true,
        data: { url: "/ws/browse/PU-1/" },
      },
    ]);
  });

  it.each(["https://evil.example/i.png", "//evil.example/i.png", "/\\evil.example/i.png", "/\t/evil.example/i.png"])(
    "keeps the app icon and no badge for %j",
    (url) => {
      const [, options] = show({ title: "t", icon: url, badge: url });
      expect(options.icon).toBe("/icons/icon-192x192.png");
      expect(options).not.toHaveProperty("badge");
    }
  );

  it("sends no sound flag or image it wasn't given", () => {
    const [, options] = show({ title: "t", image: "/push/done.png" });
    expect(options).not.toHaveProperty("silent");
    expect(options).not.toHaveProperty("image");
  });

  it.each([
    ["/ws/browse/PU-1/", "https://plane.example/ws/browse/PU-1/"],
    ["https://evil.example/x", "https://plane.example/"],
    ["//evil.example/x", "https://plane.example/"],
    ["/\\evil.example/x", "https://plane.example/"],
    ["/\t/evil.example/x", "https://plane.example/"],
  ])("opens %s as %s", async (url, opened) => {
    const { handlers, self } = load();
    let done: Promise<unknown> = Promise.resolve();
    handlers.notificationclick({
      notification: { close: vi.fn(), data: { url } },
      waitUntil: (promise: Promise<unknown>) => (done = promise),
    });
    await done;
    expect(self.clients.openWindow).toHaveBeenCalledWith(opened);
  });
});

describe("updatePushWorker", () => {
  const stub = (scriptURL: string) => {
    const update = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("PushManager", function PushManager() {});
    vi.stubGlobal("Notification", function Notification() {});
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { getRegistration: vi.fn().mockResolvedValue({ active: { scriptURL }, update }) },
    });
    return update;
  };

  it("fetches the push worker again", async () => {
    const update = stub("https://plane.example/push-sw.js");
    await updatePushWorker();
    expect(update).toHaveBeenCalledOnce();
    Reflect.deleteProperty(navigator, "serviceWorker");
  });

  it("leaves another worker alone", async () => {
    const update = stub("https://plane.example/other-sw.js");
    await updatePushWorker();
    expect(update).not.toHaveBeenCalled();
    Reflect.deleteProperty(navigator, "serviceWorker");
  });
});
