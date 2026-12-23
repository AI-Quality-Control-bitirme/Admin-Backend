import uuid

import httpx

from app.services.stt_client import ADMIN_API_KEY_HEADER, CORRELATION_HEADER, SttClient

TEST_KEY = "stt-admin-development-key-change-me-in-production"


def test_stt_client_sends_admin_api_key_on_upload() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        for name, value in request.headers.items():
            if name.lower() in (ADMIN_API_KEY_HEADER.lower(), CORRELATION_HEADER.lower()):
                seen[name] = value
        return httpx.Response(201, json={"id": str(uuid.uuid4())})

    transport = httpx.MockTransport(handler)
    client = SttClient(
        "http://stt.test",
        timeout=5,
        admin_api_key=TEST_KEY,
        transport=transport,
    )
    correlation_id = uuid.uuid4()
    client.upload_call(
        filename="x.wav",
        content=b"x",
        content_type="audio/wav",
        metadata={},
        correlation_id=correlation_id,
    )
    client.close()
    assert seen.get("x-admin-api-key") == TEST_KEY
    assert seen.get("x-correlation-id") == str(correlation_id)

