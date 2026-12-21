"""The say-it-first offer (Session.disclose_offer, TYT_DISCLOSE) sits between the prediction
and the receptionist. The tests written before it, and the replays of calls recorded before it,
go from the prediction straight to the receptionist, so they run with it off. Its own tests
(tests/test_disclose.py) turn it on and go through the other paths with it: the care path,
the say-again, two-two, your own call, the other end and the server."""
import pytest


@pytest.fixture(autouse=True)
def _no_disclose_offer(monkeypatch):
    monkeypatch.setenv("TYT_DISCLOSE", "0")


@pytest.fixture(autouse=True)
def _keypad_in_the_question(monkeypatch):
    """The same for the coach's keypad line before the ring (session.KEYPAD_PLAN, W7): the
    tests and replays written before it hear the keypad in the receptionist's question.
    tests/test_keypad_plan.py turns it on."""
    monkeypatch.setenv("TYT_KEYPAD_PLAN", "0")


@pytest.fixture(autouse=True)
def _line_caps_start_empty(monkeypatch):
    """The server's caps (calls per number, minutes a day, calls at once) live in module dicts.
    Each test starts with none of them used, whatever ran before it in the same process."""
    import tyt.server as srv
    monkeypatch.setattr(srv, "_CALLS", {})
    monkeypatch.setattr(srv, "_LIVE", {})
    monkeypatch.setattr(srv, "_USED", {})
