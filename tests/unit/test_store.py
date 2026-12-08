"""The in-memory secret store.

Checks: Copies on save/load, delete, clear.
"""
from claude_usage import store


def test_save_load_roundtrip():
    store.save("k", {"a": 1, "nested": {"b": 2}})
    assert store.load("k") == {"a": 1, "nested": {"b": 2}}


def test_load_missing():
    assert store.load("missing") is None


def test_load_returns_copy():
    store.save("k", {"nested": {"b": 2}})
    got = store.load("k")
    got["nested"]["b"] = 99
    got["new"] = 1
    assert store.load("k") == {"nested": {"b": 2}}


def test_save_stores_copy():
    data = {"nested": {"b": 2}}
    store.save("k", data)
    data["nested"]["b"] = 99
    assert store.load("k") == {"nested": {"b": 2}}


def test_delete():
    store.save("k", {"a": 1})
    store.delete("k")
    assert store.load("k") is None
    store.delete("k")  # deleting a missing key is fine


def test_clear():
    store.save(store.TOKENS, {"a": 1})
    store.save(store.PENDING, {"b": 2})
    store.clear()
    assert store.load(store.TOKENS) is None
    assert store.load(store.PENDING) is None
