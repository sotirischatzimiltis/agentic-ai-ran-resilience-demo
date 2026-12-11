# How to Install the Agentic AI-RAN Resilience Demo

This guide takes you from a clean machine to the demo running in your browser.
It takes about 10 minutes, most of it waiting for the first build.
To use the demo once it is installed, see **[RUN.md](RUN.md)**.

---

## 1. What you need

| Item | Details |
|---|---|
| Computer | macOS, Windows 10/11 or Linux. Intel/AMD or Apple silicon. At least 4 GB of RAM and 2 GB of free disk space. |
| Docker | **Docker Desktop** on macOS and Windows, or **Docker Engine with the Compose plugin** on Linux. Docker is the only software the demo needs. |
| Browser | A recent Chrome, Edge, Firefox or Safari. |
| Internet | Needed for the first build (to download Python packages) and for live runs (the AI agents call a language model online). Recorded replays run fully offline. |
| OpenRouter API key | Needed for **live runs** only. Recorded replays work without a key. A live story costs a few cents. |
| Port 8080 | Must be free on your machine. Section 7 explains how to use another port. |

You do **not** need to install Python or any other packages. Everything runs inside Docker.

### Get Docker

- **macOS / Windows**: install Docker Desktop from <https://www.docker.com/products/docker-desktop/>,
  then start it and wait until it reports that Docker is running.
  On Windows, accept the WSL 2 option if the installer asks for it.
- **Linux**: install Docker Engine and the Compose plugin by following
  <https://docs.docker.com/engine/install/>.
  To run `docker` without `sudo`, add yourself to the `docker` group and log in again.

Check that Docker works by opening a terminal (PowerShell on Windows) and running:

```bash
docker --version
docker compose version
```

Both commands should print a version. Compose must be **v2** (the command is `docker compose`, with a space).

### Get an OpenRouter API key (for live runs)

1. Create an account at <https://openrouter.ai>.
2. Add a small amount of credit (a couple of dollars is plenty for many runs).
3. Create a key at <https://openrouter.ai/keys> and copy it. It starts with `sk-or-`.

The demo uses two models through OpenRouter: `openai/gpt-5.4-mini` for the orchestrator
and, by default, `google/gemini-3.1-flash-lite` for the judge.

---

## 2. Download the demo

**With git:**

```bash
git clone https://github.com/sotirischatzimiltis/agentic-ai-ran-resilience-demo.git
cd agentic-ai-ran-resilience-demo
```

**Without git:** on the GitHub page click **Code → Download ZIP**, unzip it, and open a
terminal in the unzipped folder (the one that contains `docker-compose.yml`).

---

## 3. Add your API key

Create your own settings file from the template.

macOS / Linux:

```bash
cp .env.example .env
```

Windows (PowerShell):

```powershell
Copy-Item .env.example .env
```

Open `.env` in any text editor and paste your key after the `=` sign:

```
OPENROUTER_API_KEY=sk-or-v1-...your key...
```

Save the file. The key stays on your machine. It is never shown in the browser, and
`.env` is excluded from git. If you only want to use recorded replays, you can skip this
step. You can add the key later and apply it with `docker compose up -d`.

---

## 4. Build and start

From the demo folder run:

```bash
docker compose up -d --build
```

The first build downloads a Python base image and the Python packages, which takes about
3 to 5 minutes. Later starts take a few seconds. The `-d` flag runs the demo in the
background, so you can close the terminal afterwards.

---

## 5. Check that it works

1. Open <http://localhost:8080>. You should see the **launcher** with two cards,
   *Audience view* and *Operator console*.
2. Click **Open console**. At the top right open **⚙ Settings**. It should say
   **API key ✓**. If it says *API key missing*, see section 7.
3. In the console pick **★ Botnet attack + stadium event** under *Story / scenario*
   and click **▶ Replay**. The charts should start moving and a **RECORDED REPLAY** badge
   should appear. This works without a key or internet access.

If all three steps work, the installation is complete. Continue with **[RUN.md](RUN.md)**.

To watch the server's log:

```bash
docker compose logs -f
```

---

## 6. Stop, update, uninstall

| Task | Command (run in the demo folder) |
|---|---|
| Stop the demo | `docker compose down` |
| Start it again | `docker compose up -d` |
| Update to the latest version | `git pull` then `docker compose up -d --build` |
| Uninstall | `docker compose down --rmi all`, then delete the demo folder |

The `data/` folder in the demo folder holds the demo's memory of past storms and any
replays you record yourself. It survives restarts and updates. Delete it to start from
scratch.

---

## 7. Troubleshooting

**"Cannot connect to the Docker daemon" or "docker: command not found".**
Docker Desktop is not running or not installed. Start Docker Desktop and wait until it says
it is running, then try again.

**Port 8080 is already in use.**
Edit `docker-compose.yml` and change the line `- "8080:8080"` to, for example,
`- "8081:8080"`. Then run `docker compose up -d` and open <http://localhost:8081>.

**The console says "API key missing", or a live run shows an API key error.**
Check that the file is called exactly `.env` (not `.env.txt`) and sits next to
`docker-compose.yml`, and that the line reads `OPENROUTER_API_KEY=sk-or-...` with no spaces
or quotes. Then apply the change with `docker compose up -d`.

**A live run starts but the judge never decides, or shows errors in the timeline.**
Check your internet connection and that your OpenRouter account has credit. The raw agent
log in the console (and `docker compose logs -f`) shows the exact error. Recorded replays
keep working in the meantime.

**The page loads but nothing moves.**
Reload the page. If you use several windows, each one reconnects on its own. Check
`docker compose logs -f` for errors.

**The build fails while downloading packages.**
This is usually a network or proxy problem. Run `docker compose build --no-cache` once the
connection is stable.

**Windows: the `.env` file was saved as `.env.txt`.**
In Notepad choose *Save as type: All files* and type the name `.env`. Alternatively run
`Rename-Item .env.txt .env` in PowerShell.
