"""Input namespaces and projection of infinite Z3 arrays to finite replay inputs."""

import z3

from ..numbers import decimal, parse_integer
from ..spec import Inputs, Program, Ranges
from .state import Accesses


class Symbols:
    def __init__(self, program: Program, ranges: Ranges):
        self.ctx = z3.Context()
        self.integer = z3.IntSort(self.ctx)
        self.zero = z3.IntVal(0, self.ctx)
        self.false = z3.BoolVal(False, self.ctx)
        self.empty = z3.K(self.integer, self.false)
        self.initial = {
            g.name: z3.K(self.integer, self.zero) if g.name in program.arrays else self.zero
            for g in program.globals
        }
        self.ranges = ranges
        self.limits = {
            name: tuple(z3.IntVal(decimal(v), self.ctx) for v in pair)
            for name, pair in ranges.items()
        }
        self.arrays = program.input_arrays
        self.args = []
        self.bounds = []
        for call in (1, 2):
            args, bounds = {}, []
            for param in program.solve.args:
                name = param.name
                sym = f"u{call}_{name}"
                if name in self.arrays:
                    args[name] = z3.Array(sym, self.integer, self.integer)
                else:
                    lo, hi = self.limits[name]
                    args[name] = var = z3.Int(sym, self.ctx)
                    bounds.extend((var >= lo, var <= hi))
            self.args.append(args)
            self.bounds.append(tuple(bounds))
        self.renaming = tuple((arg, self.args[1][name]) for name, arg in self.args[0].items())

    def second(self, expr):
        return z3.substitute(expr, *self.renaming) if self.renaming else expr

    def extract(self, model: z3.ModelRef, call: int, accesses: Accesses, rename=False) -> Inputs:
        """Constrain only observed selects and complete the rest with the lower bound."""

        def integer(expr, name):
            value = parse_integer(model.eval(expr, model_completion=True).as_string())
            lo, hi = self.ranges[name]
            if not lo <= value <= hi:
                raise ValueError(f"model value {value} outside bounds for {name}")
            return value

        args = self.args[call - 1]
        result = {}
        for name, arg in args.items():
            if name in self.arrays:
                result[name] = {"default": self.ranges[name][0], "values": {}}
            else:
                result[name] = integer(arg, name)
        for name, expr in accesses:
            index = self.second(expr) if rename else expr
            i = model.eval(index, model_completion=True).as_string()
            parse_integer(i)  # Reject an index beyond the per-value budget.
            value = integer(args[name][index], name)
            entries = result[name]["values"]
            if entries.setdefault(i, value) != value:
                raise ValueError(f"inconsistent values for {name}[{i}]")
        for name in self.arrays:
            array = result[name]
            array["values"] = {k: v for k, v in array["values"].items() if v != array["default"]}
        return result
