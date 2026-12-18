from __future__ import annotations

import json

import httpx
import pytest

from assinafy import ApiError, AssinafyClient, ValidationError
from tests.conftest import recording_client


@pytest.mark.parametrize("period", [None, "P3M", "P6M", "P12M", "P24M", "P60M"])
def test_retention_period_is_always_explicit(period: str | None) -> None:
    seen: list[httpx.Request] = []
    setting = {"period": period}
    with recording_client(setting, seen) as client:
        assert client.accounts.update_document_retention(period) == setting
        assert client.accounts.document_retention("other") == setting
    assert [(r.method, r.url.path) for r in seen] == [
        ("PUT", "/v1/accounts/acc/document-retention"),
        ("GET", "/v1/accounts/other/document-retention"),
    ]
    assert json.loads(seen[0].content) == setting
    assert not seen[1].content


def test_hidden_documents_and_retention_lifecycle() -> None:
    doc = {"id": "doc", "name": None, "hidden_on": "2027-01-08", "erases_on": "2027-02-07"}
    kept = {"deletes_on": None, "kept": True}
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["X-Api-Key"] == "key"
        assert not request.content
        if request.url.path.endswith("/hidden"):
            return httpx.Response(
                200, json={"status": 200, "data": [doc]}, headers={"X-Pagination-Total-Count": "21"}
            )
        if "erased" in request.url.path:
            return httpx.Response(410, json={"status": 410, "message": "Erasure started"})
        return httpx.Response(200, json={"status": 200, "data": kept})

    with AssinafyClient(api_key="key", account_id="acc") as client:
        client._http._transport = httpx.MockTransport(handler)
        docs = client.documents
        assert docs.list_hidden({"page": 2, "per_page": 20}) == {
            "data": [doc],
            "meta": {"total": 21},
        }
        assert docs.restore_hidden("doc", "other") == kept
        assert docs.retention("doc") == kept
        assert docs.keep("doc") == kept
        with pytest.raises(ApiError) as error:
            docs.restore_hidden("erased")
        assert error.value.status_code == 410
    assert dict(requests[0].url.params) == {"page": "2", "per-page": "20"}
    assert [(r.method, r.url.path) for r in requests] == [
        ("GET", "/v1/accounts/acc/document-retention/hidden"),
        ("PUT", "/v1/accounts/other/document-retention/hidden/doc/restore"),
        ("GET", "/v1/documents/doc/retention"),
        ("PUT", "/v1/documents/doc/retention/keep"),
        ("PUT", "/v1/accounts/acc/document-retention/hidden/erased/restore"),
    ]


def test_invalid_retention_inputs_do_not_send() -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        for period in ("", "P1Y", "P1M", False, []):
            with pytest.raises(ValidationError):
                client.accounts.update_document_retention(period)
        for operation in (
            client.documents.retention,
            client.documents.keep,
            client.documents.restore_hidden,
            client.accounts.document_retention,
        ):
            with pytest.raises(ValidationError):
                operation("../other")
        for params in ({"status": "hidden"}, {"page": 0}, {"per_page": True}):
            with pytest.raises(ValidationError):
                client.documents.list_hidden(params)
    assert not seen
