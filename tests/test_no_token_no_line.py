"""A line started without its Twilio token lets nobody in: a missing or empty token is not a reason to stop checking."""
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from tyt import server

FORM = {"From": "+15005550006", "CallSid": "CA1"}


@pytest.fixture(params=[None, ""], ids=["unset", "empty"])
def client(request, monkeypatch):
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("PUBLIC_HOST", "line.example")
    if request.param is not None:
        monkeypatch.setenv("TWILIO_AUTH_TOKEN", request.param)
    return TestClient(server.app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", ["/voice", "/after", "/rang"])
def test_a_request_signed_with_an_empty_key_is_refused(client, path):
    forged = RequestValidator("").compute_signature(f"https://line.example{path}", FORM)
    assert client.post(path, data=FORM, headers={"X-Twilio-Signature": forged}).status_code == 403


def test_the_relay_socket_stays_shut(client):
    forged = RequestValidator("").compute_signature("wss://line.example/relay", {})
    for headers in ({}, {"x-twilio-signature": forged}):
        with pytest.raises(WebSocketDisconnect) as gone:
            with client.websocket_connect("/relay", headers=headers):
                pass
        assert gone.value.code == 1008
