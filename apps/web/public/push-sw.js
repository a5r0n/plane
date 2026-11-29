// Push-only service worker (squadron): shows pushes and opens their item; no fetch handler, so pages never go through it.
self.addEventListener("install", () => self.skipWaiting());

// A path as a same-origin address, or null: only those are opened or loaded.
const local = (url) => {
  if (typeof url !== "string" || !url.startsWith("/")) return null;
  try {
    const resolved = new URL(url, self.location.origin);
    return resolved.origin === self.location.origin ? resolved.href : null;
  } catch {
    return null;
  }
};

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const options = {
    body: data.body || "",
    tag: data.tag,
    renotify: Boolean(data.tag),
    icon: local(data.icon) || "/icons/icon-192x192.png",
    data: { url: data.url },
  };
  const badge = local(data.badge);
  if (badge) options.badge = badge;
  if (typeof data.silent === "boolean") options.silent = data.silent;
  event.waitUntil(self.registration.showNotification(data.title || "Plane", options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = local(event.notification.data && event.notification.data.url) || new URL("/", self.location.origin).href;
  const show = async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.find((client) => client.url === url && "focus" in client);
    return open ? open.focus() : self.clients.openWindow(url);
  };
  event.waitUntil(show());
});
