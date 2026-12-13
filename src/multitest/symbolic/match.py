"""Incremental SMT checks and a lazy, per-object join of cold path events."""

from collections import defaultdict, deque
from dataclasses import dataclass
from time import perf_counter

from llvmlite import ir
import z3

from ..spec import Options, Program
from .model import Symbols
from .state import Accesses, Constraints, State

SMALL_INDICES = frozenset(map(str, range(-8, 9)))


class StopSearch(Exception):
    """The remaining search exceeds a resource budget."""


@dataclass(frozen=True)
class Read:
    guard: z3.BoolRef
    index: z3.ArithRef | None
    accesses: Accesses
    instruction: ir.Instruction


@dataclass(frozen=True)
class Exit:
    pc: Constraints
    memory: z3.ExprRef
    accesses: Accesses


class Matcher:
    def __init__(
        self, program: Program, symbols: Symbols, opts: Options, start: float, preferred=frozenset()
    ):
        self.program = program
        self.sy = symbols
        self.opts = opts
        self.deadline = start + opts.timeout_s
        self.solver = z3.Solver(ctx=symbols.ctx)
        self.solver.set(random_seed=opts.seed)
        self.reads = defaultdict(list)
        self.exits = defaultdict(list)
        self.jobs = deque()
        self.priority = deque()
        self.preferred = preferred
        self.inputs = None
        self.query = None
        self.current = None
        self.stats = dict(
            strategy=opts.strategy,
            seed=opts.seed,
            z3_version=z3.get_version_string(),
            states=0,
            pairs=0,
            solver_calls=0,
            solver_unknown=0,
            unsat=0,
            longest_path=0,
            max_depth=1,
            max_loop_iterations=0,
            pending_pairs=0,
            read_events=0,
            exit_events=0,
            normal_returns=0,
            cutoffs={},
            cutoff_locations={},
        )

    def cutoff(self, reason, inst=None):
        counts = self.stats["cutoffs"]
        counts[reason] = counts.get(reason, 0) + 1
        if inst in self.program.locations:
            self.stats["cutoff_locations"].setdefault(
                reason, self.program.locations[inst].as_dict()
            )

    def remaining_ms(self):
        # The Z3 timeout parameter is a machine integer, not a mathematical Int.
        left = int(min(2**31 - 1, (self.deadline - perf_counter()) * 1000))
        if left <= 0:
            raise StopSearch("timeout_s")
        return left

    def check(self, constraints: Constraints, inst, candidate=False):
        """Use a solver scope per query, leaving no sibling constraints behind."""
        self.current = inst
        if self.opts.solver_timeout_ms <= 0:
            raise StopSearch("solver_timeout_ms")
        self.solver.push()
        try:
            self.solver.add(*constraints)
            self.solver.set(timeout=min(self.opts.solver_timeout_ms, self.remaining_ms()))
            self.stats["solver_calls"] += 1
            result = self.solver.check()
            if result == z3.unsat:
                self.stats["unsat"] += 1
            elif result == z3.unknown:
                self.stats["solver_unknown"] += 1
                self.stats["unknown_reason"] = self.solver.reason_unknown()
                self.cutoff("solver_unknown", inst)
            elif candidate:
                self.query = self.solver.to_smt2()
                return self.solver.model()
            return None if candidate else result
        finally:
            self.solver.pop()

    def candidate(self, constraints, first, second, inst):
        self.current = inst
        if self.stats["pairs"] >= self.opts.max_pairs:
            raise StopSearch("max_pairs")
        self.stats["pairs"] += 1
        if z3.is_false(constraints[-1]):
            return
        model = self.check(constraints, inst, candidate=True)
        if model is not None:
            inputs = [
                self.sy.extract(model, 1, first),
                self.sy.extract(model, 2, second, rename=self.opts.strategy == "paired"),
            ]
            self.remaining_ms()
            self.inputs = inputs

    @property
    def pending(self):
        return bool(self.priority or self.jobs)

    def _schedule(self, name, event, others, pos, end):
        read = event if isinstance(event, Read) else others[pos]
        small = (
            read.index is not None
            and z3.is_int_value(read.index)
            and read.index.as_string() in SMALL_INDICES
        )
        queue = self.priority if small or name in self.preferred else self.jobs
        queue.append((name, event, others, pos, end))

    def _join(self, name, event, counterparts):
        # Snapshot just the endpoint. A later event will schedule its own new pairs.
        if counterparts:
            self._schedule(name, event, counterparts, 0, len(counterparts))
            self.stats["pending_pairs"] += len(counterparts)

    def on_read(self, state: State, inst, name, index, written, value):
        if self.opts.strategy == "direct" and state.first_accesses is None:
            return
        unwritten = z3.simplify(z3.Not(written))
        if z3.is_false(unwritten):
            return
        self.stats["read_events"] += 1
        if self.opts.strategy == "direct":
            condition = z3.simplify(z3.And(unwritten, value != 0))
            self.candidate(state.pc + (condition,), state.first_accesses, state.accesses, inst)
            return
        # Every free symbol comes from a root parameter. Only the read side
        # of the join needs to move to namespace 2, even on a self-pair.
        read = Read(
            self.sy.second(z3.And(*state.pc, unwritten)),
            None if index is None else self.sy.second(index),
            state.accesses,
            inst,
        )
        self.reads[name].append(read)
        self._join(name, read, self.exits[name])

    def on_exit(self, state: State):
        for name in state.written:
            value = state.memory[name]
            if name not in self.program.arrays and z3.is_true(z3.simplify(value == 0)):
                continue
            event = Exit(state.pc, value, state.accesses)
            self.exits[name].append(event)
            self.stats["exit_events"] += 1
            self._join(name, event, self.reads[name])

    def match_one(self):
        # Reserve at least one in four turns for less promising candidates.
        prefer = self.priority and (not self.jobs or self.stats["pairs"] % 4 != 3)
        queue = self.priority if prefer else self.jobs
        name, event, others, pos, end = queue[0]
        read, exit_ = (event, others[pos]) if isinstance(event, Read) else (others[pos], event)
        self.current = read.instruction
        if self.stats["pairs"] >= self.opts.max_pairs:
            raise StopSearch("max_pairs")
        queue.popleft()
        if pos + 1 < end:
            self._schedule(name, event, others, pos + 1, end)
        self.stats["pending_pairs"] -= 1
        value = exit_.memory if read.index is None else exit_.memory[read.index]
        pc = exit_.pc + (read.guard, z3.simplify(value != 0))
        self.candidate(pc, exit_.accesses, read.accesses, read.instruction)
