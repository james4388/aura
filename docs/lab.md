# The lab

An agent that writes itself lessons can also write bad ones. In published tests, rules an agent wrote for itself sometimes made it worse. So Aura doesn't trust a lesson because it sounds right. It tries it.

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
