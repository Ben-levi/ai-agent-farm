"""Scripted stand-in for a model, for testing the runner, referee and kill switch without spending anything.

Spec  mock:<turns>:<delay_seconds>:<solves>   e.g. mock:3:0.5:1  works 3 turns, 0.5s per turn, then solves.
It 'solves' by calling the puzzle's reference solver on the host, so it needs attach(puzzle, workspace).
Its commands are harmless echoes. Options are accepted and ignored.
"""
import time


class Mock:
    name = "mock"

    def __init__(self, spec="3:0.2:1", options=None):
        parts = (spec or "3:0.2:1").split(":")
        self.turns = int(parts[0])
        self.delay = float(parts[1]) if len(parts) > 1 else 0.2
        self.solves = (parts[2] != "0") if len(parts) > 2 else True
        self.model = f"mock-{spec or '3:0.2:1'}"
        self.options = dict(options or {})
        self._n = 0
        self._puzzle = self._ws = None

    def attach(self, puzzle, workspace):
        self._puzzle, self._ws = puzzle, workspace

    def build(self, system, messages, tools):
        return {"system": system, "messages": messages, "tools": tools}

    def chat(self, system, messages, tools):
        time.sleep(self.delay)
        self._n += 1
        usage = {"in": 400 + 50 * self._n, "out": 40}
        base = {"native": None, "stop_reason": "mock", "usage": usage, "latency": self.delay,
                "quirks": [], "raw": {"mock": True, "turn": self._n},
                "thinking": f"(scripted) step {self._n} of {self.turns}"}
        if self._n < self.turns:
            call = {"id": f"m{self._n}", "name": "bash", "input": {"command": f"echo step {self._n}"}}
            return {**base, "text": f"working, step {self._n}", "tool_calls": [call]}
        if self.solves and self._puzzle is not None:
            self._puzzle.solve(self._ws)
        return {**base, "text": "done" if self.solves else "gave up", "tool_calls": []}
