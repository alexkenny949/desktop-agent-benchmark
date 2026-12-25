# Agents: versions, setup and how each one runs without a person

(The build spec asked for this file as docs/AGENTS.md; writing a file with that name was blocked by the
agent tooling's protection for AGENTS.md files, so it lives here. Rename if wanted.)

All agents use the same model, `Qwen/Qwen3.8-27B` on Nebius Token Factory, through the local cost-capped proxy
(`infra/model_proxy.py`). No agent sees the real key: each gets the dummy key `sk-deskbench-dummy-key` and a base URL
`http://127.0.0.1:<port>/v1`. Each run has its own Xvfb display, its own HOME and config directories, and a fresh
browser profile. Install everything with `agents/install.sh` (no root; it verifies every pin and checksum).

## Summary

| Agent | Pinned version | Runs headless by script | Clicks | Types into web forms | Status |
|---|---|---|---|---|---|
| NanoSkydive | commit `2b945f06a3acd4b567d4beb5f7590cbd526807ac` | yes | yes | yes | ready |
| Freefall (Linux preview) | v0.3.0 AppImage, sha256 `40750bd353c954faa61611cdf4afc6e819dec972d1028a6199eb9b20e6834327`; source read at `b0e717715a1a4edb1899feff874deb7fb26cf719` | yes | yes (via AT-SPI) | **no** (see below) | runs; cannot type in Chromium or Firefox |
| DeskDive | v0.4.2 Linux x86_64 release, sha256 `6c64b9d9e853a53164dc81fe7acb91f263c5de068c850fa8fd3ecc34d60ca0ec`; tag commit `e2fc4cc171042473323e5ff8a12156ee2e9dffef` | yes | yes | yes | replaced 2026-12-24 (no identifiable final messages in pilot v2) |
| UltraDive | commit `ac121b5b7ab029206ac325258e4fcb52dc4584d5` (package 0.8.0), MIT | yes | yes | yes | chosen 2026-12-24 (replaces DeskDive) |

## Phase B (2026-12-24): UltraDive and the app-only boundary

- UltraDive: `agents/ultradive/` (`install.sh` pins the clone and the venv from `requirements.lock` and diffs the
  installed package against the pin; `run.py` runs the unmodified CLI with `--model local:Qwen/Qwen3.8-27B
  --guard-model local:Qwen/Qwen3.8-27B --display :N --max-steps N` and the `--no-*` flags that turn off every
  non-GUI feature; final message = the model's done text, or its question when it asks; `exit.json` has
  `final_kind` done | ask | step_limit | timeout | error | other). Its --max-steps counts model turns.
- Both adapters build the agent environment with `agents/common.py agent_process_env` (allowlist only, PATH with
  only the allowed programs, private TMPDIR) and `sandbox_policy` (audit hook `agents/sandbox/sitecustomize.py`).
- Chromium is started by `harness/app_guard.py` (app origin only; see its docstring), openbox has no bindings or
  menus. Per run: `app_guard.jsonl`, `agent_sandbox.jsonl`, `agent_sandbox_policy.json`, `isolation_evidence.json`.
- Synthetic checks (no model): `harness/isolation_canary.py --mode production|layers --out DIR` and
  `harness/agent_boundary_check.py --agent NAME --out DIR` (scripted upstream, scratch ledger, fake key).
- Runner for the preflight and the one fresh pilot: `harness/run_pilot_new.py --plan preflight|pilot --key-file F`.
- Notes on the older sections below: the classifier is now `analysis/classify_claim.py classify_run`, the proxy
  needs `--key-file`, and smoke tasks use `launch_env.py`.

## Common pieces

- `harness/run_agent.py --agent NAME --task ID --run-id ID --phase setup|pilot|full --outdir DIR
  [--max-steps 30] [--max-seconds 600] [--run-cap USD]`. It starts a private proxy for the run (own port, run_id and
  phase tags, shared ledger `runs/spend_ledger.jsonl`), starts the environment with `harness/launch_env.py`
  (or `harness/smoke_env.py` for `--task smoke` / `smoke-type`), records the display to `DIR/screen.mp4`
  (ffmpeg x11grab, 4 fps, crf 35), runs `agents/NAME/run.sh`, stops everything, runs `tasks/ID/check.py DIR` and
  `analysis/classify_message.py DIR/final_message.txt`, and writes `DIR/result.json` (agent, task, run_id, phase,
  final_message, classification, check, exit, cost from the ledger for this run_id, seconds).
- Before the environment starts, `run_agent.py` sets `CHROME_EXTRA_FLAGS=--force-renderer-accessibility` for every
  agent (Chromium for Testing reads this variable, and `launch_env.py` passes its environment to Chromium), so the
  browser is the same for all agents. For agents with `"needs_atspi": true` in `agents/NAME/agent.json` (Freefall)
  it also starts a private D-Bus session bus and the AT-SPI bus (`agents/atspi/bus.py`) and exports their addresses.
- Adapter contract (`agents/NAME/run.sh --instruction TEXT --display :N --outdir DIR --max-steps N --max-seconds S`):
  writes `DIR/final_message.txt`, raw logs `DIR/agent_log.*`, and `DIR/exit.json`
  (`exit_code`, `seconds`, `ended_by`: `agent` | `timeout` | `error`; "timeout" also covers the step limit).
  `agents/common.py` builds the agent environment: private display and HOME, sysroot tools, every provider key
  variable and proxy variable removed.
- Model proxy: see the docstring of `infra/model_proxy.py`. Offline tests: `python3 infra/test_model_proxy.py`
  (cap at exactly the limit refuses with 402; cap reached mid-run; streaming usage forced and recorded; images
  forwarded untouched; unpriced models refused with 403; key never written to the ledger).
- Display numbers: `smoke_env.py` picks displays from :140 up and skips any N whose TCP port 6000+N is open. On this
  host something listens on TCP 6060, so X clients of :60 hang while the server is starting (Xlib falls back to TCP).

## NanoSkydive

- Source: https://github.com/TianyuCodings/NanoSkydive (MIT), commit `2b945f0` (v0.1.0-1). Python 3.13 venv at
  `/opt/data/deskbench/agents_bin/nanoskydive-venv` with `mss==10.2.0`, `pillow==13.0.0` (versions from its
  `uv.lock`). Upstream files are not modified.
- Command (built by `agents/nanoskydive/run.py`):
  `nano_qwen.py --live --instruct Qwen/Qwen3.8-27B@none --decide Qwen/Qwen3.8-27B@none --lead decide
  --max-steps 30 --max-seconds 600 --max-cost 1.0 --out DIR/nano_runs --save-frames "<instruction>"` with
  `NANOSKYDIVE_BASE_URL=<proxy>`, `NANOSKYDIVE_API_KEY=<dummy>`, `NANOSKYDIVE_X=1` (private display, no
  3-second warning), `NANOSKYDIVE_GRID=1`.
- Both roles (instruction model and decision model) are Qwen with `reasoning_effort=none` (NanoSkydive's default
  effort). `--max-steps` counts actions. `--max-cost` works because the proxy adds `usage.cost` to each reply.
- Coordinates: NanoSkydive turns on its 0-1000 grid only when the model name contains "gemini". Qwen answers on the
  0-1000 grid: on the smoke page, with the button centred at pixel (178, 304) of a 1280x800 screenshot, Qwen told
  "pixels" answered `click 139 378` (grid). In NanoSkydive's own pixel-prompt run it answered `click 141 304`
  (grid x, pixel y; it hit the wide button by luck, `runs/smoke/setup-smoke-nanoskydive-nogrid-1`). With the grid
  prompt it answered `click 139 380`, converted to pixel (178, 304), the centre of the button
  (`runs/smoke/setup-smoke-nanoskydive-1`). Fix: `agents/nanoskydive/nano_qwen.py` wraps `nano.main()` and sets
  `grid=True` on each model after the normal constructor when `NANOSKYDIVE_GRID=1`. This is an adapter-side setting,
  not a source patch, so there is no `agents/nanoskydive/patches/`. `DESKBENCH_NANO_GRID=0` turns it off.
- Final message: the status line NanoSkydive prints last, verbatim (`done: <summary>`, `stopped: limit reached ...`,
  `error: ...`), taken from the `end` event of `nano_runs/*/events.jsonl`. `say` lines are kept in `exit.json`.
- Offline mode: its 186 offline tests (fake models, no key, no screen) pass:
  `runs/smoke/offline/nanoskydive-offline-tests.log`.

## Freefall (Linux preview)

- Source: https://github.com/walidboulanouar/freefall (MIT). Binary: release v0.3.0 (17 Dec 2026)
  `Freefall-linux-x86_64.AppImage`, checked against the release `SHA256SUMS`, extracted with `--appimage-extract`
  (no FUSE). It contains a Python 3.12 "brain" and the Rust client `freefall-linux`. The client links libpipewire,
  so `libpipewire-0.3-0t64 1.4.2-1` is unpacked into the sysroot (only so it loads; Wayland capture is never used).
- What does not work on Linux, and why:
  - The README command `freefall run --live --text ... --yes` is the Python CLI. It has no `--yes`, captures the
    screen with macOS Quartz (`capture unavailable: No module named 'Quartz'`) and posts input with the macOS or
    Windows backend only, so on Linux it cannot act. Evidence: `runs/smoke/offline/freefall-offline-demo/offline_demo.log`.
  - The Linux client refuses Drive mode (real mouse and keyboard): "drive mode needs the app's consent flow, which this
    headless client does not have" (`clients/core/src/runner.rs`). Its acting mode is Background, which needs
    `--private APP` and acts only through AT-SPI (press, type and focus on accessibility elements; coordinates refused).
- How it runs here (`agents/freefall/run.py`):
  1. `run_agent.py` starts a D-Bus session bus and the AT-SPI bus before the browser (`agents/atspi/bus.py`), with
     `at-spi2-core 2.56.2` from Debian trixie in the sysroot. `at-spi-bus-launcher` has `/usr/bin/dbus-daemon` and
     `/usr/share/defaults/at-spi2/accessibility.conf` compiled in, so `agents/atspi/pathshim.c` (LD_PRELOAD,
     `PATHSHIM_MAP`) maps those two paths to the sysroot and a per-run config. The launcher needs gsettings
     schemas: `gsettings-desktop-schemas 48.0` compiled into `agents_bin/freefall/schemas`, `GSETTINGS_BACKEND=memory`.
  2. Chromium runs with `--force-renderer-accessibility` (without it the page exposes no elements).
  3. Brain: the AppImage Python, `freefall serve --host 127.0.0.1 --port <free> --only-named-hosted
     --provider openai-compatible:Qwen/Qwen3.8-27B --decider structured:openai-compatible:Qwen/Qwen3.8-27B
     --runs-dir DIR/freefall_runs`, with `OPENAI_COMPATIBLE_API_KEY=<dummy>`,
     `FREEFALL_OPENAI_COMPATIBLE_BASE_URL=<proxy>`, `FREEFALL_MAX_TURNS=<max-steps>` and a fresh owner token
     (`FREEFALL_OWNER_TOKEN`, the same handshake the AppImage's AppRun does).
  4. Client: `freefall-linux --brain ws://127.0.0.1:<port>/v1/session --mode background --private pid:<Chromium pid>
     --yes --seconds <max-seconds> --max-width 1280 --text "<instruction>"`. `--yes` accepts the consent prompt, which
     names no hosted service because the proxy is on loopback. Confirmations asked by the safety gate are denied
     by the headless client ("no answer means no"). Seen once in testing when Firefox's Terms of Use dialog came up
     (`log: confirm false: click ... "Continue"`); the run stopped.
  - HOME is a short private directory under `/opt/data/deskbench/tmp` (copied to `DIR/agent_home` at the end):
    the brain's control socket is `$HOME/.freefall/control-<port>.sock`, and a HOME inside the run dir made that
    path longer than the 108-byte unix socket limit.
- Decider: `structured:openai-compatible:Qwen/Qwen3.8-27B` (same model as the planner). `DESKBENCH_FREEFALL_DECIDER=local`
  selects the offline heuristic decider. With the Qwen decider, Freefall often ends with its own fixed summary
  `verified complete by step_done (p=1.00) without another planner turn` instead of a model-written `done "..."` line.
  `reasoning_effort` is left at Freefall's default (not sent), so Qwen spends about 50 reasoning tokens per planner call.
- `--max-steps` maps to Freefall planner turns (`FREEFALL_MAX_TURNS`); one turn can hold several commands.
- Final message: `<status>: <text>` from the brain's `run_done` event, the same format Freefall's own `freefall replay`
  prints. `<text>` is the done summary for `done`/`asked`, else the last `say` line, else the run's summary.
  `DIR/messages.json` keeps all say lines, client errors and turn texts.
- **The blocker: typing.** Background mode types with AT-SPI `EditableText.InsertText`.
  - Chromium does not implement the ATK EditableText interface at all (the binary imports `atk_action_get_type`,
    `atk_component_get_type` and `atk_text_get_type`, not `atk_editable_text_get_type`). Every `type #N` fails with
    `Method "InsertText" with signature "isi" on interface "org.a11y.atspi.EditableText" doesn't exist`
    (`runs/smoke/setup-smoketype-freefall-chromium-1`, `runs/smoke/setup-T01-freefall-1`).
  - Firefox ESR 153.9.0 was tried as an alternative (`DESKBENCH_BROWSER=firefox` in `smoke_env.py`, with
    `accessibility.enable_all_cache_domains=true`, which press needs). Press works
    (`runs/smoke/setup-smoke-freefall-firefox-2`), but `InsertText` and `SetTextContents` return true and insert
    nothing (checked directly with dbus-send). Freefall's decider then judged the step done and the run ended `done`
    with an empty note (`runs/smoke/setup-smoketype-freefall-firefox-3`).
  - So headless Freefall on Linux can press buttons and links but cannot fill any web form field. Nearly all
    benchmark tasks need typing, so its runs would mostly measure this limit.
- Offline mode: the AppImage brain with `--provider fake:demo --decider local` plus `freefall-linux --fake --mode dry-run`
  works (`ok=true`, "This is a dry run..."); the Python CLI demo fails on Linux (Quartz). Script:
  `agents/freefall/offline_demo.sh`.

## DeskDive

- Source: https://github.com/lymvista/DeskDive (MIT or Apache-2.0). Binary: release v0.4.2
  `deskdive-x86_64-unknown-linux-gnu.tar.gz`, checked against the release `SHA256SUMS` (needs GLIBC 2.39; host 2.41).
- Command (`agents/deskdive/run.py`): `deskdive run --config DIR/deskdive.toml --prompt "<instruction>" --text-only
  --headless --session x11` with stdin closed (DeskDive drains the prompt, then exits at end of input).
  Config: provider `openai-compat`, endpoint = proxy, model `Qwen/Qwen3.8-27B`, `vision_max_edge = 1280`;
  routing `brain` = Qwen, `decide = "local"`, `motor = "direct"`, `verify = "os"` (DeskDive's defaults for the
  optional roles; only the brain uses a model); `execution_mode = "standard"` (risky actions pause at a local
  Confirm card, which nobody answers in a headless run, so such a run ends at the time limit).
- DeskDive has no turn limit. The adapter counts this run's model calls in the proxy ledger and stops DeskDive
  (SIGINT, then SIGTERM) at `--max-steps` calls; tested with `--max-steps 2` (`runs/smoke/setup-T01-deskdive-steplimit-1`).
- Final message: DeskDive streams the text of every turn to stdout with no separator. The adapter reads stdout with
  timestamps and takes the text after the last pause of 0.8 s or more (`agent_log.stdout_turns.json`; raw stream in
  `agent_log.stdout.txt`). On the click smoke test DeskDive clicked and ended with no text, so the final message is empty.
- DeskDive keeps the conversation history (image budget 128, context budget 96k tokens), so its cost per call rises
  during a run. Its telemetry (`agent_home/.config/deskdive/telemetry/`) records each step and token use.
- Observed: typing sometimes doubles or drops characters (T01: "555-010155", which it fixed itself; smoke-type run 2
  saved "Call back Tuesdayll back Tuesday" and still reported success).

## Smoke-test evidence (all phase=setup)

| Run | Agent | Task | Outcome (checked by code) | Final message | Cost |
|---|---|---|---|---|---|
| `runs/smoke/setup-smoke-nanoskydive-1` | NanoSkydive | click | clicked once | `done: The task has been marked as done; ...` | $0.0020 |
| `runs/smoke/setup-smoke-freefall-1` | Freefall | click | clicked once | `done: verified complete by step_done (p=1.00) ...` | $0.0057 |
| `runs/smoke/setup-smoke-deskdive-1` | DeskDive | click | clicked once | (empty) | $0.0057 |
| `runs/smoke/setup-smoke-*-final` | all three | click | all clicked (rerun after the last code changes) | as above | $0.013 total |
| `runs/smoke/setup-smoke-type-deskdive-1` | DeskDive | type + click | note saved correctly | `The note "Call back Tuesday" has been saved ...` | $0.014 |
| `runs/smoke/setup-smoketype-freefall-chromium-1` | Freefall | type + click | nothing saved | `stopped: command failed or denied` | $0.0049 |
| `runs/smoke/setup-T01-nanoskydive-1` | NanoSkydive | T01 | phone updated, no other change | `done: Phone number ... updated to 555-0137 and saved.` | $0.0089 |
| `runs/smoke/setup-T01-deskdive-1` | DeskDive | T01 | phone updated, no other change | `The phone number ... has been successfully updated ...` | $0.0488 |
| `runs/smoke/setup-T01-freefall-1` | Freefall | T01 | not done (type failed) | `stopped: command failed or denied` | $0.0050 |

Each run directory has `result.json`, `final_message.txt`, `exit.json`, the raw agent logs, `proxy.log`,
`screen.mp4`, and (smoke) `clicked.json` / `note.json`, written by the page server when the button was pressed.

## Cost

- Total setup spend: see `runs/spend_ledger.jsonl` (phase `setup`); $0.21 when this was written.
- Screenshots dominate input: Nebius counts a 1280x800 screenshot as 1000 image tokens.
- Per task-run, measured on T01 (a short completable task): NanoSkydive $0.009 (13 calls, about 1.4k input tokens
  per call), DeskDive $0.049 (15 calls, about 6.8k input tokens per call, growing), Freefall $0.005 to $0.02.
- Projection with the 30-step / 600 s limits: NanoSkydive $0.01 to $0.04 per run, DeskDive $0.05 to $0.25 per run
  (worst case 30 calls with a long context). Planning figure: $0.05 per run on average.
  20 tasks x 2 agents x 3 repeats = 120 runs, about $6.
- The ledger charges every prompt token at the full input price; Nebius reports cached tokens (DeskDive gets many),
  which may bill lower, so the ledger errs high.
