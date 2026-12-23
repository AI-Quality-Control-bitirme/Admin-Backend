"""The request Admin sends to the AI Evaluation Service (SCRUM-113)."""

import uuid

import httpx
import pytest

from app.services.aip_client import AipClient
from app.services.errors import UpstreamRejectedError, UpstreamUnavailableError

TOKEN = "test-service-token-with-32-characters"


def client(answer, token=TOKEN) -> AipClient:
    return AipClient("http://aip", timeout=5, service_token=token, transport=httpx.MockTransport(answer))


def test_evaluate_sends_the_token_and_the_correlation_id() -> None:
    seen: list[httpx.Request] = []
    correlation_id = uuid.uuid4()

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"overall_score": 80})

    assert client(answer).evaluate("c1", {"a": 1}, correlation_id=correlation_id) == {"overall_score": 80}
    assert seen[0].url.path == "/evaluations/c1"
    assert seen[0].headers["X-Service-Token"] == TOKEN
    assert seen[0].headers["X-Correlation-ID"] == str(correlation_id)


def test_a_rejected_token_is_an_error_without_the_token_in_it() -> None:
    aip = client(lambda _: httpx.Response(401, json={"detail": "Invalid service token"}))
    with pytest.raises(UpstreamRejectedError) as caught:
        aip.evaluate("c1", {}, correlation_id=uuid.uuid4())
    assert TOKEN not in str(caught.value)


def test_without_a_token_no_empty_header_is_sent() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert "X-Service-Token" not in request.headers
        return httpx.Response(503, json={"detail": "not configured"})

    with pytest.raises(UpstreamUnavailableError, match="HTTP 503"):
        client(answer, token=None).evaluate("c1", {}, correlation_id=uuid.uuid4())
