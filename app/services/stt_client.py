"""HTTP client for the STT Service call endpoints (SCRUM-55, SCRUM-57)."""

import logging
import uuid
from typing import Any

import httpx

from app.services.errors import UpstreamUnavailableError

logger = logging.getLogger(__name__)

CORRELATION_HEADER = "X-Correlation-ID"


class SttClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport
        )

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        correlation_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = {CORRELATION_HEADER: str(correlation_id)} if correlation_id else None
        try:
            response = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            logger.error(
                "STT Service request %s %s failed (correlation_id=%s): %s",
                method,
                path,
                correlation_id,
                exc,
            )
            raise UpstreamUnavailableError("STT Service is unreachable") from exc
        if response.status_code >= 500:
            logger.error(
                "STT Service %s %s returned %s (correlation_id=%s)",
                method,
                path,
                response.status_code,
                correlation_id,
            )
            raise UpstreamUnavailableError(
                f"STT Service failed with HTTP {response.status_code}"
            )
        return response

    def upload_call(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str,
        metadata: dict[str, str],
        correlation_id: uuid.UUID,
    ) -> httpx.Response:
        # STT ignores unknown form fields; SCRUM-80 makes it persist correlation_id.
        data = {**metadata, "correlation_id": str(correlation_id)}
        return self._request(
            "POST",
            "/calls",
            correlation_id=correlation_id,
            files={"audio": (filename, content, content_type)},
            data=data,
        )

    def get_call(
        self, call_id: uuid.UUID, *, correlation_id: uuid.UUID | None = None
    ) -> httpx.Response:
        return self._request("GET", f"/calls/{call_id}", correlation_id=correlation_id)

    def get_transcript(
        self, call_id: uuid.UUID, *, correlation_id: uuid.UUID | None = None
    ) -> httpx.Response:
        return self._request(
            "GET", f"/calls/{call_id}/transcript", correlation_id=correlation_id
        )
