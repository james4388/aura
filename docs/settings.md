# Settings

`aura setup` writes `~/.aura/config.toml`. Keys go in `~/.aura/.env` next to it, never in the settings file. (`~` is your home folder; on Windows, `C:\Users\you`.)

```toml
workspace = "~/Aura"            # the folder it may work in freely
folders = ["~/Documents/work"]  # other folders it may read and change
check = true                    # a second look at finished work, with fresh eyes
learn = true                    # turn mistakes into lessons
unproven_lessons = true         # show lessons the lab hasn't tested yet, marked as such
skill_folders = ["~/.claude/skills"]

[limits]
steps = 150
dollars = 5.0                   # for one job; it asks before going over

[roles]                         # which model does what; the rest use main
main = "claude"
helper = "local"                # sub-agents
checker = "claude"              # the second look
learner = "claude"              # turns a job into lessons

[models.claude]
kind = "claude"
model = "claude-opus-5-6"
key_env = "ANTHROPIC_API_KEY"
context = 1000000
price_in = 4.0                  # dollars per million tokens, to show what a job costs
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
image = "python:3.12-slim"

[mcp.notes]                     # a tool add-on (MCP), run on this computer
command = ["npx", "-y", "some-mcp-server"]
```

`kind = "openai"` uses OpenAI's Responses API, which their newer models need for tools.

**Local models.** Pick one that can use tools, and give it at least 32,000 tokens of context. Ollama's own default is much smaller: set `OLLAMA_CONTEXT_LENGTH=32000` before you start it.

**Skills** are folders with a `SKILL.md`, in the open format other agents use too. Aura looks in `~/.aura/skills`, in `skills` in the workspace, and in `skill_folders`.

Other places: set `AURA_HOME`, `AURA_WORKSPACE` or `AURA_MODEL` to override a setting for one run.
