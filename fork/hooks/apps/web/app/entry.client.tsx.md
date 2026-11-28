**Edit:** Import `updatePushWorker` and call it once before hydrating

**Why:** A browser checks its service worker only now and then, so a changed `push-sw.js` would wait days to reach a device; asking the push worker's registration to update on each load picks it up on the next visit
