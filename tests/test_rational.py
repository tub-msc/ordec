# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

from ordec.core import R
from fractions import Fraction
import pytest

def test_str_to_rational():
    assert R("f'11223344/10657") == Fraction(11223344, 10657)
    assert R("f'1/2") == Fraction(1, 2)
    assert R("f'1000/1") == Fraction(1000, 1)
    assert R("0.125") == Fraction(1, 8)
    assert R("10000") == Fraction(10000, 1)
    assert R("2e9") == Fraction(2000000000, 1)
    assert R("3e-5") == Fraction(3, 100000)
    assert R("123k") == Fraction(123000, 1)
    assert R("72p") == Fraction(72, 1000000000000)
    with pytest.raises(ValueError):
        R("")

def test_rational_to_str():
    canonical_number_examples = [
        "f'1/3",
        "f'3125/823543",
        "123.",
        "123k",
        "123m",
        "11.",
        "10p",
        "999.12313123n",
        "3.5",
        "999.9",
        "999.999999999999999981129",
        "3.",
        "1.0001001231a",
        "51.3123e-42",
        "456.09112e30",
    ]

    for n in canonical_number_examples:
        assert str(R(n)) == n
        assert eval(repr(R(n))) == R(n)

def test_rational_compat_str():
    assert R("1.234").compat_str() == "1.234e0"
    assert R("12.34").compat_str() == "1.234e1"
    assert R("100k").compat_str() == "1.0e5"
    assert R("44.3322u").compat_str() == "4.43322e-5"
    assert R("f'1/2").compat_str() == "5.0e-1"
    assert R("f'2/3").compat_str() == "6.666667e-01"
    assert R("f'234/999").compat_str() == "2.342342e-01"
    assert R("1.1273178269318723641239485943457345e-60").compat_str() == "1.1273178269318723641239485943457345e-60"


def test_rational_op_types():
    assert type(R(1) + R(1)) == R
    assert type(R(1) - R(1)) == R
    assert type(R(1) * R(1)) == R
    assert type(R(1) / R(1)) == R
    assert type(R(1) // R(1)) == R
    assert type(R(1) % R(1)) == R
    assert type(R(1) ** 2) == R
    assert type(-R(1)) == R
    assert type(+R(1)) == R
    assert type(abs(R(-1))) == R
    # Reflected operators: int op Rational must stay Rational, not Fraction.
    assert type(2 + R(1)) == R
    assert type(2 - R(1)) == R
    assert type(2 * R(1)) == R
    assert type(2 / R(1)) == R
    assert type(2 // R(1)) == R
    assert type(2 % R(1)) == R
    assert type(2 ** R(1)) == R
    assert divmod(7, R(3)) == (R(2), R(1))
    assert all(type(x) == R for x in divmod(7, R(3)))
    # Non-rational results pass through instead of raising.
    assert 1j * R(3) == 3j


def test_float_to_rational():
    # Float conversion uses shortest decimal that round-trips
    assert R(1.2) == R("1.2")
    assert R(0.1) == R("0.1")
    assert R(2.4) == R("2.4")
    assert R(0.085) == R("0.085")
    assert R(0.25) == R("0.25")
    assert R(0.5) == R("0.5")
    assert R(0.625) == R("0.625")
    assert R(-1.2) == R("-1.2")
    assert R(0.0) == R("0.0")
    assert R(1e-9) == R("1e-9")
    assert R(1.5e6) == R("1.5e6")


def test_float_to_rational_rejects_nonfinite():
    import pytest
    with pytest.raises(ValueError):
        R(float("inf"))
    with pytest.raises(ValueError):
        R(float("-inf"))
    with pytest.raises(ValueError):
        R(float("nan"))


def test_exact_float():
    import pytest
    # exact_float preserves exact IEEE-754 binary representation
    assert R.exact_float(1.2) != R("1.2")
    assert R.exact_float(1.2) == R(5404319552844595, 4503599627370496)
    # Exactly representable floats are the same either way
    assert R.exact_float(0.5) == R("0.5")
    assert R.exact_float(0.25) == R("0.25")
    # Rejects non-float and non-finite
    with pytest.raises(TypeError):
        R.exact_float(1)
    with pytest.raises(ValueError):
        R.exact_float(float("inf"))
