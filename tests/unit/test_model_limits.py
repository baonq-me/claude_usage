"""Fable and other per-model weekly limits from limits[].

Checks: Fable and other per-model weekly rows from `limits[]`: added after the plan windows,
`percent_precise` preferred, epoch or ISO `resets_at`, malformed rows skipped, name matching
(case, start of name only), the `CLAUDE_MODEL_LIMITS` list, `*` and empty, duplicates.
"""
import pytest

from claude_usage import config, usage


def row(name="Fable", percent=40.0, resets_at="2026-12-12T02:00:00Z", kind="weekly_scoped", **extra):
    r = {"kind": kind, "group": "g", "percent": percent, "resets_at": resets_at, "severity": "ok",
         "is_active": True, "scope": {"model": {"display_name": name}}}
    r.update(extra)
    return r


PLAN = {"five_hour": {"utilization": 24.0, "resets_at": "2026-12-07T15:00:00Z"},
        "seven_day": {"utilization": 91.0, "resets_at": "2026-12-10T08:00:00Z"}}


@pytest.fixture(autouse=True)
def fable_only(monkeypatch):
    monkeypatch.setattr(config, "MODEL_LIMITS", ["Fable"])


def test_fable_row_added_after_plan_windows():
    s = usage.summarize({**PLAN, "limits": [row()]})
    assert list(s) == ["five_hour", "seven_day", "fable_7d"]
    assert s["fable_7d"] == {"used": 40.0, "left": 60.0, "resets_at": "2026-12-12T02:00:00Z",
                             "label": "Fable", "weekly": True}


def test_no_limits_field_means_no_row():
    assert list(usage.summarize(PLAN)) == ["five_hour", "seven_day"]


@pytest.mark.parametrize("limits", [None, [], {}, "x", 5])
def test_odd_limits_values_are_ignored(limits):
    assert list(usage.summarize({**PLAN, "limits": limits})) == ["five_hour", "seven_day"]


def test_percent_precise_preferred():
    assert usage.summarize({"limits": [row(percent=40, percent_precise=40.17)]})["fable_7d"]["used"] == 40.17


def test_percent_used_when_precise_missing_or_bad():
    assert usage.model_limits({"limits": [row(percent=33, percent_precise="n/a")]})["fable_7d"]["used"] == 33.0


def test_epoch_resets_at_becomes_iso():
    s = usage.model_limits({"limits": [row(resets_at=1797300000)]})
    assert s["fable_7d"]["resets_at"] == "2026-12-15T02:00:00Z"


@pytest.mark.parametrize("value", [None, "", True, [], {}])
def test_missing_or_odd_resets_at_is_none(value):
    assert usage.model_limits({"limits": [row(resets_at=value)]})["fable_7d"]["resets_at"] is None


def test_left_never_negative():
    assert usage.model_limits({"limits": [row(percent=120)]})["fable_7d"]["left"] == 0.0


@pytest.mark.parametrize("bad", [
    "junk", None, 7,
    {"kind": "weekly_scoped"},                                # no scope
    {"kind": "weekly_scoped", "percent": 5, "scope": "x"},   # scope not a dict
    {"kind": "weekly_scoped", "percent": 5, "scope": {"model": None}},
    {"kind": "weekly_scoped", "percent": 5, "scope": {"model": {"display_name": 42}}},
    {"kind": "weekly_scoped", "percent": 5, "scope": {"model": {"display_name": "  "}}},
    row(percent=None), row(percent="40"), row(percent=True),
    row(kind="five_hour"), row(kind=None),
])
def test_malformed_rows_are_skipped_not_fatal(bad):
    s = usage.summarize({**PLAN, "limits": [bad, row(name="Fable", percent=10)]})
    assert s["fable_7d"]["used"] == 10.0 and s["five_hour"]["used"] == 24.0


def test_other_models_hidden_by_default():
    s = usage.model_limits({"limits": [row(name="Opus"), row(name="Sonnet"), row(name="Fable", percent=1)]})
    assert list(s) == ["fable_7d"]


@pytest.mark.parametrize("name", ["Fable", "fable", "FABLE", "Fable 5", "Fable (preview)"])
def test_fable_matched_case_insensitively_on_name_start(name):
    assert len(usage.model_limits({"limits": [row(name=name)]})) == 1


@pytest.mark.parametrize("name", ["Fabled", "Not Fable", "Opus"])
def test_names_that_only_contain_fable_are_not_matched(name):
    assert usage.model_limits({"limits": [row(name=name)]}) == {}


def test_allowlist_several_models(monkeypatch):
    monkeypatch.setattr(config, "MODEL_LIMITS", ["Fable", "opus"])
    s = usage.model_limits({"limits": [row(name="Opus"), row(name="Sonnet"), row(name="Fable")]})
    assert sorted(s) == ["fable_7d", "opus_7d"]


def test_star_shows_every_model(monkeypatch):
    monkeypatch.setattr(config, "MODEL_LIMITS", ["*"])
    s = usage.model_limits({"limits": [row(name="Opus"), row(name="Sonnet 4.5"), row(name="Fable")]})
    assert sorted(s) == ["fable_7d", "opus_7d", "sonnet_4_5_7d"]


def test_empty_allowlist_shows_none(monkeypatch):
    monkeypatch.setattr(config, "MODEL_LIMITS", [])
    assert usage.model_limits({"limits": [row()]}) == {}


def test_first_row_wins_on_duplicates():
    s = usage.model_limits({"limits": [row(percent=10), row(percent=90)]})
    assert s["fable_7d"]["used"] == 10.0


def test_allowlist_parsed_from_environment():
    import os, subprocess, sys
    from pathlib import Path
    code = "from claude_usage import config; print(config.MODEL_LIMITS)"
    repo = Path(__file__).resolve().parents[2]
    run = lambda v: subprocess.run([sys.executable, "-c", code], cwd=repo, capture_output=True, text=True,
                                   env={**{k: x for k, x in os.environ.items() if (not k.startswith("CLAUDE_") or k == "CLAUDE_USAGE_SETTINGS")},
                                        **({} if v is None else {"CLAUDE_MODEL_LIMITS": v})}).stdout.strip()
    assert run(None) == "['Fable']"
    assert run(" Fable , Opus ,") == "['Fable', 'Opus']"
    assert run("") == "[]"
    assert run("*") == "['*']"
