"""Bare-$ checks ignore string literals but still catch code."""
from __future__ import annotations

import pytest

from _jsonata_syntax import _blank_literals, check_expression

VALID = [
    "{% '$' & $string($states.input.price) %}",
    '{% "$" & $string($states.input.price) %}',
    '{% "US$ " & $string($states.input.price) %}',
    '{% "say \\"$\\"" & $states.input.name %}',
    "{% '$$' & $states.input.name %}",
    "{% '$eval(x)' %}",
    "{% $count($states.input.items) %}",
]
INVALID = [
    ("{% $ %}", "bare $"),
    ("{% $.foo %}", "bare $"),
    ("{% '$' & $ %}", "bare $"),
    ("{% $$ %}", "bare $$"),
    ("{% $eval('1') %}", "$eval"),
    ("{% 1 + %}", "syntax error"),
    ("{% 'unterminated %}", "syntax error"),
]


@pytest.mark.parametrize("expr", VALID)
def test_valid_literals_are_accepted(expr):
    assert check_expression(expr) == (True, None)


@pytest.mark.parametrize("expr,fragment", INVALID)
def test_forbidden_or_malformed_are_rejected(expr, fragment):
    ok, err = check_expression(expr)
    assert not ok
    assert fragment in err


@pytest.mark.parametrize("code,expected", [
    ("'it\\'s $' & $x", "          & $x"),
    ('"a\\"$" & $x', "       & $x"),
    ("`$odd name` & $x", " " * 11 + " & $x"),
    ("$x /* $ */", "$x        "),
    ("'unterminated $", "               "),
])
def test_blank_literals(code, expected):
    # Escapes and comments are checked on the scanner directly: jsonata-python
    # 0.7 itself rejects some of these forms (\' escapes, trailing comments).
    assert _blank_literals(code) == expected
