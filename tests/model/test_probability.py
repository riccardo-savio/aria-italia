from itertools import pairwise

import pytest

from aria.model.probability import p_exceed


def test_p_exceed_monotonic_and_bounds():
    assert p_exceed(30, 40, 50, 40) == 0.5
    assert p_exceed(30, 40, 50, 1000) == 0.01
    assert p_exceed(30, 40, 50, -1000) == 0.99
    assert p_exceed(30, 40, 50, 30) == pytest.approx(0.9)
    assert p_exceed(30, 40, 50, 50) == pytest.approx(0.1)
    probs = [p_exceed(30, 40, 50, limit) for limit in range(0, 80, 2)]
    assert all(a >= b for a, b in pairwise(probs))
    assert all(0.01 <= p <= 0.99 for p in probs)


def test_p_exceed_extends_with_nearest_segment_slope():
    # below q10 the slope is that of (q10, q50): 0.4 / 10 per unit
    assert p_exceed(30, 40, 60, 28) == pytest.approx(1 - (0.1 - 0.04 * 2))
    # above q90 the slope is that of (q50, q90): 0.4 / 20 per unit
    assert p_exceed(30, 40, 60, 62) == pytest.approx(1 - (0.9 + 0.02 * 2))


def test_p_exceed_degenerate_quantiles():
    assert p_exceed(40, 40, 40, 10) == 0.99
    assert p_exceed(40, 40, 40, 90) == 0.01
