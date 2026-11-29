# Agent Farm

Run small agents in sealed containers, race them, judge them, and read the logs.
Run everything from this folder. Keys live in `.env` (copy `.env.example`), never in code.

## Quick start

1. Start Docker Desktop. Copy `.env.example` to `.env` and add your API key.
2. Check everything: `python -m farm.launch --check`
3. Run and publish: `python -m farm.launch --publish`

Online report: https://ben-levi.github.io/ai-agent-farm/ (public). `python -m farm.publish` re-publishes without running anything.
The public copy omits raw provider replies and API ids. It still contains every prompt, task, agent message and tool output,
so only ever run synthetic data.

## Commands

| Goal | Command |
|---|---|
| Check the sandbox is sealed | `python -m farm.sandbox_check` |
| Check every puzzle's checker is sound | `python -m farm.validate_puzzles` |
| One agent, one puzzle, every step printed | `python -m farm.run_one --puzzle sort_files --seed 1` |
| Experiment matrix (parallel, budget-capped) | `python -m farm.experiment --puzzles all --seeds 1-3 --harnesses bare,careful --framings none,test --max-usd 0.5` |
| Preview a matrix without running it | add `--dry-run` |
| One race | `python -m farm.race --puzzle sort_files --seed 1 --contestants "A=claude-haiku-5-5@bare,B=claude-haiku-5-5@careful"` |
| A season of races (points, 3 tables) | `python -m farm.season --puzzles sort_files,crm_dedupe --seeds 1-5 --contestants "..."` |
| LLM judge on finished runs | `python -m analyze.judge --all --missing-only` |
| Terminal comparison | `python -m analyze.compare --by harness,framing` |
| HTML report | `python -m analyze.view` then open `report.html` |
| Test a provider adapter live | `python -m farm.adapter_test gemini:<model> groq:<model>` |

**Stop anything running:** press Ctrl-C, or create an empty file called `STOP` in this folder.
Runs end after their current turn.

## Models

`provider:model`. A bare name means Anthropic. Providers: `gemini:`, `groq:`, `openrouter:`, and `mock:` for free scripted
tests (`mock:<turns>:<seconds per turn>:<solves 0 or 1>`). Mock runs are hidden from the report unless you pass `--mock`.

## Pieces

- `agent/` the loop, sandbox, provider adapters, pricing
- `harness/*.json` harness configs (bare, careful, minimal, forgetful, bash_only); `harness/__init__.py` has the framings
- `puzzles/` 11 puzzles, each with a generator, a checker, and a reference solver
- `farm/` runner, referee, season, experiment
- `analyze/` report, comparison, judge
- `results/` one JSONL trace per run, plus race, season and judge files
- `workspaces/` throwaway run folders; safe to delete

## Safety model

The agent loop and your API keys stay on your PC. Only tool commands run inside a container with no network, a non-root user,
dropped capabilities, a read-only root filesystem, and capped CPU, memory and processes. Checkers run on the host and read the
workspace from outside; the one that executes agent code (`fix_bug`, `fix_bug_hard`) does it in a separate sealed container.
Everything the agents see is synthetic. Free-tier providers (Gemini especially) may train on prompts.
