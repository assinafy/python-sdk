from __future__ import annotations

from typing import Any

import httpx

from assinafy import AssinafyClient


class MockResponse:
    def __init__(
        self,
        json_data: Any = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        content: bytes = b"",
    ) -> None:
        self._json_data = json_data if json_data is not None else {}
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content

    def json(self) -> Any:
        return self._json_data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://api.example.test/resource")
            response = httpx.Response(
                self.status_code,
                json=self._json_data,
                request=request,
            )
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )


def make_response(
    json_data: Any = None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> MockResponse:
    return MockResponse(json_data=json_data, status_code=status_code, headers=headers)


def make_envelope(data: Any, status: int = 200) -> dict[str, Any]:
    return {"status": status, "data": data}


def recording_client(data: Any, seen: list[httpx.Request]) -> AssinafyClient:
    """Return an ``AssinafyClient`` whose requests are recorded and answered with ``data``."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": 200, "message": "", "data": data})

    client = AssinafyClient(api_key="key", account_id="acc")
    client._http._transport = httpx.MockTransport(handler)
    return client
