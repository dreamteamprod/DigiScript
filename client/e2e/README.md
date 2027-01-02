# DigiScript E2E Tests

End-to-end tests for the Vue 3 frontend, written with [Playwright](https://playwright.dev/).
Tests run against a real backend instance with a clean SQLite database, covering every major user-facing workflow.

## Prerequisites

- Node 24.15+ with dependencies installed (`pnpm install` in `client/`)
- Python 3.13.x with dependencies installed (`pip install -r requirements.txt` in `server/`)
- A production build of the frontend (`pnpm run build` in `client/`)

The global setup script starts and stops the backend automatically — no manual server management required.

## Running the tests

```bash
# Chromium only (default, fastest)
pnpm run test:e2e

# Firefox only
pnpm run test:e2e:firefox

# Both browsers
pnpm run test:e2e:all

# Open the HTML report from the last run
pnpm run test:e2e:report
```

## Running against a built executable

Set `E2E_SERVER_BINARY` to run the suite against a PyInstaller executable instead of the server
source (the frontend served is the one built into the executable):

```bash
python3 dist/build_digiscript.py --onefile --force-rebuild --name DigiScript-local   # from the repo root
cd client
E2E_SERVER_BINARY=../dist/output/macos/DigiScript-local pnpm run test:e2e
```

For a much quicker check of an executable, run `python3 dist/smoke_test.py <executable>` from the
repo root. CI runs the smoke test on every platform it builds, and this suite against the Linux
executable for pull requests into `main` and for release tags.

## How it works

Before the suite runs, `e2e/global-setup.ts` launches the Python backend with a temporary SQLite
database (and its own temp dir for logs, compiled scripts and draft scripts). After the suite
finishes, `e2e/global-teardown.ts` stops the server and removes the temp dir. All tests share
this single server instance and database.

The server is started with `DIGISCRIPT_CHECKPOINT_INTERVAL=5`, which shortens the 30 s interval
between collaborative draft checkpoints so that the test of failing backups does not have to wait
it out.

Toasts are dismissed rather than left to time out: call `waitForToastsToClear(page)` before an
action whose toast you want to assert.

### Running multiple suites in parallel

The backend port is **not** a fixed 8888. `e2e/env.ts` derives a stable port from
`process.cwd()`, so each checkout (e.g. separate git worktrees driven by parallel CI/agent jobs)
gets its own port automatically and runs never collide — set `E2E_PORT=<port>` to pin a specific
one instead (e.g. to reproduce CI's port locally). Setup only ever kills a server it can positively
identify as its _own_ leftover, by matching a live process's command line against
`main.py ... --port=<port>` (or the executable under test) — not by trusting a PID pointer file alone, which a crashed run could
leave stale or missing; if the resolved port is held by something else, the
suite fails fast with a message telling you to set `E2E_PORT`, rather than killing a process it
doesn't own.

## Spec files

Tests are numbered to enforce a specific run order. Each spec depends on the database state
left by earlier specs.

| File                                      | Area                                                                             |
| ----------------------------------------- | -------------------------------------------------------------------------------- |
| `01-first-run.spec.ts`                    | Initial server setup wizard                                                      |
| `02-auth.spec.ts`                         | Login, logout, session handling                                                  |
| `03-system-config.spec.ts`                | System Config: show creation, users, settings, system info, logs, backups        |
| `04-show-config-show.spec.ts`             | Show Config: show details                                                        |
| `05-show-config-acts-scenes.spec.ts`      | Show Config: acts and scenes CRUD                                                |
| `06-show-config-characters.spec.ts`       | Show Config: characters CRUD                                                     |
| `07-show-config-stage.spec.ts`            | Show Config: props, scenery, crew, stage manager allocations                     |
| `08-show-config-cues.spec.ts`             | Show Config: cue types CRUD                                                      |
| `09-show-config-mics.spec.ts`             | Show Config: microphones, allocations, timeline                                  |
| `10-show-config-script.spec.ts`           | Show Config: script editing, saving, stage direction styles, cue add/edit/delete |
| `11-show-config-revisions.spec.ts`        | Show Config: script revisions                                                    |
| `12-show-config-sessions.spec.ts`         | Show Config: live show sessions                                                  |
| `13-live-show.spec.ts`                    | Live show display and cue triggering                                             |
| `14-user-settings.spec.ts`                | User settings and profile                                                        |
| `15-collaborative-script-editing.spec.ts` | Collaborative script editing (setting on): draft lifecycle, read-only browsing   |

> **Important**: specs must always be run as a full suite. Running individual spec files in
> isolation will fail because each spec relies on database state created by earlier specs.
> Never use `--grep` or file-specific invocations in CI or local development.

## Documentation screenshots

The screenshots in `docs/images/` are generated by this suite, so they always show the real UI
and the data the tests created. Nothing is captured unless you ask for it.

```bash
# Regenerate in the canonical Linux container (what you should normally use)
pnpm run test:e2e:docs:docker

# Regenerate on this machine (fast feedback while writing a screenshot; don't commit the output)
pnpm run test:e2e:docs

# Static check: every image the docs reference has a docShot() call, and vice versa
pnpm run docs:shots:check
```

- **Opt-in.** `DOCS_SCREENSHOTS=1` (set by the scripts above) turns on `docShot()` and the fixed
  rendering in `e2e/docs-shots.ts`; without it those do nothing, so screenshots are strictly
  opt-in. The extra E2E coverage added to reach each documented screen (seeding, the stage,
  mic, revision, session and COMPACT-mode scenarios) is ordinary test code and runs every time,
  in Chromium and Firefox. Docs mode only runs Chromium, and still runs the _whole_ suite (specs
  depend on each other).
- **Fixed size.** In docs mode every spec's context is created by `newContext(browser)` with a
  1728x992 viewport at device scale factor 2, so images are always 3456x1984 whatever the host
  display. Always create contexts with `newContext(browser)`, never `browser.newContext()`.
- **No churn.** Runs use `--update-snapshots=changed`: a file is rewritten only if more than
  0.02% of its pixels differ from the committed image. Running twice in a row should leave
  `git status` clean.
  To force every image to be rewritten (e.g. after changing how screenshots are taken), set
  `DOCS_UPDATE=all`.
- **Staleness check.** `DOCS_CHECK=1 pnpm run test:e2e:docs:docker` regenerates, then fails if
  an image differs from what is committed (or staged) by more than `MAX_DIFF_PIXEL_RATIO`, or if
  `docs:shots:check` fails. It cannot be combined with `DOCS_UPDATE=all`. If an image you did not
  expect shows up, open it before reverting it: the screen has usually really changed. Commit it
  if so. If it is different again on the next run, usually the spec is capturing before the UI has
  settled (for a modal form, see `waitForModalFocus`) or some per-run text is not neutralised (see
  below).
- **Why Docker.** Chromium renders text a little differently on macOS, Windows and Linux. The
  container (`e2e/docker/Dockerfile`) pins one environment so everyone produces the same pixels.
- **Adding a screenshot.** Reference the image from the markdown under `docs/` (as
  `../images/<folder>/<name>.png`, or `../../images/...` from `docs/pages/show_config/`) and add
  `await docShot(page, '<folder>/<name>')` where the UI is in the state the docs describe.
  `docs:shots:check` (also run in CI) fails if the two disagree, if a referenced image doesn't
  exist, or if a `docShot()` name isn't a plain string literal (so it can't be checked), or if
  `docShot` is used in a form the check can't follow (renamed on import, `ns.docShot(...)`,
  passed around as a value). Call it directly as `docShot(page, '<folder>/<name>')`.
- **Anything that varies per run** (timestamps, generated passwords/tokens, hostnames) must be
  neutralised so the image is stable: `fixText` replaces the text with a fixed value, `mask`
  paints over an element. Both fail the test if their selector matches nothing, and `fixText`
  also fails if the text it is about to replace looks broken (`undefined`, `Invalid Date`).
  `docShot()` already waits for toasts to clear.
- **Seeding.** States that are slow to build through the UI are created over REST using
  `ShowApi` from `e2e/seed.ts` (the stage plan via `seedStagePlan`; the mic-allocation conflicts
  inline in spec 09), photographed through the UI, then removed so later specs see the database
  they expect. The COMPACT-mode show built in spec 13 is the exception: it is left behind because
  deleting it currently fails (#1561).

## Debugging

Failed test runs produce an HTML report and screenshots/videos under `playwright-report/`.
Open the report with:

```bash
pnpm run test:e2e:report
```

Trace files (recorded on failure) can be inspected with the Playwright Trace Viewer.

## CI

The GitHub Actions workflow (`.github/workflows/playwright-test.yml`) runs the full suite against
both Chromium and Firefox on every pull request. The workflow builds the frontend, installs
Playwright browsers, runs the suite, and uploads the HTML report as an artifact.
