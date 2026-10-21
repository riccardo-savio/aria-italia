from aria.limits import LIMITS, level


def test_limit_values_match_spec():
    assert (LIMITS["PM10"].value, LIMITS["PM10"].yearly_allowance) == (50, 35)
    assert (LIMITS["PM2.5"].value, LIMITS["PM2.5"].yearly_allowance) == (25, 18)
    assert (LIMITS["NO2"].value, LIMITS["NO2"].allowance_unit) == (200, "hours")
    assert (LIMITS["O3"].value, LIMITS["O3"].statistic) == (120, "daily_max_8h")
    assert "2030" in LIMITS["PM2.5"].label


def test_level_thresholds():
    assert level(40, 50) == "ok"
    assert level(40.01, 50) == "near"
    assert level(50, 50) == "near"
    assert level(50.1, 50) == "over"
