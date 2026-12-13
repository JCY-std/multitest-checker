"""Clang frontend for the restricted C dialect."""

from ..spec import Program
from .lower import Lowerer
from .validate import Validator
from .verify import verify


def compile_source(source: str, filename: str = "input.c") -> Program:
    unit = Validator(source, filename).unit()
    program = Lowerer(filename).lower(unit)
    verify(program)
    return program
