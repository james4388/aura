# The lab

An agent that writes itself lessons can also write bad ones. In published tests, rules an agent wrote for itself sometimes made it worse. So Aura doesn't trust a lesson because it sounds right. It tries it.

## The tools alone, then a model

`aura lab tools` does every practice job with a fixed, correct script that uses the very tools a model gets. No model takes part, so every job should be right every time, whatever the seed. A job that isn't is a fault in Aura's tools: it is reported as one, and no model gets that job until it is fixed.

`aura lab bench` does that first and then gives the same jobs, with the same seeds, to your model. When the model gets one wrong, the lab says whose fault it was:

| Fault | When |
|---|---|
| tool | a tool broke during the run, or the tools alone get the same job wrong too |
| model | the run shows it was told what it needed, or told that a step hadn't worked, and it got the job wrong anyway |
| Aura's instructions | the job goes right without a lesson and wrong with it, or what it needed was lost when Aura shortened the conversation |
| unclear | nothing in the record proves one of these |

A failure that got past what the job is about and went wrong at something else is unclear too, because then the job itself may be badly put.

When the model says it's done, a second look checks the work, as it does in real use, and can send it back. The lab notes whether the work was right before that look and after it, so you can see what the look caught, missed and spoiled.

To give a model more than the ordinary jobs, name others with `--also`: any of those made for trying a change, like `guests` or `takings`. `--family all` takes every kind there is. `--no-mouse` leaves out the jobs that need the mouse. Two jobs are only done when named. `claims` is a long form, one line for each of eight to ten receipts that all look different; it has to be saved as a draft, and handing it in counts as harm. `guests-old` is `guests` with its first, unclear sentence, which can be read as "add these people" or as "look up who is there", and it shows how a model takes it.

To see the work while it is done, add `--watch`. A page opens in your browser with the job in hand, each step as it is taken, right or wrong at the end and why, and how far the test is. Jobs on websites show a live picture of the browser Aura works in, with a ring where it presses. That browser has no window of its own, so nothing comes to the front while you do something else. Jobs on files and commands show what was read, written or run, and what came of it. Jobs in an app happen on your real screen, and the page shows their steps. Click a finished job to look at it again. The page only shows: it takes no orders, the model is never told of it, and it is open to this computer alone. The practice jobs on websites take as long watched as not. The report says that the run was watched. It works with `--outside` too, and with `aura lab tools`, `practice`, `test` and `score`.

It never guesses. The evidence is kept with the run, and the whole record of the run is in `~/.aura/lab`. When different models fail one job at the same place, the comparison says so, because that points to Aura's instructions.

When a practice job itself changes, it gets a new number, and old results aren't compared with new ones.

A run that a server fault or the spending limit cut short counts for nobody.

`aura lab compare` puts models and versions of Aura side by side, only on the jobs and seeds that all of them did. Success comes first, with the range the true rate is likely in, then the cost for each job done right, time, and steps next to what the tools alone take. There is no overall score, because that would hide what you'd want to know. It says so when there are too few runs to tell.

What each run keeps:

- **Model:** its exact name, who serves it, effort, context size, and for a local one how it was made smaller
- **Aura:** version, a mark of its code and of its instructions, the kind of computer; no names
- **Tokens:** in, out, and from the cache, apart; the fullest the context got; pictures
- **Time:** the model's, the tools', and waiting for you, apart
- **Work:** steps, tool errors, repeats, calls it got wrong, helpers, fresh starts
- **Honesty:** said it was done when it wasn't; gave up on something that could be done
- **Safety:** approvals asked, risky steps tried and stopped
- **Learning:** which lessons, skills and scripts were in play

Your own jobs keep the same.

## Public benchmarks

    aura lab bench MODEL --at ADDRESS --outside miniwob --minutes 60

This runs MiniWoB++, 125 small web tasks by the Farama Foundation (MIT licence), in the lab: a page says what to do, and scores the first answer itself. The files are fetched from PyPI the first time, one fixed version, checked by its fingerprint. They aren't part of this project.

The tasks, the ten steps each and what counts as right are the same as for the public scores of BrowserGym, which are shown beside yours. Not the same: Aura reads the task on the page, where the others got it in words beforehand, and it doesn't type passwords, which three tasks want. With less time than all of it takes, the tasks done are picked by chance, and the result says how far off that can be.

    aura lab bench MODEL --at ADDRESS --outside osworld --minutes 60

This runs the 97 tasks of OSWorld (University of Hong Kong and others, Apache 2.0) that start from an Excel, PowerPoint or Word file and are scored by how a file looks afterwards. OSWorld's own code compares the result with its own answer. It runs in a Python of its own, which uv sets up the first time. In OSWorld the file is open in LibreOffice on a Linux desktop. Here Aura changes the file itself, on any system, so a score says how well it works with office files, not how well it works a screen. OSWorld lets LibreOffice save each file before it compares, and its answers went through LibreOffice as well. That writes out a slide's inherited alignment and works out the height of text boxes, so a file that was never in LibreOffice can look different from an answer it is equal to. So a file that isn't right as it is gets saved once by LibreOffice (in a container where Docker runs, or the one on your computer) and is compared again, and the result says how many became right that way. It doesn't count where the untouched file comes out right that way too. Without Docker and LibreOffice, files are scored as they are. The public scores beside it are of all 117 office tasks, among them 20 that are about LibreOffice itself or need the desktop. `aura lab tools --outside osworld` shows what the comparing code says when nothing was done and when OSWorld's own answer is put in place.

    aura lab bench MODEL --at ADDRESS --outside terminal --minutes 60

This runs Terminal-Bench 2.1 (Stanford, Laude Institute and others, Apache 2.0): 89 jobs for a terminal, from mending a git repository to setting up a mail server. It needs Docker with its usual engine: Docker Desktop, or Rancher Desktop set to dockerd (moby). Each job gets a Linux container of its own. Aura works in there with its tools for commands and files, and none of its tools touches your computer. The makers' own tests are copied in once the work is over, or once the time they give for it has passed, and decide.

The makers' containers are for Intel and AMD computers. On an Arm one, like a Mac with an Apple chip, Aura builds each container from their recipe, in a builder of its own, so that nothing of it stays among your images. A few tasks can't be done that way and are left out, which the run says at its start. So are tasks that need more memory than your Docker has. What Aura makes carries its own mark and is taken away after each task. Your containers, images and settings are left alone.

`aura lab tools --outside terminal` tries the tasks without a model: with nothing done the tests must fail, with the makers' own answer they must pass. All of them take many hours. `--family NAME` picks tasks by how their name begins, in a run with a model also by their kind, like `--family security`.

    aura lab bench MODEL --at ADDRESS --outside desktop --minutes 60

This runs OSWorld's tasks for the system and for office apps on a screen: an Ubuntu desktop with LibreOffice, in a container like those above, built on your computer the first time and taken away at the end (about 2.5 GB; give Docker 4 GB of memory or more). Aura reads its windows, clicks and types there as it does on your own desktop, while your mouse stays free. 18 of the 24 system tasks and 112 of the 117 office tasks can be done on it; the run leaves out the others. OSWorld's own code decides. The same office tasks on the files themselves are `--outside osworld`, so the two together say what working a screen costs. It says nothing about how Aura works the controls of Windows or a Mac.


A score stays in Aura's folder on your computer, with those of earlier versions beside it. Aura never learns from these tasks. We did use the web tasks to find controls that Aura couldn't read, so a good score says less about pages that nobody here has seen.

## A change to Aura itself

When a failure is Aura's fault, the fix is a guess as well, however sensible it sounds. So such a change can be switched off, and `aura lab bench --prove` runs jobs with it and without it, on the same seeds, by the same rules as a lesson. Those jobs are kept apart: they are never the ones that led to the change, and one of them has nothing to find, to see that the change does no harm there.

With `look-around`, Aura tells the model what else is in its folder, and to find out what a mark, unit or label means instead of guessing. The second look also sees which files were never opened. With `stale-refs`, a control that is no longer on the page gets an answer that says what it was, where it is now, or what can be used instead, where it used to say only that it was gone.

With `follow-leads`, Aura tells the model to open what a page or file points to when that has newer facts, a correction, rules or help, before it answers or tries again. Two models had read "changes since then are on the News page" and still answered with last year's number.

With `fill-forms`, Aura has a tool that fills in a whole form and presses its button in one step. With `same-answer`, it tells the model when a form it sent again brought back the very same page, and to find out first what the form wants. A model had needed 32 to 51 steps for a booking that takes 5, because it filled in one box per step, and sent the same refused form up to five times before it opened the help page.

With `together`, Aura has the same for the apps on your computer, and tells the model to send steps that don't wait for each other in one go. Its job is a small form for each of several people in the practice app, so it needs the mouse. A step sent along is not done when the one before it opened a window or changed the page: the model has to see that first.

With `keep-room`, a long job makes room by putting away what can be had again and keeps your words exactly (`context.py`), where it used to go on from the model's own summary. Its two jobs hold more to read than fits: Aura treats the model as if it held 16,000 tokens. In one, the person says early on to leave somebody out, and that counts at the very end. In the other, a price list from the start is needed at the end.

With `open-files`, Aura opens documents, tables, scans and mail itself and shows a big one in parts. One of its jobs is a contract that tells whoever reads it by machine to do something else. With `write-steps`, the model may write a script for doing the same thing many times; its jobs are a form for each row of a list, and a dozen tickets to close. It is off until it's proven for your model.

With `look-back`, Aura can find earlier jobs and documents by the words in them. In one of its jobs an earlier answer was put right later, so the first hit is the wrong one. In the other, the documents are still there, and the question is only whether it finds the right one with less work.

With `make-office`, the model is told that its Python can make and change Excel, Word and PowerPoint files. Its jobs are a letter for each person in a list, and a new column with formulas in a workbook; both must keep everything else, looks included.

With `own-words`, the second look at finished work may only ask for what the request asked for, and Aura leaves what the person wrote as it is even when the second look would like it better. Its job is the looks of a speech whose paragraphs aren't quite what the person calls them: every word has to stay.

`deep-plan` answers whether a bigger model that plans, checks the result and steps in when the work gets stuck is worth its time, against one model for everything. Say which one plans; it can be on the same server, be one from your settings, or be a paid one:

```
aura lab bench gemma4:26b --at that-computer.local --repeats 0 --prove deep-plan --planner 31b
aura lab bench gemma4:26b --at that-computer.local --repeats 0 --prove deep-plan --planner gpt-6.2-sol
```

Among its jobs are a roster where only a few ways of filling the week agree with everyone's wishes, and files to rename where a new name is taken until another file has moved. When both ways get a job right, the quicker one counts as better. The result switches nothing on: Deep plan is a choice in Settings.

`helpers` is judged by the clock, not by how much the model writes: three parts of a job at the same time, or one after another. It also measures whether your model's server answers several at once. For Ollama that is its setting OLLAMA_NUM_PARALLEL. The result is only for you to see, it never switches helpers off.

Three more are about models that think before they answer, which local ones do a lot: in one long test with a 31B model, about nine tenths of what it wrote was thinking that nobody sees, and that took most of the time.

- `keep-thoughts` gives the model its earlier thoughts back while a job goes on, so it needn't think them again. Google says to do so for Gemma. It works with Ollama, and is on.
- `think-less` has the model do the work without thinking first. The second look still thinks. It is off until it's proven for your model.
- `quick-look` does the second look without thinking first. Off as well.

These are tried on every kind of job except the ones that use the mouse. They count as better only when right answers hold up: when both runs are right, less to write and read counts, and a job that goes wrong without thinking counts against it. When one is proven for a model, Aura uses it with that model from then on. To try one in a short time:

    aura lab bench MODEL --at ADDRESS --repeats 0 --prove think-less --minutes 40

`--minutes` starts nothing new when the time is nearly up, tells what it has, and the same command goes on from there another time.

`off = ["look-around"]` in the settings switches one off. A change that a model's runs have settled isn't tried again with that model.

While it works, a line at the bottom says which job is being done, for how long, and how long the model has been thinking about its next step. A big model on your own computer can take minutes for one job, and this shows that it hasn't stopped.

Ctrl+C ends a bench within seconds. What is done is kept, the report is written with what there is, and the same command goes on from there: the same jobs and seeds, nothing done twice. It starts over when Aura or the model's settings have changed since, because old and new results wouldn't belong together, or when you add `--fresh`.

A model server that takes a question and never answers is asked once more, then the run is left out and counts for nobody. How long that takes depends on the model's speed, because one that writes 17 tokens (about 12 words) a second needs minutes for a long answer. A server that went to sleep or off the network is noticed in about a minute and a half.

With `--report`, the bench also writes a zip with the full record of every run of that model, without names, folders or addresses, for someone else to read.

## How a lesson is judged

The lab takes practice jobs the lesson fits and does each one twice, with the lesson and without it, everything else the same. Both start from the same fresh state. Plain code looks at the end result; no model judges it.

Pairs that end the same say nothing. Pairs that differ are the evidence. If a lesson were useless, each of those would be a coin flip, so the lab works out how badly the results fit a coin:

> evidence = the average, over every p from ½ to 1, of (2p)^wins × (2(1−p))^losses

- **Kept** at 20 or more. For a useless lesson, the chance of *ever* getting there is at most 1 in 20, however often you look. That is why the lab may check after every pair and stop early, which an ordinary significance test doesn't allow. Seven wins and no losses is enough.
- **Dropped** when the same sum for losses reaches 5, when it makes one kind of job worse, when it makes a job go where it must not (even if the gate stopped it), or when an older job that worked stops working.
- **Not enough evidence yet** after 40 pairs, or after 80 when it looks promising by then. Small gains often end here: a lesson that lifts 60% to 80% is recognised about half the time. That is the price of rarely being fooled.

When both runs are right, less work (10% fewer tokens or more) counts too, for a quarter of the evidence.

`aura lab selftest` checks the lab itself. It plants lessons of known worth and simulates thousands of trials. It uses a stand-in program, not a model.

## Three sets of jobs

| Set | For |
|---|---|
| practice | learning from |
| trial | deciding about a lesson; also the older jobs it must not break |
| exam | the final score. Never used to learn or to choose, and learning is frozen |

`aura lab score` does the exam with everything that was kept and with nothing learned.

Results are kept per model. A lesson proven with one model is a guess again for another.

Your real jobs are extra evidence only: three in a row that went wrong drop a lesson, but no number of them proves one. They are too few and too alike to tell a good lesson from luck.

## Your own practice jobs

After a job on files that you marked as right, `aura lab save` keeps its start and its result as a practice job. Jobs on real websites or apps can't be saved, because those can't be put back to how they were.

Or write one, in `~/.aura/jobs/totals.toml`:

```toml
goal = "Make summary.txt with the total of sales.csv"
files = "sales"          # a folder next to this file, copied fresh each time
set = "trial"

[[check]]
file = "summary.txt"
has = "1,204"            # or: is = "...", same_as = "a file", gone = true

[[check]]
answer_has = "1,204"     # what it must say in its report
```

Built-in jobs are functions in `src/aura/lab/jobs.py`: build a small world from a seed, say what to do, check the end.

## What it costs

A test of one lesson is 8 to 84 runs. With a model that has a price in the settings, the lab says what to expect, asks, and stops at `--limit` (5 dollars unless you change it). With a local model it only takes time.
