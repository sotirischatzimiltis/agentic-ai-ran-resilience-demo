# Agentic AI-RAN Resilience Under Signaling Storms: Live Demo

A live, interactive demo of an agentic AI system that keeps a radio access network
available during **signaling storms**: sudden floods of attach requests that can come
from a botnet (must be filtered) or from a real crowd such as a stadium emptying (must be
served). The demo shows how the AI agents tell the two apart, prepare ahead of time and
learn from past storms.

![The audience view during the botnet story](docs/dashboard.png)

## What you see

The demo runs in two browser windows that share one live session:

- **Audience view** (`/view`) shows the system architecture with its live state, the
  resilience lifecycle (anticipate, absorb, adapt, recover, evolve), a running comparison
  against three non-AI baselines on the same traffic, and live charts.
- **Operator console** (`/console`) is where the presenter starts stories, triggers
  disturbances (botnet, flash crowd, announced event) and types plain-language instructions.

The system has three tiers, following the Open RAN architecture:

| Tier | Component | What it does |
|---|---|---|
| SMO | LLM orchestrator | Turns an operator's plain-language instruction into a policy change |
| Non-RT RIC | LLM judge (every ~8 s) | Decides "attack or crowd?" using read-only tools: load statistics, the event calendar, a learned load forecast and a memory of past storms |
| Near-RT RIC | Fast controller (every 1 s, no LLM) | Applies the shared policy: admission filter, server capacity, reservations for booked events |
| RAN | Simulated cell | The attach control plane, driven by benign users, botnets and crowds |

There are four guided stories: **botnet attack + stadium event**, **scheduled stadium
event**, **unannounced crowd with the operator in the loop**, and **free play**.

## Quick start

You need Docker. An OpenRouter API key is needed for live runs; recorded replays work
without one.

```bash
git clone https://github.com/sotirischatzimiltis/agentic-ai-ran-resilience-demo.git
cd agentic-ai-ran-resilience-demo
cp .env.example .env          # then put your OpenRouter key in .env
docker compose up -d --build
```

Open <http://localhost:8080>, then open the audience view and the console from there.

## Documentation

- **[INSTALL.md](INSTALL.md)** ([PDF](docs/INSTALL.pdf)): requirements, step-by-step
  installation on macOS, Windows and Linux, updating, uninstalling, troubleshooting.
- **[RUN.md](RUN.md)** ([PDF](docs/RUN.pdf)): starting and stopping, the two windows,
  replays and live runs, each story with what to point out, visitor actions, operator
  instructions, memory, and a booth checklist.

## Repository layout

```
app/                  the demo application (FastAPI server + browser front end)
  main.py             web server, websocket hub, story presets
  session.py          one live episode: judge, fast loop, orchestrator, baselines
  reflex.py           Near-RT reflex (filter on within a second of an unexplained jump)
  memory.py           Evolve: cross-episode memory of past storms (get_lessons tool)
  forecaster/         learned load forecaster (quantile gradient-boosted trees) + training code
  replay.py           record and replay stories offline (no internet, no LLM calls)
  recordings/         bundled replays of the botnet, event and crowd stories
  static/             launcher, audience view, operator console (no external dependencies)
framework/            vendored snapshot of the research framework runtime (do not edit here)
data/                 created at run time: memory and site recordings (kept across restarts)
docs/                 PDF versions of the guides and the screenshot above
```

## Paper

This demo accompanies the arXiv paper
[doi:10.48550/arXiv.2611.03406](https://doi.org/10.48550/arXiv.2611.03406).
The Near-RT reflex, the learned forecaster, the cross-episode memory and the offline
replay are demo extensions beyond the evaluated system in that paper.

## For developers

**Retrain the forecaster** (inside the image, so scikit-learn matches the pinned version):

```bash
docker compose run --rm --no-deps -v "$PWD/app:/app/app" dashboard python -m app.forecaster.train
```

**Re-sync the vendored framework** from a checkout of `SignalingStormSimulation_PydanticAI`
placed next to this repo, then rebuild. See `framework/VENDORED.txt` for the demo edits that
must be re-applied to `runtime.py`.

```bash
SRC=../SignalingStormSimulation_PydanticAI
for d in agents shared sim mcp_server prompts; do
  rsync -a --delete --exclude='__pycache__' "$SRC/$d" framework/
done
cp "$SRC/runtime.py" framework/runtime.py
cp "$SRC/scripts/run.py" framework/scripts/run.py
```

## License

Released under the [MIT License](LICENSE).
