# How to Run the Agentic AI-RAN Resilience Demo

This guide explains how to use the demo once it is installed (see **[INSTALL.md](INSTALL.md)**).
It covers the two windows, replays and live runs, each story with what to point out,
and a checklist for running it at a booth.

---

## 1. Start and stop

Run these in the demo folder:

```bash
docker compose up -d      # start (in the background)
docker compose down       # stop
docker compose logs -f    # watch the server log (Ctrl+C to stop watching)
```

Then open <http://localhost:8080>.

---

## 2. The two windows

The launcher at <http://localhost:8080> opens two windows that show the **same live session**:

| Window | Address | Who looks at it | What it shows |
|---|---|---|---|
| **Audience view** | <http://localhost:8080/view> | The audience, on the big screen | Architecture with live state, lifecycle stages, captions, comparison table, charts. No controls. |
| **Operator console** | <http://localhost:8080/console> | The presenter | Story picker, start/stop, replay, visitor actions, operator instructions, memory, raw agent log |

**Two screens (recommended):** drag the audience view onto the second monitor and make it
full screen (Ctrl+Cmd+F on macOS, F11 on Windows and Linux). Keep the console on your laptop.

**One screen:** open the audience view in one browser tab and the console in another, and
switch between them. Everything you start in the console also appears in the audience view.

Other people on the same network can watch too. Replace `localhost` with your computer's
IP address, for example `http://192.168.1.20:8080/view`. Windows that join late catch up
with the full history.

---

## 3. Two ways to run a story

### Recorded replay (no key, no internet)

1. In the console pick a story under **Story / scenario**.
2. Click **▶ Replay**.

The story plays exactly as it was recorded during a real live run, including every
decision and every message from the agents. A **RECORDED REPLAY** badge shows on both
windows. Replays exist for the botnet, scheduled event and unannounced crowd stories. Use a
replay when the network is unreliable, or as a safe first run.

### Live run (needs the API key)

1. In the console pick a story under **Story / scenario**.
2. Choose a **Speed**. *1× real time* is best for presenting, and *2× faster* is good for a
   quick check.
3. Click **Start live**.

The console first runs the three baselines on the same traffic (a few seconds), then starts
the live agentic run. The language models are called live, so every run is slightly
different. A story lasts about 2 minutes at 1×. **Stop** ends it at any time.

While a story runs, the **Presenter script** panel in the console shows the current step
of the story and what to say. The captions in the dark banner on the audience view follow
the same steps.

---

## 4. Reading the audience view

From top to bottom:

- **Lifecycle stages**: *Anticipate, Absorb, Adapt, Recover, Evolve*. A stage lights up
  while the system is in it, with a one-line explanation.
- **Caption banner**: what is happening right now, in one sentence.
- **Architecture panel**: the tiers of the system with live values. These are the SMO
  orchestrator, the Non-RT judge with its memory and tools, the shared policy, the Near-RT
  fast loop and reflex, and the simulated cell with its traffic sources. An arrow lights up
  when a message passes between two tiers.
- **Live comparison**: the agentic system against three non-AI controllers on the
  **same traffic**:
  - *Rule-based* has the agent's logic hard-coded but cannot read the event calendar.
  - *Lyapunov* scales servers with load and has no filter.
  - *Static* runs a fixed 8 servers.

  The columns are:
  - **Resilience P**, the overall score (higher is better);
  - **Benign served**, the share of legitimate users who got through;
  - **False pos.**, the share of legitimate users wrongly filtered;
  - **Avg servers**, the average number of servers online (cost);
  - a bar showing what happened to the botnet's requests (filtered, failed, or got through).
- **Decision card**: the latest decision. For the judge it shows the tools it called, what
  each returned, and its reasoning.
- **Charts**: arrival rate (with the judge's forecast band), queue, servers and service
  quality, each with the rule-based baseline dashed for comparison. Diamond and triangle
  markers show when the agents acted.

---

## 5. The stories

### ★ Botnet attack + stadium event (the main story)

A botnet floods the cell while a football match is on the calendar for later.

What to point out:

1. **The filter switches on within a second** of the botnet starting. This is the Near-RT
   reflex, and there is no language model on this real-time path.
2. **The LLM judge confirms the attack**, tunes the filter, and reads the event calendar.
   From the event's name and venue it estimates the crowd (about 75,000 people) and **books
   11 servers** for the match.
3. **The botnet stops and the filter is released.** Reactive controllers scale down.
4. **The match crowd arrives on servers that are already running**, so it is served and not
   filtered. The rule-based controller has to scale up again, and its service quality drops
   sharply.

Typical result: agentic P ≈ 0.92, against 0.76 (rule-based), 0.74 (Lyapunov) and 0.81
(static, with more servers).

### Scheduled stadium event

Only a scheduled event, with no attack. The judge estimates the crowd from the event name
alone and provisions before it arrives. This story is the clearest way to show
**anticipation**. Run it twice with memory on (section 7). The second time the judge uses
what it learned about the venue, and its crowd estimate becomes exact.

### Unannounced crowd with the operator in the loop

A legitimate crowd arrives with nothing on the calendar. The load jumps eight-fold within
seconds, so the reflex and the judge treat it as an attack and **legitimate users are
dropped**. This is the honest hard case.

**Your turn:** when the presenter script reaches the operator step, click its **Send** button,
which sends this instruction (or type your own):

> A legitimate crowd is leaving the arena next door right now. Put it on the event
> calendar: it is not an attack, so do not filter it, and protect service quality.

The orchestrator turns it into a policy change and puts the
crowd on the calendar. The judge now has the context it was missing and releases the filter.

With memory on, the next run of this story goes differently. The judge recognises a surge
of the same shape as a legitimate crowd and **releases the filter on its own**, with no
operator needed.

Typical result: agentic P ≈ 0.92 with about 98% of legitimate users served, using about half the
servers of the static controller.

### Free play

A calm 4-minute network with nothing scheduled. Visitors use the **Visitor actions** to
disturb it (section 6) and watch the system respond. This works well at a booth after a
guided story.

### More scenarios

Under the same menu: *Benign surge (ramp)*, *Benign surge (step)* and *Multi-storm*. These
have no captions and are useful for questions.

---

## 6. Things you can do during a live run

**Visitor actions** (console, left column):

| Button | What happens | What the system should do |
|---|---|---|
| **Launch botnet attack** | A botnet starts flooding the cell | Filter it |
| **Unannounced flash crowd** | Legitimate load arrives with no warning | Serve it |
| **Announce event** + venue | An event is put on the calendar about 40 s ahead | Estimate the crowd and book servers in advance |

The baselines are re-run with the same disturbance, so the comparison stays fair.

**Operator instructions** (console, *Operator intent → SMO orchestrator*). Type a goal in plain
language, or click a suggestion chip, then click **Send intent**. Examples:

- "Protect service quality, cost is secondary."
- "This is a genuine crowd, do not filter it."
- "Put a concert at the arena on the calendar in 40 seconds, about 20,000 people."

The orchestrator turns it into a policy change (a posture, a service floor, a calendar entry
or an instruction to the judge), and it **applies immediately**. Tick **review before
applying** if you want to approve or reject each change first.

**Toggles:**

- **Near-RT reflex** (console header). On by default. Switch it off to show the judge
  alone, which reacts more slowly.
- **learned forecast** (on the arrival-rate chart in the console). On by default. Switch it
  off to give the judge a simple straight-line forecast instead.
- **⚙ Settings → LLM for the Non-RT judge**. Changes the judge's model. The default is fast.
  Bigger models reason more slowly but the behaviour is similar.

---

## 7. Memory (the *Evolve* stage)

After every **completed** live story the system reviews what happened and writes short
lessons, for example "a surge of this shape at this site was a legitimate crowd" or "the
crowd at this venue was 84,000". Later stories read them through the judge's memory tool.
The console's **Memory · evolve** panel lists the lessons and highlights the ones being used.

- **use** turns memory on or off for the next run.
- **Clear** deletes all lessons, so the system starts from scratch.

Memory is stored in `data/memory.json` and survives restarts. **Clear it before a
public session** so that every audience sees the first-time behaviour, then run a story
twice to show learning.

---

## 8. Recording your own replays

Tick **⏺ record** in the console header before **Start live**. If the story runs to the end,
it is saved as that story's replay in `data/recordings/` and replaces the bundled one. A
stopped run is not saved. Record at the venue before the session if you want replays from
the same day.

---

## 9. Manual mode

The **Manual** tab in the console lets you set the traffic by hand with sliders (benign and
botnet arrival rates, servers, filter strength, retry timer). **Start sim** runs the
simulator without agents, and **Spawn agents** adds the agents to the running simulator. Use
it to answer "what if" questions.

---

## 10. Booth checklist

**The day before**

- [ ] `docker compose up -d --build` on the booth laptop, and check that **⚙ Settings**
      shows **API key ✓**.
- [ ] Run each story once live at 2×, and play each replay once.
- [ ] Check your OpenRouter credit.

**Before the session**

- [ ] Start Docker and the demo. Open the launcher and put the audience view full screen on the
      big screen and the console on the laptop.
- [ ] **Clear** the memory in the console.
- [ ] Check that **Near-RT reflex** and **learned forecast** are on, and that
      **review before applying** is off.
- [ ] Optional: tick **⏺ record** for the first live run to refresh the replay.

**If the network fails**

- Use **▶ Replay** for the botnet, event and crowd stories. Replays need no internet.

---

## 11. Common problems

| Problem | Fix |
|---|---|
| **Start live** shows "Live runs need an OpenRouter API key" | Put the key in `.env` and run `docker compose up -d` (see INSTALL.md, section 3) |
| The judge's decisions stop or show errors | Network or OpenRouter credit. Switch to **▶ Replay** and check `docker compose logs -f` |
| The audience view does not follow the console | Reload the audience view. It catches up with the running session |
| A visitor action shows "Visitor actions need a running demo preset" | They need a running live story. They do not work during replays or in Manual mode |
| "No recording for this story yet" | Only the botnet, event and crowd stories have replays. Record one with **⏺ record** |
