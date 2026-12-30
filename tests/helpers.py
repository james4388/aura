"""A model and a person that follow a script, for tests."""

from __future__ import annotations

import threading

from aura.gate import Decision
from aura.models import Call, ModelError, Reply, Usage


def call(name, **args):
    return (name, args)


class FakeModel:
    """Each step is text (a final answer), a call, a list of calls, a ModelError, or a function(turns) giving one of those."""

    def __init__(self, *steps, name="fake", context=200_000, vision=True):
        self.steps, self.name, self.context, self.vision = list(steps), name, context, vision
        self.seen, self.systems, self.n = [], [], 0
        self._lock = threading.Lock()

    def complete(self, system, turns, tools):
        with self._lock:
            self.seen.append(list(turns))
            self.systems.append(system)
            step = self.steps.pop(0) if self.steps else "done"
        if callable(step):
            step = step(turns)
        if isinstance(step, ModelError):
            raise step
        if isinstance(step, Reply):
            return step
        if isinstance(step, str):
            return Reply(step, usage=Usage(100, 10))
        calls = [step] if isinstance(step, tuple) else step
        out = []
        for name, args in calls:
            self.n += 1
            out.append(Call(f"c{self.n}", name, args))
        return Reply("", out, "tools", usage=Usage(100, 10))


class FakePerson:
    def __init__(self):
        self.cards, self.questions = [], []
        self.answer = Decision(True)
        self.says = "yes"

    def approve(self, a):
        self.cards.append(a)
        return self.answer(a) if callable(self.answer) else self.answer

    def ask(self, run, question, options):
        self.questions.append((question, options))
        return self.says(question) if callable(self.says) else self.says


def last_results(turns):
    return [r for t in turns[-1:] for r in t.results]
