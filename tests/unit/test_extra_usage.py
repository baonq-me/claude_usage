"""Extra-usage spend and currency units.

Checks: `usage.extra_usage`: minor to major units (USD cents, JPY 0 and KWD 3 decimals),
currency case and USD fallback, disabled, null or zero limit, computed percentage, negative
and bool values ignored, missing or non-dict `extra_usage`.
"""
import pytest

from claude_usage import usage


def _x(**fields):
    base = {"is_enabled": True, "monthly_limit": 5000, "used_credits": 1240, "utilization": 24.8, "currency": "USD"}
    base.update(fields)
    return {"five_hour": {"utilization": 1}, "extra_usage": base}


def test_usd_cents_to_dollars():
    assert usage.extra_usage(_x()) == {"enabled": True, "used": 12.4, "limit": 50.0, "pct": 24.8, "currency": "USD"}


def test_jpy_has_no_decimals():
    e = usage.extra_usage(_x(currency="JPY", monthly_limit=10000, used_credits=2500, utilization=None))
    assert (e["used"], e["limit"], e["currency"]) == (2500.0, 10000.0, "JPY")
    assert e["pct"] == pytest.approx(25.0)


def test_kwd_has_three_decimals():
    e = usage.extra_usage(_x(currency="KWD", monthly_limit=15000, used_credits=1234))
    assert e["used"] == pytest.approx(1.234) and e["limit"] == pytest.approx(15.0)


@pytest.mark.parametrize("code, decimals", [("JPY", 0), ("KRW", 0), ("VND", 0), ("CLP", 0), ("ISK", 0), ("HUF", 2),
                                            ("BHD", 3), ("KWD", 3), ("JOD", 3), ("OMR", 3), ("TND", 3)])
def test_currency_decimals_table(code, decimals):
    assert usage.CURRENCY_DECIMALS[code] == decimals


def test_lower_case_currency():
    e = usage.extra_usage(_x(currency="eur"))
    assert e["currency"] == "EUR" and e["used"] == 12.4
    assert usage.extra_usage(_x(currency="vnd", used_credits=50000))["used"] == 50000.0


@pytest.mark.parametrize("currency", [None, "", "US", "USDT", "U$D", 840, True, "ÉUR", "  "])
def test_missing_or_invalid_currency_is_usd(currency):
    e = usage.extra_usage(_x(currency=currency))
    assert e["currency"] == "USD" and e["used"] == 12.4


def test_missing_currency_key_is_usd():
    raw = {"extra_usage": {"is_enabled": True, "monthly_limit": 100, "used_credits": 50}}
    assert usage.extra_usage(raw) == {"enabled": True, "used": 0.5, "limit": 1.0, "pct": 50.0, "currency": "USD"}


@pytest.mark.parametrize("flag", [False, None, "true", 1, "yes"])
def test_disabled_unless_true(flag):
    assert usage.extra_usage(_x(is_enabled=flag))["enabled"] is False


def test_disabled_with_nulls():
    raw = {"extra_usage": {"is_enabled": False, "monthly_limit": None, "used_credits": None,
                           "utilization": None, "currency": None}}
    assert usage.extra_usage(raw) == {"enabled": False, "used": None, "limit": None, "pct": None, "currency": "USD"}


def test_null_limit():
    e = usage.extra_usage(_x(monthly_limit=None, utilization=None))
    assert (e["used"], e["limit"], e["pct"]) == (12.4, None, None)


def test_utilization_missing_is_computed():
    e = usage.extra_usage(_x(utilization=None))
    assert e["pct"] == pytest.approx(24.8)
    raw = {"extra_usage": {"is_enabled": True, "monthly_limit": 5000, "used_credits": 1240}}
    assert usage.extra_usage(raw)["pct"] == pytest.approx(24.8)


def test_utilization_reported_wins():
    assert usage.extra_usage(_x(utilization=30))["pct"] == 30.0
    assert usage.extra_usage(_x(utilization=0))["pct"] == 0.0


def test_limit_zero():
    e = usage.extra_usage(_x(monthly_limit=0, utilization=None))
    assert (e["limit"], e["pct"]) == (0.0, None)


@pytest.mark.parametrize("bad", [-1, -0.5, True, False, "1240", [1], {"v": 1}])
def test_negative_or_bool_values_are_none(bad):
    e = usage.extra_usage(_x(used_credits=bad, monthly_limit=bad, utilization=bad))
    assert (e["used"], e["limit"], e["pct"]) == (None, None, None)


def test_negative_utilization_falls_back_to_computed():
    assert usage.extra_usage(_x(utilization=-5))["pct"] == pytest.approx(24.8)


@pytest.mark.parametrize("raw", [{}, {"extra_usage": None}, {"extra_usage": []}, {"extra_usage": "on"},
                                 {"extra_usage": True}, None, [], "x"])
def test_absent_or_not_dict_is_none(raw):
    assert usage.extra_usage(raw) is None


def test_empty_dict_is_disabled():
    assert usage.extra_usage({"extra_usage": {}}) == {"enabled": False, "used": None, "limit": None, "pct": None,
                                                      "currency": "USD"}
