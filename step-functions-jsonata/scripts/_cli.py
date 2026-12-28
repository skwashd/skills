"""Shared command-line parser for the validator and the deploy emitters.

argparse exits 2 on a usage error, but 2 already means something here: the
validator's "warnings only, every layer ran" and the emitters' "refused:
unresolved IAM". A caller that accepts 2 would then accept an invocation
that read no definition. Usage errors therefore exit 64 (EX_USAGE from
sysexits.h), both for argparse's own failures and for explicit ap.error()
calls. --help still exits 0.
"""
from __future__ import annotations

import argparse
import sys
from typing import NoReturn

EXIT_USAGE = 64


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")
