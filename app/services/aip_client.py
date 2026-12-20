"""HTTP client for the AIP evaluation endpoint."""

from typing import Any

import httpx

from app.services.errors import UpstreamUnavailableError


class AipClient:
    def __init__(self, base_url: str, *, timeout: float) -> None:
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def evaluate(self, call_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(f"/evaluations/{call_id}", json=payload)
        except httpx.RequestError as exc:
            raise UpstreamUnavailableError(f"AIP Service unreachable: {exc}") from exc
        if response.status_code != 200:
            detail = response.text[:500]
            raise UpstreamUnavailableError(
                f"AIP Service returned HTTP {response.status_code}: {detail}"
            )
        body = response.json()
        if not isinstance(body, dict):
            raise UpstreamUnavailableError("AIP Service returned an unexpected body")
        return body
