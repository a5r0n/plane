/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TPushApi, TPushSubscription } from "./service";

// The push-only service worker; it has no fetch handler, so it never serves pages.
export const PUSH_SW = "/push-sw.js";

export type TPushStatus = "unsupported" | "denied" | "off" | "on";

export function pushSupported(): boolean {
  return (
    typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window
  );
}

export function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = (base64url + "=".repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(padded);
  const bytes = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

function sameKey(current: ArrayBuffer | null | undefined, wanted: Uint8Array): boolean {
  if (!current) return false;
  const have = new Uint8Array(current);
  return have.length === wanted.length && have.every((byte, i) => byte === wanted[i]);
}

async function currentSubscription(): Promise<PushSubscription | null> {
  const registration = await navigator.serviceWorker.getRegistration("/");
  if (!registration?.active?.scriptURL.endsWith(PUSH_SW)) return null;
  return registration.pushManager.getSubscription();
}

// Fetches the push worker again, so a changed one reaches devices that already have push on.
export async function updatePushWorker(): Promise<void> {
  if (!pushSupported()) return;
  const registration = await navigator.serviceWorker.getRegistration("/");
  if (registration?.active?.scriptURL.endsWith(PUSH_SW)) await registration.update();
}

// On only when the server holds this browser's endpoint for the signed-in user.
export async function pushStatus(api: TPushApi): Promise<TPushStatus> {
  if (!pushSupported()) return "unsupported";
  if (Notification.permission === "denied") return "denied";
  const subscription = Notification.permission === "granted" ? await currentSubscription() : null;
  if (!subscription) return "off";
  return (await api.endpoints()).includes(subscription.endpoint) ? "on" : "off";
}

export async function enablePush(api: TPushApi, publicKey: string): Promise<TPushStatus> {
  if ((await Notification.requestPermission()) !== "granted") return pushStatus(api);
  await navigator.serviceWorker.register(PUSH_SW, { scope: "/" });
  const registration = await navigator.serviceWorker.ready;
  const key = keyBytes(publicKey);
  let subscription = await registration.pushManager.getSubscription();
  if (subscription && !sameKey(subscription.options.applicationServerKey, key)) {
    await subscription.unsubscribe(); // made with an older server key
    subscription = null;
  }
  subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await api.subscribe(subscription.toJSON() as TPushSubscription);
  return "on";
}

export async function disablePush(api: TPushApi): Promise<TPushStatus> {
  const subscription = await currentSubscription();
  if (subscription) {
    await api.unsubscribe(subscription.endpoint);
    await subscription.unsubscribe();
  }
  return pushStatus(api);
}
