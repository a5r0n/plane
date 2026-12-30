# look

Opens the fork's screens in a throwaway Plane built from this checkout, and leaves screenshots of them. It's for whoever
changes what the web app shows: look at the change before you hand it over. look is a separate tool that isn't
installed here, so nothing in this folder runs in CI.

You need Docker, `setsid` (Linux) and the Node version in the root `package.json`. Run look from this folder:

```bash
look --list                          # the scenarios and their screens
look knowledge --both                # phone and desktop
look item doc:E2E-1/spec              # another screen, with that scenario's data
look item --do "tap Must hold"       # one more action
```

**To check a change:** run its scenario with `--both --save-baseline` before the edit and with `--both --diff` after it,
then open the shots. Take both on one day, since the pages show dates. Shots and baselines stay in the gitignored
`look-out/`.

**Several runs in a row:** `look serve &` keeps one stack for them; after an edit add `--rebuild` to the next run, and end
with `look serve --stop`. Without it each run starts a stack of its own, one per viewport.

**Adding a scenario:** only when none reaches the state a screen needs. Write it as a state of that screen, not as the
change you're working on, and assert only that the state shows. A flow (save, then check) belongs in `tests/e2e`.

## How it works

- `look.config.ts` names the screens. Every scenario makes its own workspace with `seed.ts`, which uses the helpers in
  `tests/e2e/src`. The signed-in user is the owner.
- `stack.sh` builds the images and starts `docker-compose-e2e.yml` under its own name, ports and image tags, so runs from
  several checkouts can go side by side. It removes the stack when look ends. If look is killed, a watcher removes it within
  seconds, and the next run removes any stack whose look is gone.
- The first start on a set of migrations runs them all, which takes minutes. Later ones load a dump of the empty, migrated
  database from `look-out/.stack/`.
- look can't fake or list the Python API's calls to outside services.
