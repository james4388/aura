# Aura

Autonomous Updating & Recursive Agent: an agent for your own Mac or Windows PC. You give it a job; it works in your browser, your apps and your files, asks before anything risky, and learns from what went wrong, keeping only the lessons that prove themselves.

- **Any model.** Claude, OpenAI, or anything that speaks the common chat format: Ollama, LM Studio, vLLM, OpenRouter, Gemini.
- **Reads the screen as text.** Buttons and fields by name, through the browser and the system's own accessibility tools. Pictures only when text isn't enough, so models that can't see pictures work too.
- **Asks first.** Buying, sending, deleting, signing in, accepting terms, installing and changing settings each wait for your yes. That is decided in plain code, not by the model, and no lesson or setting can turn it off.
- **Its own workspace.** Commands run walled in to its folder where the system allows it (built in on a Mac, Docker on Windows).
- **Tasks and helpers.** A task list you can watch, and sub-agents that work at the same time.
- **Learns, and checks that it learned.** A mistake becomes a lesson. The lab then does practice jobs with and without it, and keeps it only if it helps.

This is a first version. See [what has been tried](#what-has-been-tried-so-far) before you rely on it.

## Set up

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches the Python Aura needs (3.14 or newer), and Chrome or Edge.

**Windows** (in PowerShell):

```powershell
git clone https://github.com/james4388/aura; cd aura
uv tool install .
aura setup
aura check
```

**Mac** (in Terminal):

```bash
git clone https://github.com/james4388/aura && cd aura
uv tool install .
aura setup
aura check
```

On a Mac, turn on Terminal (or the app you start Aura from) under System Settings, Privacy & Security, in both Accessibility and Screen Recording. Then close and open it again.

`aura setup` asks which model to use. For a model on your own computer, install [Ollama](https://ollama.com) and pull one that can use tools first. `aura check` tries everything with a small practice window and needs no model.

## Use

```bash
aura app                                  # a window in your browser
aura run "Put the totals of sales.csv in summary.txt"
aura good                                 # it did what you asked
aura bad "you counted the void rows"      # it didn't, and this is why
aura runs      # earlier jobs     aura show      # what the last one did
aura lessons   # what it learned  aura tasks     # the task list
```

Press Ctrl+C while it works to tell it something or stop it. When it works on your desktop, pushing the mouse into the top left corner stops it, and it waits whenever you use the mouse yourself.

For websites where you have an account, sign in once in Aura's own browser window. It never types passwords, codes or card numbers; it hands those steps to you.

Files it changes are copied to `~/.aura/backups` first. Settings are in `~/.aura/config.toml`, explained in [docs/settings.md](docs/settings.md).

## The lab

```bash
aura lab selftest        # does the lab itself work? No model needed
aura lab practice        # do practice jobs and collect lessons
aura lab test            # each new lesson, with and without
aura lab score           # exam jobs: everything learned against nothing learned
aura lab save            # turn your last good job into a practice job
```

With a paid model it first says what it may cost, waits for your yes, and stops at a limit. How it decides is in [docs/lab.md](docs/lab.md).

## What has been tried so far

| | |
|---|---|
| On Linux, for real | The browser part on Chromium, the desktop part on a small GTK app, the sandbox, the window, the lab |
| On Windows, for real | A clean Windows Server 2025 PC that GitHub lends out: all the tests, reading, clicking, typing and saving in the practice app, writing in Notepad, the browser jobs in Chrome, and the test script below |
| On a Mac, for real | A clean Mac that GitHub lends out: the same, with TextEdit, and the wall around commands. On a MacBook with an M1 chip in daily use, a first run passed 9 of 13 parts: reading, clicking and typing worked, pictures of the screen still needed the person's permission, and the three browser jobs failed with a fault that has since been fixed |
| With made-up systems only | The Docker wall that Windows uses. Without Docker running, Windows has no wall, so Aura asks before each command |
| With a stand-in program only | Every job, lesson and score. **No real AI model has run it yet**, so nothing here says how well a model does |

To try it on a computer without installing anything, and get a report you can send back:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test-windows.ps1
```
```bash
bash scripts/test-mac.sh
```

Each works in a throwaway folder and leaves only the report.

## More

- [How it works](docs/how-it-works.md)
- [Settings](docs/settings.md)
- [The lab](docs/lab.md)
- Tests: `uv run pytest`. Browser tests need Chrome; the Linux desktop tests need Xvfb, openbox, xdotool and AT-SPI. Whatever is missing is skipped.
