// Push-only service worker (squadron): shows pushes and opens their item; no fetch handler, so pages never go through it.
self.addEventListener("install", () => self.skipWaiting());

// Only same-site paths are opened or loaded.
const local = (url) => typeof url === "string" && url.startsWith("/") && !url.startsWith("//");
const target = (url) => (local(url) ? url : "/");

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
    icon: local(data.icon) ? data.icon : "/icons/icon-192x192.png",
    data: { url: data.url },
  };
  if (local(data.badge)) options.badge = data.badge;
  if (typeof data.silent === "boolean") options.silent = data.silent;
  event.waitUntil(self.registration.showNotification(data.title || "Plane", options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(target(event.notification.data && event.notification.data.url), self.location.origin).href;
  const show = async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.find((client) => client.url === url && "focus" in client);
    return open ? open.focus() : self.clients.openWindow(url);
  };
  event.waitUntil(show());
});
