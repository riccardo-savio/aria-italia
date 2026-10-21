"""Exceedance probability from three predicted quantiles."""

import math

_PS = (0.1, 0.5, 0.9)


def _slope(x0: float, x1: float) -> float:
    return 0.4 / (x1 - x0) if x1 > x0 else math.inf


def p_exceed(q10: float, q50: float, q90: float, limit: float) -> float:
    """``1 - CDF(limit)`` for a piecewise-linear CDF through (q10, 0.1), (q50, 0.5),
    (q90, 0.9), extended beyond with the nearest segment's slope; clipped to [0.01, 0.99]."""
    xs = sorted((q10, q50, q90))
    if limit < xs[0]:
        cdf = _PS[0] - _slope(xs[0], xs[1]) * (xs[0] - limit)
    elif limit > xs[2]:
        cdf = _PS[2] + _slope(xs[1], xs[2]) * (limit - xs[2])
    elif limit <= xs[1]:
        cdf = (
            _PS[0] + (limit - xs[0]) * _slope(xs[0], xs[1]) if xs[1] > xs[0] else _PS[1]
        )
    else:
        cdf = _PS[1] + (limit - xs[1]) * _slope(xs[1], xs[2])
    return float(min(0.99, max(0.01, 1.0 - cdf)))
