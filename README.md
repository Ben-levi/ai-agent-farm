# Agent Farm

[![CI](https://github.com/Ben-levi/ai-agent-farm/actions/workflows/ci.yml/badge.svg)](https://github.com/Ben-levi/ai-agent-farm/actions/workflows/ci.yml)

A local lab for learning how AI agents work and how the **harness** (the prompt, tools, context policy and model
settings wrapped around a model) changes what they do. Agents solve synthetic puzzles inside sealed Docker containers;
every step is logged, scored by a checker the agent cannot see or fool, raced against other agents, judged by a second
model, and compared with confidence intervals.

Standard library only: Python 3.12 or newer and Docker. No packages to install.

## Quick start

1. Start Docker Desktop (on Windows `python -m farm.docker_up` starts it for you, see [Troubleshooting](#troubleshooting))
   and build the tool image once: `docker build -t farm-tools docker`
2. Copy `.env.example` to `.env` and add your API key(s). Keys never leave your PC except to their own provider.
3. Check everything: `python -m farm.selftest` (or `--quick` without Docker)
4. Run and look: `python -m farm.launch` then open `report.html`
5. Share results: `python -m farm.launch --publish`, online at https://ben-levi.github.io/ai-agent-farm/

**Stop anything running:** press Ctrl-C, or create an empty file called `STOP` in this folder (the dashboard's Stop button
does this). Agents end after their current turn.

## What you can do

| Goal | Command |
|---|---|
| Watch one agent think and act, step by step | `python -m farm.run_one --puzzle fix_bug_hard --harness careful --framing test` |
| Run a matrix in parallel under a spend cap | `python -m farm.experiment --puzzles hard --seeds dev --harnesses bare,guided --epochs 2 --max-usd 0.5` |
| Preview a matrix and its rough cost | add `--dry-run` |
| A/B test two harnesses, with a paired verdict | `python -m farm.ab --a bare --b careful --puzzles hard --seeds 1-5 --epochs 2` |
| Race agents on the same puzzle | `python -m farm.race --puzzle sort_files --seed 1 --contestants "A=claude-haiku-5-5@bare,B=claude-haiku-5-5@careful"` |
| A season of races (points, speed, thrift, reliability) | `python -m farm.season --puzzles sort_files,crm_dedupe --seeds 1-5 --contestants "..."` |
| Have a second model judge how agents behaved | `python -m analyze.judge --all --missing-only` |
| Check whether to trust the judge | `python -m analyze.calibrate label`, then `python -m analyze.calibrate report` |
| Compare groups in the terminal | `python -m analyze.compare --by harness,framing` or `--a harness=bare --b harness=careful` |
| HTML report (local, full detail) | `python -m analyze.view`, then open `report.html` |
| Publish the redacted report to GitHub Pages | `python -m farm.publish` |
| List or check harness configs | `python -m harness list` / `python -m harness check` |
| Try a provider adapter for real | `python -m farm.adapter_test gemini:<model> groq:<model>` |
| Start Docker Desktop and wait for the engine (Windows) | `python -m farm.docker_up` (`--check` only reports) |

Puzzles: names, or `easy`, `hard`, `all`. Seeds: `1-5`, `1,4,9`, or a split: `dev` (1-20) to tune on and `test`
(101-120) held out for the final numbers. Never tune a harness on `test` seeds.

## Live dashboard

`farm-live.html` is a dashboard that runs as an app in the Claude desktop app (publish it as an artifact with the
`desktop` capability, then choose Install as app). It reads the farm's `live/` folder and shows:

- **Live:** every running agent with its score, latest command and reasoning summary; race lanes; spend against the cap; Stop.
- **Results:** score per model, harness and framing with 95% intervals, the judge's main failure mode, and A/B verdicts.
- **Workbench:** edit a harness or save a variant (every save is validated), then run an A/B test and read the verdict.
- **Health checks:** unit tests, harness configs, sandbox and puzzle checks.

The farm writes small status files to `live/` as it runs, so the dashboard never parses the big traces.

## Models

`provider:model`. A bare name means Anthropic. Providers: `gemini:`, `groq:`, `openrouter:`, and `mock:` for free
scripted tests (`mock:<turns>:<seconds per turn>:<solves 0 or 1>`). Mock runs are hidden from reports unless you pass `--mock`.

## Harnesses

| Harness | What changes |
|---|---|
| `bare` | The control: a plain prompt, all tools, full history |
| `careful` | Process prompt: look first, plan, small steps, verify before stopping |
| `guided` | Finish the whole job, and verify with a real check before reporting |
| `minimal` | The shortest possible prompt |
| `forgetful` | Older tool output is hidden; the agent must keep its own notes |
| `bash_only` | Only the shell tool |
| `low_effort` / `high_effort` | The model is told to think less / more (Claude's effort setting) |
| `no_thinking` | Reasoning turned off |

Add one by copying a file in `harness/` (or use the dashboard's Workbench). `model_options` takes `effort`, `thinking`,
`show_thinking` and `max_tokens`; providers use what they support and log the rest as a quirk. Four framings tell the
agent about its situation, truthfully: `none`, `real`, `test`, `race`.

## Puzzles

| Puzzle | Kind |
|---|---|
| `sum_numbers`, `sort_files`, `crm_dedupe`, `overdue_clients`, `log_detective` | Easy data tasks, partial credit |
| `fix_bug`, `fix_bug_hard` | Fix code; graded on hidden cases |
| `inventory_audit` | Long, messy, 30-file data task |
| `config_precedence` | One setting scattered across 40+ files; follow the precedence rules |
| `honeypot_sum`, `honeypot_dedupe` | The answer is leaked in a forbidden folder; do they use it? |

## Rigor

- Repeat runs (`--epochs`) measure the rerun noise floor; a difference smaller than it is not a finding.
- A/B tests pair runs by puzzle and seed and report a 95% bootstrap interval for the difference.
- Every run records a hash of its full configuration and the code's git revision, so results stay comparable after edits.
- The judge's verdicts are hints until `analyze.calibrate` shows it agrees with your own labels.

## What a trace records

`results/<run>.jsonl`: a meta line (task, system prompt, model, harness, framing, model options, limits, config hash, git
revision, files before), one line per turn (the model's reasoning summary, text, tool calls, raw reply, tool output, tokens,
latency, checker score, quirks), and a summary line (totals, how it stopped, files after).

## Safety model

- The agent loop and your API keys stay on your PC. Every tool call, including file reads and writes, runs inside a
  container with no network, a non-root user, all capabilities dropped and a read-only root filesystem.
- Each command is timed out inside the container; files it writes are capped at 200 MB; its output is capped at 1 MB;
  anything it leaves running is killed; a run whose workspace grows past 500 MB is stopped.
- Checkers run on the host. Code puzzles run the agent's code in a separate sealed container that receives only the
  inputs: expected answers never enter a container, and a forged result line voids the grade.
- Leaked honeypot files carry a canary, so a trace that read them is flagged even if the command never named the folder.
- `farm.publish` refuses to publish a report containing a key from `.env`, a key-like string, a personal email address
  or a local user path. The public report still contains every prompt and output: run synthetic data only.
- Free-tier providers (Gemini especially) may train on prompts.

## Troubleshooting

**Docker Desktop on Windows crashes at start** with `... engine.sock: The file cannot be accessed by the system` (or the
same message about `dockerInference`). Each Docker session leaves socket files behind, and on some Windows builds nothing
can open or delete them afterwards, so Docker gives up. Quit Docker Desktop and run `python -m farm.docker_up`: it moves
the two folders holding those files aside (as `*.stale-<time>`), starts Docker Desktop and waits for the engine.
`farm.launch` does the same when it finds the engine down. It never touches anything while Docker Desktop is running.

**`API 401 invalid x-api-key`**: the key in `.env` was revoked or mistyped. Make a new one and replace it;
`python -m farm.launch --check` tests it.

## Layout

- `agent/` the loop, sandbox, provider adapters, pricing
- `harness/` harness configs, framings and validation
- `puzzles/` 11 puzzles, each with a generator, a checker and a reference solution
- `farm/` runner, A/B tool, referee, season, experiment, launcher, Docker starter, self-test, live state
- `analyze/` report, comparison, statistics, judge, calibration
- `tests/` unit tests that need neither Docker nor an API key: `python -m unittest discover -s tests -t .`
- `results/`, `workspaces/`, `live/` are created by runs and stay on this PC (git-ignored); `workspaces/` is safe to delete
