from __future__ import annotations

import httpx
import pytest

from assinafy import AssinafyClient
from assinafy.errors import ApiError, AssinafyError, ValidationError
from assinafy.resources.documents import DocumentResource


@pytest.mark.parametrize("value", ["../users/self", "a/b", "a?admin=true", "a#x", "a%2Fb", "."])
def test_path_ids_reject_path_and_query_injection(value: str) -> None:
    client = httpx.Client(
        base_url="https://example.test/v1/",
        transport=httpx.MockTransport(lambda request: pytest.fail("request must not be sent")),
    )
    try:
        with pytest.raises(ValidationError, match="invalid path characters"):
            DocumentResource(client, "acc").get(value)
    finally:
        client.close()


def test_path_ids_reject_non_strings() -> None:
    client = httpx.Client(base_url="https://example.test/v1/")
    try:
        with pytest.raises(ValidationError, match="Document ID is required"):
            DocumentResource(client, "acc").get(123)  # type: ignore[arg-type]
    finally:
        client.close()


def test_required_ids_reject_whitespace_only_strings() -> None:
    client = httpx.Client(base_url="https://example.test/v1/")
    try:
        with pytest.raises(ValidationError, match="Document ID is required"):
            DocumentResource(client, "acc").get("   ")
    finally:
        client.close()


def test_object_and_list_response_helpers_reject_wrong_shapes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        data: object = [] if request.url.path.endswith("/doc-1") else {"not": "a list"}
        return httpx.Response(200, json={"status": 200, "data": data})

    client = httpx.Client(
        base_url="https://example.test/v1/", transport=httpx.MockTransport(handler)
    )
    resource = DocumentResource(client, "acc")
    try:
        with pytest.raises(AssinafyError, match="non-object"):
            resource.get("doc-1")
        with pytest.raises(AssinafyError, match="non-list"):
            resource.statuses()
        with pytest.raises(AssinafyError, match="non-list"):
            resource.list()
        with pytest.raises(AssinafyError, match="invalid payload"):
            resource._call_nullable_dict("fetch", lambda: client.get("doc-1"))
    finally:
        client.close()


def test_nested_list_keeps_rows_and_ignores_invalid_pagination_headers() -> None:
    with AssinafyClient(account_id="acc") as client:
        client._http._transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"status": 200, "data": {"data": [{"id": "d"}]}},
                headers={"X-Pagination-Total-Count": "1", "X-Pagination-Page-Count": "unknown"},
            )
        )
        assert client.documents.list() == {"data": [{"id": "d"}], "meta": {"total": 1}}


def test_optional_lookup_propagates_permission_errors() -> None:
    with AssinafyClient(account_id="acc") as client:
        client._http._transport = httpx.MockTransport(lambda request: httpx.Response(403))
        with pytest.raises(ApiError) as exc:
            client.webhooks.get()
        assert exc.value.status_code == 403


def test_signer_query_aliases_the_access_code_and_drops_unset_extras() -> None:
    client = httpx.Client(base_url="https://example.test/v1/")
    try:
        resource = DocumentResource(client, "acc")
        assert resource._signer_query("code-1", search="nda", has_accepted_terms=None) == {
            "signer-access-code": "code-1",
            "search": "nda",
        }
        with pytest.raises(ValidationError, match="Signer access code is required"):
            resource._signer_query("  ")
    finally:
        client.close()


@pytest.mark.parametrize("payload", [{"id": "id"}, {}, [], None, [1], "", 0])
def test_object_or_empty_array_response_keeps_other_shapes_invalid(payload: object) -> None:
    with httpx.Client(
        base_url="https://example.test/v1/",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"status": 200, "data": payload})
        ),
    ) as client:
        resource = DocumentResource(client)
        if isinstance(payload, dict) or payload == []:
            assert resource._call_dict_or_empty("fetch", lambda: client.get("test")) == (
                payload if isinstance(payload, dict) else {}
            )
        else:
            with pytest.raises(AssinafyError, match="invalid payload"):
                resource._call_dict_or_empty("fetch", lambda: client.get("test"))
