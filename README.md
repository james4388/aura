# Aura

Autonomous Updating & Recursive Agent: an agent for your own Mac or Windows PC. You give it a job; it works in your browser, your apps and your files, asks before anything risky, and learns from what went wrong, keeping only the lessons that prove themselves.

- **Any model.** Claude, OpenAI, or anything that speaks the common chat format: Ollama, LM Studio, vLLM, OpenRouter, Gemini.
- **Reads the screen as text.** Buttons and fields by name, through the browser and the system's own accessibility tools. Pictures only when text isn't enough, so models that can't see pictures work too.
- **Opens what you give it.** PDF, scans, Word, Excel, slides, photos, mail and zip: a small file whole, a big one in the parts it needs. It makes and changes Word, Excel and PowerPoint files too.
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

`aura setup` asks which model to use, and finds the ones on a server of yours by itself. Each computer has its own settings. For a model on your own computer, install [Ollama](https://ollama.com) and pull one that can use tools first. `aura check` tries everything with a small practice window and needs no model.

## Use

```bash
aura install --open                       # an Aura icon in Applications or the Start menu, and start it
aura bubble                               # the same from Terminal: a small bubble at the edge of your screen (Mac and Windows)
aura app                                  # the full window, in your browser
aura run "Put the totals of sales.csv in summary.txt"
aura good                                 # it did what you asked
aura bad "you counted the void rows"      # it didn't, and this is why
aura runs      # earlier jobs     aura show      # what the last one did
aura find WORDS   # an earlier job, or a document it opened
aura chrome    # a tab group of its own in your Chrome, through a small extension you add once
aura export    # every step of the last job in a file, to find out what went wrong; nothing private in it
aura lessons   # what it learned  aura tasks     # the task list
```

If your model runs on another computer in your home, macOS asks once whether Aura may find devices on your local network. Say yes, or it can't reach the model.

On a Mac there is also a script that needs nothing set up first: `bash scripts/aura-mac.sh "your job"`.

### The bubble

`aura bubble` puts Aura at the edge of your screen. Click it, or press Option+Space (Ctrl+Alt+Space on Windows), and say what to do. While it works, one line says what it is about to do, the ring is its checklist, and the window it works in has an outline with a Stop button. Its own pointer shows where it is going to press. It asks you yes or no right there. Escape twice stops it. The shield beside the box sets how much it asks.

The bubble isn't in the pictures Aura takes, Aura's own clicks go through it, and what Aura types never lands in it, so it can't answer its own questions. Only one job at a time has the mouse, the keyboard and your apps. Helpers read web pages, work with files and run commands in the background.

### Files

Drop a file on the bubble or the window, paste a picture, or press the paperclip. Or say where it is. Aura opens PDF, Word, Excel, CSV, slides, books (EPUB), web pages, saved mail with what is attached, zip files, and photos such as an iPhone's. Pages that were scanned it looks at as pictures, and a model that can't see gets the words that your Mac or Windows reads from them. The old .ppt can't be opened yet.

Of a video it sees pictures from any moment, and it writes down what is said in recordings and videos, in about 100 languages. The first time, it asks to fetch the speech model for that ([Whisper](https://github.com/ggml-org/whisper.cpp), 190 MB). The listening is done on your own computer, and what was heard is kept there, so you can ask about it later.

A small file is read whole. Of a big one the model first gets an overview, then searches in it and reads the pages, sections or rows it needs, so a long file never fills up a job. Sums over a big table are worked out over all its rows, not read by the model. Your file is never changed by reading it.

### The full window

The arrows on the bubble's card open it. It has the jobs of today and before, each with its checklist, every step, the files it made and what it cost. There you also:

- **Connect a model:** one form for Ollama, anything OpenAI compatible, OpenAI, Anthropic and Gemini. Pick the type, give the address or the key, and it lists the models. A key goes into your Mac's Keychain or Windows' Credential Manager, and never out unlocked to an address outside your home without your word. Your own models are tried first; a paid one isn't, because every answer costs money.
- **Say who does what:** one model for everything, a bigger one that plans, checks and steps in when the work gets stuck, or a model for each part.
- **See what it learned:** every lesson with its proof, to test, change or forget.
- **Pick the folders** it may work in.

### In Terminal

Press Ctrl+C while it works to tell it something or stop it. When it works on your desktop, pushing the mouse into the top left corner stops it, and it waits whenever you use the mouse yourself.

For websites where you have an account, sign in once in Aura's own browser window. It never types passwords, codes or card numbers; it hands those steps to you.

Files it changes are copied to `~/.aura/backups` first. Settings are in `~/.aura/config.toml`, explained in [docs/settings.md](docs/settings.md).

## The lab

```bash
aura lab tools           # every practice job with the tools alone, no model: should be right every time
aura lab bench           # the same jobs with your model, after the tools passed
aura lab bench --prove   # and then other jobs, with and without the newest changes to Aura itself
aura lab compare         # all the models and versions you ran, side by side, on the jobs they share
aura lab selftest        # does the lab itself work? No model needed
aura lab practice        # do practice jobs and collect lessons
aura lab test            # each new lesson, with and without
aura lab score           # exam jobs: everything learned against nothing learned
aura lab save            # turn your last good job into a practice job
```

The first two are how you know whose fault a failure is. A job that isn't right with the tools alone is a fault in Aura's tools, and no model gets it. When a model gets a job wrong, the lab says whether the tools, the model or Aura's own instructions were at fault, with the evidence, or says that it can't tell.

Every run keeps its tokens, cost, time (model and tools apart), steps, errors and more, for the lab and for your own jobs. `aura lab compare --csv runs.csv` writes them all out.

With a paid model it first says what it may cost, waits for your yes, and stops at a limit. How it decides is in [docs/lab.md](docs/lab.md).

## What has been tried so far

| | |
|---|---|
| On Linux, for real | The browser part on Chromium, the desktop part on a small GTK app, the sandbox, the window, the lab |
| On Windows, for real | A clean Windows Server 2025 PC that GitHub lends out: all the tests, reading, clicking, typing and saving in the practice app, writing in Notepad, the browser jobs in Chrome, the bubble, and the test script below |
| On a Mac, for real | A clean Mac that GitHub lends out: the same, with TextEdit, the bubble, and the wall around commands. On a MacBook with an M1 chip in daily use, all 14 parts of the test script below |
| With made-up systems only | The Docker wall that Windows uses. Without Docker running, Windows has no wall, so Aura asks before each command |
| With the tools alone, no model | All ten kinds of practice job on GitHub's Windows PC and Mac, right in 50 of 50 runs on each. On Linux, the eight kinds that don't need a desktop app |
| With a real model | Three local models in Ollama on another computer, from a MacBook, on the practice jobs and on small jobs of daily life. Scores stay on the computer that made them: `aura lab compare` shows yours |
| With a stand-in program only | Lessons, scores, and saying whose fault a failure was, tried with faults planted on purpose |

To try it on a computer without installing anything, and get a report you can send back:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test-windows.ps1
```
```bash
bash scripts/test-mac.sh
```

Each works in a throwaway folder and leaves only the report.

To try a real model on a Mac, on the practice jobs:

```bash
bash scripts/try-model-mac.sh                        # Claude, paid by use
bash scripts/try-model-mac.sh --at that-computer.local  # a model on another computer of yours, free
```

It does the tools-alone part first, then says what the model may cost and waits for your yes. It stops before $3 unless you add `--limit 5`. The key is typed at a prompt that shows nothing and is kept in the Mac's Keychain. For a model on another computer, see [settings](docs/settings.md#a-model-on-another-computer).

## More

- [How it works](docs/how-it-works.md)
- [Settings](docs/settings.md)
- [The lab](docs/lab.md)
- Tests: `uv run pytest`. Browser tests need Chrome; the Linux desktop tests need Xvfb, openbox, xdotool and AT-SPI. Whatever is missing is skipped.
