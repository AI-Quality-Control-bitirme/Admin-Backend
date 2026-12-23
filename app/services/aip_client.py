"""HTTP client for the AIP evaluation endpoint."""

import uuid
from typing import Any

import httpx

from app.services.errors import UpstreamRejectedError, UpstreamUnavailableError
from app.services.stt_client import CORRELATION_HEADER

SERVICE_TOKEN_HEADER = "X-Service-Token"


class AipClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float,
        service_token: str | None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={SERVICE_TOKEN_HEADER: service_token} if service_token else None,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def evaluate(
        self, call_id: str, payload: dict[str, Any], *, correlation_id: uuid.UUID
    ) -> dict[str, Any]:
        headers = {CORRELATION_HEADER: str(correlation_id)}
        try:
            response = self._client.post(f"/evaluations/{call_id}", json=payload, headers=headers)
        except httpx.RequestError as exc:
            raise UpstreamUnavailableError(f"AIP Service unreachable: {exc}") from exc
        detail = response.text[:500]
        if response.status_code >= 500:
            raise UpstreamUnavailableError(
                f"AIP Service returned HTTP {response.status_code}: {detail}"
            )
        if response.status_code != 200:
            raise UpstreamRejectedError(response.status_code, detail)
        body = response.json()
        if not isinstance(body, dict):
            raise UpstreamUnavailableError("AIP Service returned an unexpected body")
        return body

    def is_waiting_for_llm_limit(self, call_id: str, *, correlation_id: uuid.UUID) -> bool:
        """Only a hint for the Panel, so any problem counts as "not waiting"."""
        try:
            response = self._client.get(
                f"/evaluations/{call_id}/progress", headers={CORRELATION_HEADER: str(correlation_id)}
            )
            body = response.json() if response.status_code == 200 else None
        except (httpx.RequestError, ValueError):
            return False
        return isinstance(body, dict) and body.get("waiting_for_llm_limit") is True
