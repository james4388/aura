# How it works

**The loop** (`loop.py`). Look, choose a step, take it, see what changed, until the job is done. The conversation is only ever added to. When it gets long, the model writes itself a hand-over and starts a fresh one. Every step is written down in `~/.aura/runs`, so a job can be stopped and picked up again.

**The gate** (`gate.py`). Before a step runs, plain code looks at what it lands on: the button's name, the words around it, the command, the folder. Money, sending, deleting, signing in, terms, installing and settings always ask you. The model doesn't grade its own risk. These are rules over words, so a page built to fool them could; two things back them up. Aura never types into a password box, and commands without a wall around them always ask.

**What others wrote** (pages, files, apps) reaches the model marked as outside text, which it is told to treat as information. While a question to you is open, nothing of Aura's touches the mouse or keyboard, and it never works its own window. It can't press its own yes.

**The browser** (`browser/`) is Chrome with a profile of its own, driven through Chrome's own developer protocol. A page becomes text with a number for each control. After a step only what changed comes back, which keeps jobs cheap. Clicks are real mouse events, and a control that is covered, gone or greyed out is refused rather than guessed at. Frames from other sites (some payment forms, for example) can only be seen as a picture.

**The desktop** (`desktop/`) does the same for apps, through UI Automation on Windows and the Accessibility API on a Mac. A control is worked through the system where possible, so the mouse stays yours. Just before each step it is looked up again; if it changed, the step is refused.

**The sandbox** (`sandbox.py`). Commands can write only in the workspace, can't see the rest of your home folder, and have no internet unless it is asked for. That is Seatbelt on a Mac, bubblewrap on Linux, and Docker on Windows. Without any of them each command asks you.

**Learning** (`learn/`).
- A failed step, a wrong result or your correction becomes a lesson: when this, do that. It must point to the record that shows it.
- A new lesson is a guess. Jobs see it marked "not proven", until the lab decides. The lab's verdict counts only for the model it was tested with.
- A job done right twice with the same steps becomes a script. It replays without the model, through the same gate, and hands back to the model when a step fails.
- A lesson can't say what needs no asking, and can't hold a password, key or address.

**Models** (`models/`). Three connections: Claude's own, OpenAI's Responses API, and the chat format nearly everything else speaks. Models that can't call tools get them as plain text.

## The bubble

`aura bubble` is one see-through page over the whole screen (`bubble/page.html`), served by the same small server as the full window and locked with the same secret. The page says where it is solid, and everywhere else the mouse goes through to the program below. On a Mac it is a panel that never becomes the program in front (`bubble/mac.py`), on Windows a window that doesn't take the focus by itself (`bubble/windows.py`).

Between Aura and its hands sits a thin layer (`Watched` in `bubble/shell.py`):

- before a press it shows where, for about half a second;
- while Aura works the mouse, the whole bubble lets the mouse through, so Aura can't press its own yes;
- before Aura types, the bubble gives the keyboard back. If you are writing in it, Aura waits until you are done;
- pictures of the screen leave the bubble out, and it isn't in the list of windows.

None of this runs in the lab or in `aura run`.

## One job has the mouse

Only the main job in front can use the mouse, the keyboard and your apps, and two of them take turns (`control.py`). A lock file keeps this true between two Auras on one computer. Helpers and background jobs don't have those tools at all, and on a Mac the wall around commands keeps scripts away from them too.
