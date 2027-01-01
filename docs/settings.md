# Settings

`aura setup` writes `~/.aura/config.toml`. Keys never go in it: on a Mac they are kept in the Keychain, on Windows in the Credential Manager, elsewhere in `~/.aura/.env`, which only you can read. The full window changes most of this for you. `aura key claude` gives a model its key, at a prompt that shows nothing; `aura key claude --forget` takes it away. For Claude, a Console sign-in made with `ant auth login` works too, with no key. (`~` is your home folder; on Windows, `C:\Users\you`.)

```toml
workspace = "~/Aura"            # the folder it may work in freely
folders = ["~/Documents/work"]  # other folders it may read and change
permission = "ask"              # how much it asks: "ask", "auto" (Autopilot) or "always"; what can't be undone asks in each of them
check = true                    # a second look at finished work, with fresh eyes
learn = true                    # turn mistakes into lessons
remember = true                 # find earlier jobs and opened documents again by their words
speech = "small"                # the speech model for recordings and videos: "small" (190 MB) or "large" (574 MB, better, slower)
unproven_lessons = true         # show lessons the lab hasn't tested yet, marked as such
skill_folders = ["~/.claude/skills"]
on = []                         # ways of working that aren't proven yet, like "think-less", to use all the same
off = []                        # newer ways of working to switch off; the lab page says which there are

[limits]
steps = 150
dollars = 5.0                   # for one job; it asks before going over

[roles]                         # which model does what; the rest use main
main = "claude"
# planner = "claude"            # plans each job first and steps in when the work gets stuck; no planner when left out
helper = "local"                # sub-agents
checker = "claude"              # the second look
learner = "claude"              # turns a job into lessons
# reviewer = "quick"            # looks at single steps in Autopilot; a small, quick one is best

[models.claude]
kind = "claude"
model = "claude-opus-5-6"
key_env = "ANTHROPIC_API_KEY"
context = 1000000
price_in = 4.0                  # dollars per million tokens, to show what a job costs
price_cached = 0.2              # for the part it has seen before; a tenth of price_in when left out
price_out = 20.0

[models.local]
kind = "chat"                   # Ollama, LM Studio, vLLM, OpenRouter, Gemini and most others
model = "qwen3.8:27b"
base_url = "http://127.0.0.1:11434/v1"
context = 32000
vision = false
tools = "native"                # or "text", for models whose server doesn't support tools

[browser]
headless = false                # true hides Aura's browser window
path = ""                       # Chrome, Edge, Brave or Chromium; found by itself when empty
allow_local = false             # true lets it open addresses in your own network without asking
# attach = "http://127.0.0.1:9222"   # work in a Chrome you started with --remote-debugging-port instead

[sandbox]
kind = "auto"                   # auto, docker or none
image = "python:3.14-slim"

[mcp.notes]                     # a tool add-on (MCP), run on this computer
command = ["npx", "-y", "some-mcp-server"]
```

`kind = "openai"` uses OpenAI's Responses API, which their newer models need for tools.

**Local models.** Pick one that can use tools, and give it at least 32,000 tokens of context, better 64,000. Ollama's own default is 4,000 on a computer with less than 24 GB of memory and 32,000 up to 48 GB. Move the context length slider in Ollama's settings, or start it with `OLLAMA_CONTEXT_LENGTH=64000 ollama serve`.

### A model on another computer

Aura can use a model that runs on a bigger computer of yours.

On that computer, let others on your network reach it:

- **Ollama on a Mac:** run `launchctl setenv OLLAMA_HOST "0.0.0.0:11434"`, then quit Ollama and open it again.
- **LM Studio:** turn on "Serve on Local Network" in its server settings.

Anyone on that network can then use it, so do this only on one you trust. Or leave it closed and go through SSH instead: `ssh -N -L 11434:127.0.0.1:11434 that-computer`, and use `127.0.0.1` as the address below.

Then, where Aura is, give a job with the address. It finds the model, tries it and keeps it in your settings, so later jobs don't need the address:

```bash
aura run --at that-computer.local --model qwen3.8 "your job"
```

`aura setup --at that-computer.local` does the same without a job. To see how well a model does first:

```bash
aura lab bench --at that-computer.local              # Ollama; for LM Studio add :1234
aura lab bench --at that-computer.local qwen3.8:27b  # a certain model
```

It lists the models there, tries that the one you pick can use a tool, checks its context, adds it to your settings and runs the practice jobs with it. A Mac may ask whether Terminal may find devices on your network: say yes.

Models that can use tools, by the memory they take (from Ollama's own pages, December 2026):

| Model | Takes about | Sees pictures |
|---|---|---|
| `gpt-oss:20b` | 14 GB | no |
| `qwen3.8:27b` | 18 GB | yes |
| `qwen4:35b-a3b` | 37 GB | yes |
| `gpt-oss:120b` | 65 GB | no |

The context needs memory on top of that. None of them has been tried with Aura yet.

### A paid model

In the app, Settings has one form for all of them: a type, an address where it isn't the usual one, and the key. The key goes to the Mac's Keychain or Windows' Credential Manager.

Claude also works through Azure (Microsoft Foundry). Pick Anthropic, paste the address of your resource (`https://YOUR-RESOURCE.services.ai.azure.com/anthropic`; the longer one that ends in `/v1/messages` is fine too) and its key, and type the name you gave your deployment. Azure doesn't say which models are there, so Aura can't list them. Where that name doesn't hold the model's own name, Aura asks what it costs, because the spending limit needs it. When Claude declines a step for safety, Anthropic can have another of its models answer that step; Azure can't do that yet, so there the job stops and says so.

To see how a paid model does on the practice jobs, name it. It is added to your settings, and the model that does your everyday work stays what it is:

```bash
aura lab bench gpt-6.2-sol
aura lab bench my-deployment --at https://YOUR-RESOURCE.services.ai.azure.com/anthropic
```

The tools go first, for free. Then it says what the model is likely to cost, asks, and stops by itself before $3, or what you give with `--limit`.

**Skills** are folders with a `SKILL.md`, in the open format other agents use too. Aura looks in `~/.aura/skills`, in `skills` in the workspace, and in `skill_folders`.

**More than one model.** `aura use` lists them, `aura use 26b` makes one do the work from now on, and `aura run --model 26b "..."` uses one for a single job. A part of the name is enough.

Other places: set `AURA_HOME`, `AURA_WORKSPACE` or `AURA_MODEL` to override a setting for one run.
