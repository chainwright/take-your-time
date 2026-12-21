"""The say-it-first offer (Session.disclose_offer, TYT_DISCLOSE) sits between the prediction
and the receptionist. The tests written before it, and the replays of calls recorded before it,
go from the prediction straight to the receptionist, so they run with it off. Its own tests
(tests/test_disclose.py) turn it on and go through the other paths with it: the care path,
the say-again, two-two, your own call, the other end and the server."""
import pytest


@pytest.fixture(autouse=True)
def _no_disclose_offer(monkeypatch):
    monkeypatch.setenv("TYT_DISCLOSE", "0")
