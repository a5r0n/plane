**Edit:** A `location = /push-sw.js` block with `Cache-Control: no-cache`, repeating the server's security headers

**Why:** Browsers and the CDN in front of the app otherwise keep serving an old push worker for hours; an `add_header` inside a location drops the server-level ones, so they are repeated there
