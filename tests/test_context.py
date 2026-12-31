"""Room for long jobs: what is put away, what never is, and that the person's words survive any number of new conversations."""

from helpers import FakeModel, call, last_results

from aura.context import Room, persons_words, put_away
from aura.gate import Decision
from aura.models import Call, Image, ModelError, Reply, Result, Turn, Usage


def fill(folder, n, size=6000):
    for k in range(n):
        (folder / f"f{k}.txt").write_text(f"file {k}\n" + f"line of file {k} line of file {k}\n" * (size // 30))


def all_text(turns):
    return "\n".join(t.text + "\n".join(r.text for r in t.results) for t in turns)


def test_old_results_go_first_and_the_newest_stay(make):
    a = make(models={"main": FakeModel(*[call("read_file", path=f"f{k}.txt") for k in range(12)], "done", context=16_000)})
    fill(a.cfg.workspace, 12)
    o = a.do("read them all")
    assert o.answer == "done"
    rows = a.runs[o.run].trace.rows()
    room = [r for r in rows if r["kind"] == "room"]
    assert room and all(r["after"] < r["before"] and r["after"] <= 0.6 * r["holds"] for r in room) and not [r for r in rows if r["kind"] == "fresh_start"]
    last = a.model().seen[-1]
    assert "line of file 11 line of file 11" in all_text(last) and "line of file 0 line" not in all_text(last) and "read_file it again" in all_text(last)
    assert last[0].text.startswith("read them all") and len(last) == 25                  # every step is still there
    # in batches: between two of them the start of the conversation doesn't change, so a paid model reads it from its cache
    changed = sum(1 for x, y in zip(a.model().seen, a.model().seen[1:]) if [t.results for t in y[:len(x)]] != [t.results for t in x])
    assert changed == len(room) <= 4
    assert "line of file 0 line" in all_text(a.runs[o.run].trace.turns())               # the record keeps everything


def test_long_output_goes_to_a_file_it_can_read_back(make):
    def back(turns):
        said = all_text(turns)
        path = said.split("characters, is in ")[1].split(": use read_file")[0]
        return call("find_text", pattern="needle", path=path)
    n = "for i in range(900): print('needle here' if i == 150 else f'row {i} of the long table')"
    a = make(models={"main": FakeModel(*[call("run_python", code=n + f"  # {k}") for k in range(8)], back, lambda t: last_results(t)[0].text, context=16_000)}, sandbox="none")
    o = a.do("x")
    assert "needle here" in o.answer, o.answer


def test_the_persons_words_survive_any_number_of_new_conversations(make, person):
    person.answer = lambda c: Decision("a.txt" in c.summary, "" if "a.txt" in c.summary else "keep that one")
    person.says = "Lisbon, never Porto"
    big = "y" * 9000

    def step(turns):
        step.n += 1
        if "This conversation is getting long" in turns[-1].text:
            return f"HAND-OVER {step.n}"
        plan = {1: call("ask_person", question="Which city?"), 2: call("delete_file", path="a.txt"), 3: call("delete_file", path="b.txt")}
        if step.n in plan:
            return plan[step.n]
        if step.n == 4:
            run.say("Only touch files from May. \"Exactly\" those.")
        return call("list_files", match=f"*{step.n}*", path=".") if step.n < 60 and len(starts()) < 3 else "done"
    step.n = 0
    a = make(models={"main": FakeModel(*[step] * 80, context=5000)})
    for f in ("a.txt", "b.txt"):
        (a.cfg.workspace / f).write_text(big)
    run = a.new_run("Tidy up " + "word " * 1500)                                         # so long that putting away can't be enough
    starts = lambda: [r for r in run.trace.rows() if r["kind"] == "fresh_start"]         # noqa: E731
    o = run.execute()
    assert o.answer == "done" and len(starts()) >= 3
    first = a.model().seen[-1][0].text
    assert first.count("Tidy up word") == 1 and first.count("Your own hand-over") == 1      # the job, not a hand-over inside a hand-over
    assert "Only touch files from May. \"Exactly\" those." in first and "Lisbon, never Porto" in first and "Which city?" in first
    assert "Yes to this one step: delete_file" in first and "used up" in first and "NO to delete_file" in first and "keep that one" in first


def test_a_yes_never_covers_another_step(make):
    said = persons_words([{"kind": "tool", "tool": "delete_file", "args": {"path": "a"}, "approved_by": "you"}, {"kind": "tool", "tool": "move_file", "args": {}, "approved_by": "settings"}])
    assert said.count("Yes to this one step") == 1 and "covers nothing else" in said and "move_file" not in said


def test_a_server_that_says_too_long_or_cuts_off_silently(make):
    sizes = []

    class Small(FakeModel):
        """Holds 6,000 tokens, whatever its settings say."""
        silent = False

        def complete(self, system, turns, tools):
            n = 1000 + sum(len(t.text) + sum(len(r.text) for r in t.results) + sum(len(str(c.args)) for c in t.calls) for t in turns) // 4
            if n > 6000 and not self.silent:
                raise ModelError("too long", "too_long")
            r = super().complete(system, turns, tools)
            sizes.append(n)
            return Reply(r.text, r.calls, r.stop, usage=Usage(n if n <= 6000 else 4000, 5))
    for silent in (False, True):
        sizes.clear()
        m = Small(*[call("read_file", path=f"f{k}.txt") for k in range(14)], "done", context=100_000)
        m.silent = silent
        a = make(models={"main": m})
        fill(a.cfg.workspace, 14, 3600)
        o = a.do("read them all")
        run = a.runs[o.run]
        assert o.answer == "done" and 2000 <= run.room.limit <= 6000, (silent, o, run.room.limit)
        assert sum(1 for n in sizes if n > 6000) <= 2


def test_signed_thoughts_go_with_the_first_change(make):
    class Signs(FakeModel):
        def complete(self, system, turns, tools):
            r = super().complete(system, turns, tools)
            r.raw, r.raw_kind = [{"type": "thinking", "signature": "s"}], "claude"
            return r
    a = make(models={"main": Signs(*[call("read_file", path=f"f{k}.txt") for k in range(12)], "done", context=16_000)})
    fill(a.cfg.workspace, 12)
    a.do("read them all")
    before = None
    for turns in a.model().seen:
        changed = next((n for n, t in enumerate(turns) if any("put away" in r.text for r in t.results)), None)
        if changed is not None and changed != before:
            assert not [t for t in turns[changed:] if t.raw is not None][:-8]             # only thoughts from after the change are left
            before = changed
    assert before is not None


def test_pictures_and_pages(make):
    from aura.context import put_away
    from aura.models import Call, Result, Turn
    a = make()
    run = a.new_run("look")
    turns = [Turn("user", "look")]
    for k in range(6):
        turns += [Turn("model", "", calls=[Call(f"p{k}", "browser_click", {"ref": "e1"}), Call(f"s{k}", "browser_picture", {})]),
                  Turn("user", "", results=[Result(f"p{k}", f"Clicked {k}.\n<outside source=\"shop.example\">\n" + "row " * 500 + "\n</outside>"), Result(f"s{k}", "A picture.", images=[Image(b"x", "image/png")])])]
    room = Room(run)
    out, what = put_away(run, room, turns, 100)
    assert what["pictures"] == 5 and what["pages"] == 5                                     # so little room that only the very newest stays
    assert "Clicked 0." in out[2].results[0].text and "shop.example" in out[2].results[0].text and "row row" not in out[2].results[0].text and not out[2].results[1].images
    assert out[-1].results[1].images and "row row" in out[-1].results[0].text and turns[2].results[1].images


def test_what_it_made_of_a_result_stays_when_the_thought_goes(make):
    """In a real run the same letters were read five times: what it had found in them stood only in its thoughts."""
    a = make([])
    run = a.new_run("Add up the letters")
    run.model.context, run.model.max_output, run.model.keep_thoughts = 16_000, 4000, True
    turns = [Turn("user", "Add up the letters")]
    for n in range(9):
        turns += [Turn("model", "", calls=[Call(f"c{n}", "read_file", {"path": f"{n}.txt"})], raw={"reasoning": f"Letter {n - 1} says {n + 39}. Next one. " + "Hm. " * 300}),
                  Turn("user", results=[Result(f"c{n}", f"Dear friend, {n}. " * 260)])]
    room = Room(run)
    for _ in range(2):                                # a second time adds nothing twice
        turns, _ = put_away(run, room, turns, 4000)
    texts = [r.text for t in turns for r in t.results]
    assert "Letter 0 says 40" in texts[0] and "Letter 3 says 43" in texts[3] and "put away" in texts[3]
    assert all(t.count("Your thought when you saw it") <= 1 and len(t) < 700 for t in texts[:6]) and "Your thought" not in texts[-1]
    assert not any(t.raw for t in turns[:-6])


class Template(FakeModel):
    """Like Gemma's: sends thoughts back, and its template leaves them out from before the last message that isn't a tool's answer."""
    keep_thoughts = True

    def complete(self, system, turns, tools):
        r = super().complete(system, turns, tools)
        since = max((n for n, t in enumerate(turns) if t.role == "user" and (not t.results or any(x.images for x in t.results))), default=0)
        text = sum(len(t.text) + sum(len(x.text) for x in t.results) + sum(len(str(c.args)) for c in t.calls) for t in turns)
        n = 5000 + text // 4 + sum(len(t.raw["reasoning"]) for t in turns[since:] if isinstance(t.raw, dict)) // 4
        return Reply(r.text, r.calls, r.stop, usage=Usage(n, 5), raw={"reasoning": "Let me see. " * 200} if r.calls else None, raw_kind="chat")


def test_thoughts_a_server_leaves_out_arent_taken_for_a_small_model(make):
    """In a real test this made a model that holds 65,000 tokens look like one that holds 6,000, and the job started over 25 times."""
    m = Template(*[call("read_file", path=f"f{k}.txt") for k in range(8)], call("read_file", path="p.png"), *[call("read_file", path=f"f{k}.txt") for k in range(5)], "done", context=65_536)
    a = make(models={"main": m})
    fill(a.cfg.workspace, 8, 300)
    from PIL import Image as P
    P.new("RGB", (40, 40)).save(a.cfg.workspace / "p.png")
    o = a.do("look at them all")
    run = a.runs[o.run]
    kinds = [r for r in run.trace.rows() if r["kind"] in ("room", "fresh_start")]
    assert o.answer == "done" and run.room.limit == 0 and run.room.drops and len(kinds) == 1 and "drops_thoughts" in kinds[0], kinds
    assert abs(run.room.size(run.turns[:-1]) - run._last_input) < 0.35 * run._last_input


def test_a_wrong_guess_about_what_it_holds_is_taken_back(make):
    run = make().new_run("x")
    run.room.limit, run.room.fixed = 6000, 5000
    from aura.models import Turn
    run.room.learn([Turn("user", "x" * 9000)], 7200)
    assert run.room.limit == 0
    run.room.limit = 6000                             # once more, and it goes by what was shown
    run.room.learn([Turn("user", "x" * 9000)], 7200)
    assert 7200 <= run.room.limit <= 7600


def test_a_model_with_too_little_room_ends_with_the_reason(make):
    class Tiny(FakeModel):
        def complete(self, system, turns, tools):
            if len(turns) > 3:
                raise ModelError("too long", "too_long")
            return super().complete(system, turns, tools)
    a = make(models={"main": Tiny(*[call("add_tasks", titles=[f"Part {k}"]) for k in range(60)], context=100_000)})
    o = a.do("many things")
    assert o.status == "stuck" and "larger context" in o.answer and a.runs[o.run].steps < 30, o


def test_a_line_that_is_on_the_list_isnt_added_twice(make):
    from aura.tools.plain import add_tasks, set_task
    run = make().new_run("x")
    add_tasks(run, ["Read guests.csv", "Add the guests"])
    got = add_tasks(run, ["Add the guests.", "Check the list"])
    assert "was there already" in got and got.count("Add the guests") == 1 and "Added #" in got
    set_task(run, 1, "done")
    assert "Added #" in add_tasks(run, ["Read guests.csv"])             # what is done can be needed again
