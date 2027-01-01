# How it works

**The loop** (`loop.py`). Look, choose a step, take it, see what changed, until the job is done. Every step is written down in `~/.aura/runs`, so a job can be stopped and picked up again.

**Room for long jobs** (`context.py`). A conversation is only ever added to, until it takes three quarters of what the model can hold, less room for its answer. Then Aura puts away what can be had again, oldest first, until it is under half: earlier thoughts, pictures, copies of pages and windows, then long results. Those go to a file in the job's own folder, and what stays says where, so the model can read them back. The newest few stay as they are. It is done in one go, because a paid model reads an unchanged start of a conversation from its cache at a fraction of the price. If that isn't enough, the model writes itself a hand-over and the job goes on in a new conversation. How much is taken is learned from what the server counts. Some servers leave a model's earlier thoughts out of what it reads, so a count that falls for that reason isn't taken for a model that holds little.

What you said is never left to a summary. The job in your words, what you added on the way, your answers and each yes and no are taken from the record by code, word for word. Each yes is marked as used up, and Aura still asks before the next such step, because the gate in front of a step doesn't read the conversation at all. The limit is each model's own, so a helper or another model with less room gets less. Aura goes by the tokens the server counts, and learns the real limit when a server says it is too long, or cuts off the start without saying so.

**The gate** (`gate.py`). Before a step runs, plain code looks at what it lands on: the button's name, the words around it, the command, the folder. Money, sending, handing in a form, deleting, signing in, terms and installing always ask you. A button that says Submit always counts as handing in, and so does Finish or Confirm on the last page of a form. Next, Save and Back don't ask. A statement such as "I certify", and a signature, are yours alone: no yes makes them Aura's. Reading a page with its own code can be allowed for the rest of a job, but code that can press or send asks each time. The model doesn't grade its own risk. These are rules over words, so a page built to fool them could; two things back them up. Aura never types into a password box, and a command without a wall around it asks unless it only looks.

**What others wrote** (pages, files, apps) reaches the model marked as outside text, which it is told to treat as information. While a question to you is open, nothing of Aura's touches the mouse or keyboard, and it never works its own window. It can't press its own yes.

**The browser** (`browser/`) is Chrome with a profile of its own, driven through Chrome's own developer protocol. A page becomes text with a number for each control. After a step only what changed comes back, which keeps jobs cheap. Clicks are real mouse events, and a control that is covered, gone or greyed out is refused rather than guessed at. Frames from other sites (some payment forms, for example) can only be seen as a picture.

**The desktop** (`desktop/`) does the same for apps, through UI Automation on Windows and the Accessibility API on a Mac. A control is worked through the system where possible, so the mouse stays yours. Just before each step it is looked up again; if it changed, the step is refused.

**How much it asks** (`gate.py`, `autopilot.py`). For the rest (reading or writing outside your folders, a command without a wall that only looks, a switch in an app's settings, a tool of another program) you choose, with the shield beside the box you type in:

- **Always ask:** each such step waits for you. This is how Aura starts.
- **Allow all in this job:** they go ahead until this job is done.
- **Autopilot:** a quick model looks at each one and lets the clear ones pass. It sees what you asked for and what the step lands on, never the whole job, and what comes from pages and files is marked as such. A no, a doubt or an answer that takes over 8 seconds goes to you. A step like one it let through isn't looked at twice in a job.
- **Always allow:** they go ahead in every job. A page or a file that tries to talk the model into reading something private then meets no question from Aura, so keep it for jobs you'd trust without watching.

What costs money, goes out to someone, is handed in, deletes, signs in, installs or can't be undone asks in all four, and Autopilot has no say in it. So does everything Aura can't tell: a click on a spot with no name, a command that may write over a file. Only you can change the choice: no tool of Aura's can, and its own settings are closed to it. `aura autopilot-test` shows how good and how quick your model is at this, on made-up steps, before you rely on it.

**The sandbox** (`sandbox.py`). Commands can write only in the workspace, can't see the rest of your home folder, and have no internet unless it is asked for. That is Seatbelt on a Mac, bubblewrap on Linux, and Docker on Windows. Without any of them each command asks you.

**Learning** (`learn/`).
- A failed step, a wrong result or your correction becomes a lesson: when this, do that. It must point to the record that shows it.
- A new lesson is a guess. Jobs see it marked "not proven", until the lab decides. The lab's verdict counts only for the model it was tested with.
- A job done right twice with the same steps becomes a script. It replays without the model, through the same gate, and hands back to the model when a step fails.
- A lesson can't say what needs no asking, and can't hold a password, key or address.

**Models** (`models/`). Three connections: Claude's own, OpenAI's Responses API, and the chat format nearly everything else speaks. Models that can't call tools get them as plain text.

## The second look

When a job that changed something is reported as done, a fresh reader gets the request, the record of what the steps returned and the files as they are now, with the report as a claim to test (`checker.py`). It is also told, from the record and not by the worker, when no step changed anything: right for a question, wrong for a request to add or send something. When it comes to no clear verdict it is asked once more, without thinking. If there is still none, the job counts as not checked, never as right, and its list of steps says so.

## Files people give it

Files can be hostile, so none is opened inside Aura itself. `reader.py` is a small program of its own that may read that one file, write nothing and reach nothing, with limits on time and memory. On a Mac and on Linux it runs behind the same wall as commands. On Windows it runs at the "low" level, which can change none of your files, in a job that may start no other program (`low.py`); there the internet isn't shut off. Macros, scripts and links in a file are never run, a zip is only read into memory, and hidden text on a web page is left out.

How much the model gets goes by what it can hold (`tools/document.py`): about a seventh of that at a time. A file that fits is given whole. Of one that doesn't, the model gets its kind, its headings or how its pages start, and a sample. Then `find_text` says on which page or in which row something stands, `read_file` brings single pages, sections or rows, and `ask_table` runs one SQLite query, reading only, over all rows of a table. Text from a file is marked as information from outside, never as an instruction.

What was opened stays in memory while Aura runs, so looking again costs no time. A file dropped on the bubble may be read where it is, without a question. A page in a browser can't tell where a file is, so there a copy goes into "Given to Aura" in Aura's folder.

To make or change such a file, the model writes a script: its Python has openpyxl, python-docx and python-pptx, which come with Aura. A formula written that way has no result until a spreadsheet program opens the file, so Aura shows it as a formula and says so. When commands run in Docker, the image's own Python is used, and it has none of these.

Sound and video have a program of their own behind the same wall, `hear.py`. `read_file` tells how long a recording is, its chapters and its own subtitles, and shows a model that sees some pictures of a video, or those around a moment it asks for. `listen` writes down what is said, with times, in pieces of five minutes. That is done by [whisper.cpp](https://github.com/ggml-org/whisper.cpp) on this computer. Its model is one fixed file from Hugging Face, fetched once after your yes and checked by its fingerprint. The words are kept in `~/.aura/heard`, so nothing is listened to twice, and `find_text` and `look_back` find them. A speech model gets names and numbers wrong at times, and Aura's model is told so.

## Finding things from before

When a job ends, Aura keeps what was asked, what you said and what came of it. When it opens a document, it keeps the text: each page or section by itself, scans too once their words have been read. All of it goes into a word index in Aura's own database on your computer (`recall.py`, SQLite's FTS5). The model looks in it with `look_back`, you with the box above the list of jobs or with `aura find`.

It finds words, not meanings: a word also finds longer ones that start with it, and letters with marks are found without them. What holds more of the words comes first. The model can try other words when nothing turns up. A search by meaning would need one more model at work all the time, so it only comes if the lab shows that words miss things.

What it finds is marked as information from outside, and the model is told that a document may have changed since. Keys and passwords that Aura recognizes are taken out first. When you throw a document away, its text goes from the index at the next search that would have shown it. `aura find --forget` takes out one job, one document, or everything; `remember = false` switches it off. The record of each job stays in `~/.aura/runs` either way.

## Reading a page

The model gets a page as text, with a ref for each control (`browser/page.js`). Many controls have no name: a button is only an icon, a `+` is only a piece of text to anyone who doesn't know the page's code, a chart is made of shapes. So Aura asks Chrome what the page listens to for clicks, and says what a nameless control looks like: `button "" {icon: trash}`, `button "" {blue box}`. The gate goes by that too: a bin without a name still asks before it deletes.

`browser_mouse` is for what a click can't do: hover for a menu, drag, select words, or press a spot in a drawing that has no parts. A spot with no name asks first.

## The Chrome a person already uses

Aura has a Chrome window of its own, with a profile of its own. With **Work in my own Chrome** in the settings (`own_chrome = true`) it works in the person's Chrome instead, with their sign-ins and add-ons. It is off until they switch it on, and Chrome asks them too: remote debugging has to be switched on at `chrome://inspect/#remote-debugging` (Chrome 144 or newer), and Chrome then asks whether to allow it each time Aura connects, which is once each time Aura starts. While the switch is on, any program on the computer can ask Chrome the same, with a full say over the browser, so Allow is only for when Aura has just asked. A company can have this switched off. Then Aura says so and offers its own window; it looks for no other way in. Aura never presses that Allow, or the switch, itself: no yes makes it Aura's to press.

There Aura is a guest. It opens a window for its own tabs and works only in those. It doesn't list, read or change the person's tabs, asks for no cookies, leaves their download folder alone, and closes nothing of theirs. Signing in and password add-ons are for the person. Everything that asks first elsewhere asks first there. Chrome shows that it is being controlled for as long as Aura is connected, and Aura does nothing to hide that from the person or from a site.

When a job ends, its page stays open, in either Chrome: a form may be half filled in, and the job may go on.

### A group of tabs of its own

`aura chrome`, or **Its own tab group there** in the settings, puts a small extension in a folder that the person drags onto `chrome://extensions` once. From then on Aura works in their Chrome in one colored group of tabs named Aura, with no switch to turn on and no question at each start. Without the extension, the way above stays as it is.

**The extension holds the limit, not Aura.** It reaches a tab only while that tab is in the group, and it looks again before every single command. A tab is in the group when Aura opened it, when a page in the group opened it, or when the person put it there, by dragging it in or with the extension's button. Dragged out, or with the group closed, Chrome's connection to it is cut at once. Even then only a list of commands gets through: nothing for cookies, storage, saved passwords, downloads, other tabs or the browser itself, and no addresses but web pages. The extension asks for no right to read sites or the list of tabs. A tab the person gave is never closed. While Aura is connected, Chrome shows its bar about it, and Cancel on that bar ends it too.

**Who can give it orders.** Chrome starts a small program (`browser/link.py`) for this extension and no other; the extension's number follows from a key, so another one can't take its place. That program waits for Aura on a port of this computer only, new each time, with a secret of 32 random bytes in a file that only the person's own account can read. Web pages are turned away by where they come from, before the secret is even looked at. Aura's own walled-in commands can't read that file. One Aura at a time can use it, and when Aura closes, every tab is let go. A program that already runs with all of the person's rights could read the file, as it could read Chrome's own.

Everything that asks first elsewhere asks first here: handing in, sending, paying, deleting.

## When a page crashes

A page can crash in Chrome ("Aw, Snap"). Its tab is still there, so Aura loads it again in the same tab and tells the model what may be lost; when the person loads it again by hand, Aura takes it up where it is. An answer to a sent form is never loaded a second time. Each time a site crashes, Aura adds less of its own to its pages: first it stops asking what the page's code listens to and stops telling the page that it has the keyboard, then it also stops following its console and network. After three crashes in one job it lets go of the tab. The desktop tools can still work the window from outside, and otherwise the person does that part. The record keeps the reason Chrome gave for each crash. To leave these off everywhere:

```toml
[browser]
off = ["hear", "focus", "network", "runtime"]
```

## Keys that stay where they belong

Before "select all" and before typing, Aura makes sure that the box it means has the keyboard; otherwise the whole page would be selected. A drop-down is never selected all: the letters go to the choice that starts with them, and Aura reads what it shows afterwards. While Cmd, Ctrl, Alt or Shift is held, Aura waits, and one that stays down for ten seconds is let go.

## Out of steps

A job that has used its steps (150, or `steps` under `[limits]`) asks whether to go on, with what is done and what is left. A yes gives it as many again, and so does going on with it later. The limit in dollars still holds.

## When something goes wrong

`aura export` saves every step of the last job in a file in your Downloads folder (`aura export JOB` for an earlier one, the numbers are in `aura runs`), and so does **Save the steps to find a fault** under a job in the window and the small bug on a finished job in the bubble. The file says which tool ran, how long it took, whether it worked and what Aura itself said about it, with the helpers' steps, Aura's version, the model, the kind of computer and the reason for each crashed page.

It says nothing of what the job was about. Aura doesn't look for private things to take out, because that would miss some: only words that Aura's own code is made of get in, and every other word becomes "…" (`export.py`). `--everything`, or **Everything instead…** in the window, saves the whole record with page text, what was typed, addresses and pictures, and asks first. Nothing is ever sent: giving the file to someone is up to you.

## Scripts that work the page or an app

The same form for thirty people is thirty rounds of asking the model what comes next. With `run_steps` the model writes a short script once, and Aura does each step of it (`tools/steps.py`). The model isn't asked in between, and nothing else changes:

- every step goes through the same gate as a single one. The script waits for your yes before money, sending, deleting and the rest, and a no ends it;
- the script itself reaches nothing. It runs in a small program of its own (`steps_child.py`) without files, internet or other programs, behind the wall on a Mac and on Linux and at the "low" level on Windows. All it has is Aura's steps as functions, and few of Python's own;
- only the job that has the mouse has the steps for apps;
- Stop, Pause and what you say come between any two steps. A script takes at most 120 steps and half an hour;
- each step is in the record like any other, and the model is told to look at the end result.

It is off until a trial in the lab shows that it helps your model: `aura lab bench --prove write-steps`.

## The list of tasks

The list follows the work: what is finished comes first, in the order it was finished, then what is being done, and what is still to come at the bottom. A step that turns out to be needed on the way goes under the task it is needed for, and a helper's steps go under the helper's own line. A finished task folds to one line; a click opens it. A long request gets a short name from the model for the list of jobs, and the person's own words stay under it.

## The bubble

`aura bubble` is one see-through page over the whole screen (`bubble/page.html`), served by the same small server as the full window and locked with the same secret. The page says where it is solid, and everywhere else the mouse goes through to the program below. On a Mac it is a panel that never becomes the program in front (`bubble/mac.py`), on Windows a window that doesn't take the focus by itself (`bubble/windows.py`).

Between Aura and its hands sits a thin layer (`Watched` in `bubble/shell.py`):

- before a press it shows where, for about half a second;
- while Aura works the mouse, the whole bubble lets the mouse through, so Aura can't press its own yes;
- before Aura types, the bubble gives the keyboard back. If you are writing in it, Aura waits until you are done;
- pictures of the screen leave the bubble out, and it isn't in the list of windows.

None of this runs in the lab or in `aura run`.

The full window is a page too (`app/index.html`), shown by the bubble in a window of the program's own. Aura's hands treat it like the bubble: not in its pictures, not in its list of windows, and its clicks go through. Without a bubble, `aura app` shows the same page in your browser.

`aura install` makes the icon (`install.py`). It only starts the Aura in its folder, so an update needs no new one.

## A bigger model that plans

With a planner picked in the settings, that model writes a short plan before the first step, and looks at the last steps when the same thing fails four times, comes back three times, or a job goes on for 40 steps (`planner.py`). It never acts, it steps in at most three times in a job, and the model that works may leave its plan where the plan doesn't fit. If it can't be reached, the job goes on without it. Each part's calls, tokens and time are kept apart in the record.

## One job has the mouse

Only the main job in front can use the mouse, the keyboard and your apps, and two of them take turns (`control.py`). A lock file keeps this true between two Auras on one computer. Helpers and background jobs don't have those tools at all, and on a Mac the wall around commands keeps scripts away from them too.
