from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from assinafy import ApiError, AssinafyClient, AssinafyError, ValidationError
from tests.conftest import recording_client
from tests.resources.test_envelopes import payload as envelope_payload


@pytest.fixture
def client() -> Iterator[AssinafyClient]:
    with AssinafyClient(api_key="workspace-key", account_id="account-id") as client:
        yield client


@pytest.mark.parametrize("operation", ["confirm_data", "verify_code", "verify_email"])
@pytest.mark.parametrize("data", [[], {}, {"id": "legacy-signer"}])
def test_signer_success_shapes(client: AssinafyClient, operation: str, data: Any) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert "X-Api-Key" not in request.headers
        assert request.url.params["signer-access-code"] == "code"
        return httpx.Response(200, json={"status": 200, "data": data})

    client._http._transport = httpx.MockTransport(handler)
    if operation == "confirm_data":
        result = client.signers.confirm_data("doc", "code", {"has_accepted_terms": True})
    else:
        result = getattr(client.signers, operation)("code", "123456")
    assert result == ({} if data == [] else data)
    assert len(seen) == 1


@pytest.mark.parametrize("data", [[{"id": "bad"}], None, False, "unexpected"])
def test_empty_success_does_not_accept_other_payloads(client: AssinafyClient, data: Any) -> None:
    client._http._transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"status": 200, "data": data})
    )
    with pytest.raises(AssinafyError):
        client.signers.verify_code("code", "123456")


@pytest.mark.parametrize("operation", ["assignment", "template"])
@pytest.mark.parametrize("ceiling", [0, 1.5, "1.50", None])
@pytest.mark.parametrize("embedded", [True, False, None])
def test_create_preserves_embedded_and_credit_ceiling(
    client: AssinafyClient, operation: str, ceiling: Any, embedded: Any
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body.get("max_total_credits") == ceiling
        assert body["signers"][0].get("embedded") == embedded
        assert ("embedded" in body["signers"][0]) == (embedded is not None)
        assert ("max_total_credits" in body) == (ceiling is not None)
        assert request.headers["X-Api-Key"] == "workspace-key"
        return httpx.Response(200, json={"status": 200, "data": {}})

    client._http._transport = httpx.MockTransport(handler)
    signer = {"id": "signer", "embedded": embedded}
    if operation == "assignment":
        client.assignments.create("doc", {"signers": [signer], "max_total_credits": ceiling})
    else:
        signer["role_id"] = "role"
        client.documents.create_from_template("template", [signer], {"max_total_credits": ceiling})


@pytest.mark.parametrize("operation", ["assignment", "template"])
@pytest.mark.parametrize("bad", [True, -1, "-1", "no", "NaN", float("inf"), [], {}])
def test_credit_ceiling_rejected_before_io(
    client: AssinafyClient, operation: str, bad: Any
) -> None:
    client._http._transport = httpx.MockTransport(lambda request: pytest.fail("unexpected I/O"))
    with pytest.raises(ValidationError, match="max_total_credits"):
        if operation == "assignment":
            client.assignments.create("doc", {"signers": ["signer"], "max_total_credits": bad})
        else:
            client.documents.create_from_template(
                "template", [{"id": "signer", "role_id": "role"}], {"max_total_credits": bad}
            )


@pytest.mark.parametrize("operation", ["assignment", "template"])
@pytest.mark.parametrize(
    "signer",
    [
        {"embedded": 1},
        {"embedded": "true"},
        {"embedded": True, "verification_method": "DigitalCertificate"},
        {"embedded": True, "verification_method": "IdDocumentFaceMatchBasic"},
    ],
)
def test_embedded_validation_before_io(
    client: AssinafyClient, operation: str, signer: dict[str, Any]
) -> None:
    client._http._transport = httpx.MockTransport(lambda request: pytest.fail("unexpected I/O"))
    with pytest.raises(ValidationError, match="embedded"):
        if operation == "assignment":
            client.assignments.create("doc", {"signers": [{"id": "signer", **signer}]})
        else:
            client.documents.create_from_template(
                "template", [{"id": "signer", "role_id": "role", **signer}]
            )


def test_create_embed_session(client: AssinafyClient) -> None:
    result = {"url": "https://app.example/embed/test-token", "expires_at": "2030-01-01T12:05:00Z"}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/documents/d/assignments/a/signers/s/embed-sessions"
        assert request.content == b""
        assert request.headers["X-Api-Key"] == "workspace-key"
        return httpx.Response(200, json={"status": 200, "data": result})

    client._http._transport = httpx.MockTransport(handler)
    assert client.assignments.create_embed_session("d", "a", "s") == result
    with pytest.raises(ValidationError):
        client.assignments.create_embed_session("d", "a", "../s")


@pytest.mark.parametrize("operation", ["theme", "logo", "request_certified_copy"])
def test_signing_brand_and_copy_routes(client: AssinafyClient, operation: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = "certified-copy" if operation == "request_certified_copy" else operation
        assert request.url.path == f"/v1/sign/{path}"
        assert request.method == ("POST" if operation == "request_certified_copy" else "GET")
        assert dict(request.url.params) == {"signer-access-code": "code"}
        assert request.content == b""
        assert "X-Api-Key" not in request.headers
        if operation == "logo":
            return httpx.Response(200, content=b"image")
        return httpx.Response(200, json={"status": 200, "data": {"available": True}})

    client._http._transport = httpx.MockTransport(handler)
    result = getattr(client.signer_documents, operation)("code")
    assert result == (b"image" if operation == "logo" else {"available": True})
    with pytest.raises(ValidationError):
        getattr(client.signer_documents, operation)(" ")


def test_request_copy_for_envelope_document(client: AssinafyClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"document_id": "other-doc"}
        return httpx.Response(200, json={"status": 200, "data": {"sent_to": "s***@example.com"}})

    client._http._transport = httpx.MockTransport(handler)
    client.signer_documents.request_certified_copy("code", document_id="other-doc")
    with pytest.raises(ValidationError):
        client.signer_documents.request_certified_copy("code", document_id="")


@pytest.mark.parametrize("operation", ["download", "pades", "resend"])
def test_certified_link_routes(client: AssinafyClient, operation: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        suffix = "" if operation == "download" else "/" + operation
        assert request.url.path == "/v1/signers/downloads/link-token" + suffix
        assert request.method == ("POST" if operation == "resend" else "GET")
        assert request.content == b""
        assert not request.url.params
        assert "X-Api-Key" not in request.headers
        assert "Authorization" not in request.headers
        if operation == "resend":
            return httpx.Response(200, json={"status": 200, "data": {"resends_left": 0}})
        return httpx.Response(200, content=b"pdf")

    client._http._transport = httpx.MockTransport(handler)
    if operation == "resend":
        assert client.signer_documents.resend_certified_copy("link-token") == {"resends_left": 0}
    else:
        assert (
            client.signer_documents.download_certified_copy(
                "link-token", pades=operation == "pades"
            )
            == b"pdf"
        )


@pytest.mark.parametrize("status", [302, 403, 404, 409, 410, 429, 503])
def test_copy_errors_remain_errors_without_following_redirects(
    client: AssinafyClient, status: int
) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, headers={"Location": "https://example.com/expired"})

    client._http._transport = httpx.MockTransport(handler)
    with pytest.raises(ApiError) as error:
        client.signer_documents.download_certified_copy("private-token")
    assert error.value.status_code == status
    assert "private-token" not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize("token", [None, "", " ", "../token", "token?key=value"])
def test_copy_token_validation(client: AssinafyClient, token: Any) -> None:
    client._http._transport = httpx.MockTransport(lambda request: pytest.fail("unexpected I/O"))
    with pytest.raises(ValidationError):
        client.signer_documents.download_certified_copy(token)
    with pytest.raises(ValidationError):
        client.signer_documents.resend_certified_copy(token)
    with pytest.raises(ValidationError):
        client.signer_documents.download_certified_copy("token", pades=1)  # type: ignore[arg-type]


@pytest.mark.parametrize("operation", ["get", "current", "sign", "rename"])
def test_document_expansions(client: AssinafyClient, operation: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["expand"] == (
            "envelope,envelope_id"
            if operation == "get"
            else "assignment,pages"
            if operation == "rename"
            else "envelope"
        )
        if operation in {"current", "sign"}:
            assert request.url.params["signer-access-code"] == "code"
            assert "X-Api-Key" not in request.headers
        else:
            assert request.headers["X-Api-Key"] == "workspace-key"
        if operation == "sign":
            assert request.url.params["document_id"] == "other-doc"
        return httpx.Response(200, json={"status": 200, "data": {}})

    client._http._transport = httpx.MockTransport(handler)
    if operation == "get":
        client.documents.get("doc", expand=["envelope", "envelope_id"])
    elif operation == "current":
        client.signer_documents.current("signer", "code", expand="envelope")
    elif operation == "sign":
        client.assignments.get_for_signer("code", expand="envelope", document_id="other-doc")
    else:
        client.documents.rename("doc", "Name.pdf", expand=["assignment", "pages"])


@pytest.mark.parametrize("operation", ["get", "download", "thumbnail", "download_page"])
def test_document_signer_access(client: AssinafyClient, operation: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["signer-access-code"] == "code"
        assert "X-Api-Key" not in request.headers
        if operation == "get":
            return httpx.Response(200, json={"status": 200, "data": {}})
        return httpx.Response(200, content=b"binary")

    client._http._transport = httpx.MockTransport(handler)
    args = (
        ("doc", "page")
        if operation == "download_page"
        else ("doc", "original")
        if operation == "download"
        else ("doc",)
    )
    getattr(client.documents, operation)(*args, signer_access_code="code")
    with pytest.raises(ValidationError):
        getattr(client.documents, operation)(*args, signer_access_code=" ")


@pytest.mark.parametrize("operation", ["thumbnail", "download_page"])
def test_signed_render_query(client: AssinafyClient, operation: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert dict(request.url.params) == {"artifact": "certificated"}
        assert request.headers["X-Api-Key"] == "workspace-key"
        return httpx.Response(200, content=b"signed-render")

    client._http._transport = httpx.MockTransport(handler)
    args = ("doc", "page") if operation == "download_page" else ("doc",)
    assert getattr(client.documents, operation)(*args, artifact="certificated") == b"signed-render"
    with pytest.raises(ValidationError):
        getattr(client.documents, operation)(*args, artifact=1)


@pytest.mark.parametrize("expiration", [0, 1, 1900000000.5, "1900000000", ""])
@pytest.mark.parametrize("operation", ["assignment", "template", "reset"])
def test_expiration_numeric_and_empty_values_are_preserved(
    client: AssinafyClient, expiration: Any, operation: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["expires_at"] == expiration
        return httpx.Response(200, json={"status": 200, "data": {}})

    client._http._transport = httpx.MockTransport(handler)
    if operation == "assignment":
        client.assignments.create("doc", {"signers": ["signer"], "expires_at": expiration})
    elif operation == "template":
        client.documents.create_from_template(
            "template", [{"id": "signer", "role_id": "role"}], {"expires_at": expiration}
        )
    else:
        client.assignments.reset_expiration("doc", "assignment", expiration)


@pytest.mark.parametrize("bulk", [False, True])
def test_virtual_signature_with_required_image(client: AssinafyClient, bulk: bool) -> None:
    requests: list[httpx.Request] = []
    assignment = {"id": "a", "document_id": "doc"}
    replies = iter(
        [assignment, assignment, [], [], "SignatureMissing", [], [] if bulk else assignment]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        data = next(replies)
        if data == "SignatureMissing":
            return httpx.Response(400, json={"status": 400, "code": data, "data": []})
        return httpx.Response(200, json={"status": 200, "data": data})

    client._http._transport = httpx.MockTransport(handler)
    payload = {"signers": ["s"], "require_signature_image": True}
    for _ in range(2):
        assert client.assignments.create("doc", payload, idempotency_key="Doc-Key") == assignment
    client.signers.verify_code("code", "123456")
    client.signers.confirm_data("doc", "code", {"has_accepted_terms": True})

    def sign() -> None:
        if bulk:
            client.signer_documents.sign_multiple(["doc"], "code")
        else:
            client.assignments.sign("doc", assignment["id"], [], "code")

    with pytest.raises(ApiError) as exc:
        sign()
    assert exc.value.code == "SignatureMissing"
    client.signers.upload_signature("code", b"signature")
    sign()
    assert len(requests) == 7
    for request in requests[:2]:
        assert request.headers["Idempotency-Key"] == "Doc-Key"
        assert json.loads(request.content) == {
            **payload,
            "signers": [{"id": "s"}],
            "method": "virtual",
        }
    for request in requests[2:]:
        assert request.url.params["signer-access-code"] == "code"
        assert "X-Api-Key" not in request.headers and "Idempotency-Key" not in request.headers
    assert requests[5].url.path == "/v1/signature"
    assert requests[5].content == b"signature"
    assert requests[4].url == requests[6].url


@pytest.mark.parametrize("flag", [True, False, None])
def test_signature_image_requirement_on_creation_and_pricing(flag: bool | None) -> None:
    seen: list[httpx.Request] = []
    options = {"require_signature_image": flag}
    envelope = {**envelope_payload(), **options}
    with recording_client({"id": "created"}, seen) as client:
        client.assignments.create("doc", {"signers": ["s"], **options})
        client.envelopes.create(envelope)
        client.envelopes.estimate_cost(envelope)
        client.documents.create_from_template("tpl", [{"role_id": "r", "id": "s"}], options)
        client.documents.estimate_cost_from_template(
            "tpl", [{"role_id": "r"}], require_signature_image=flag
        )
    for request in seen:
        body = json.loads(request.content)
        assert body.get("require_signature_image") is flag
        assert ("require_signature_image" in body) == (flag is not None)
        assert "Idempotency-Key" not in request.headers


@pytest.mark.parametrize("invalid", [0, 1, "true", []])
def test_signature_image_requires_a_boolean_before_io(invalid: Any) -> None:
    options = {"require_signature_image": invalid}
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        with pytest.raises(ValidationError, match="require_signature_image"):
            client.assignments.create("doc", {"signers": ["s"], **options})
        with pytest.raises(ValidationError, match="require_signature_image"):
            client.envelopes.create({**envelope_payload(), **options})
        with pytest.raises(ValidationError, match="require_signature_image"):
            client.documents.create_from_template("tpl", [{"role_id": "r", "id": "s"}], options)
        with pytest.raises(ValidationError, match="require_signature_image"):
            client.documents.estimate_cost_from_template(
                "tpl", [{"role_id": "r"}], require_signature_image=invalid
            )
    assert not seen


@pytest.mark.parametrize("key", [None, "", "Case-Sensitive-Key", "two words"])
def test_template_idempotency_header_preserves_body_and_legacy_arguments(
    client: AssinafyClient, key: str | None
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path == "/v1/accounts/other/templates/template/documents"
        assert json.loads(request.content) == {
            "name": "Example.pdf",
            "signers": [{"role_id": "role", "id": "signer"}],
        }
        assert request.headers.get("Idempotency-Key") == key
        assert ("Idempotency-Key" in request.headers) == (key is not None)
        return httpx.Response(200, json={"status": 200, "data": {"id": "created"}})

    client._http._transport = httpx.MockTransport(handler)
    assert client.documents.create_from_template(
        "template",
        [{"role_id": "role", "id": "signer"}],
        {"name": "Example.pdf"},
        "other",
        idempotency_key=key,
    ) == {"id": "created"}
    assert len(seen) == 1


@pytest.mark.parametrize(
    "key",
    ["key\r\nX-Other: injected", "\x00", "\x7f", "não-ascii", 12, " leading", "trailing ", " "],
)
def test_idempotency_rejects_invalid_header_before_io(client: AssinafyClient, key: Any) -> None:
    client._http._transport = httpx.MockTransport(lambda request: pytest.fail("unexpected I/O"))
    with pytest.raises(ValidationError, match="idempotency_key"):
        client.assignments.create("doc", {"signers": ["s"]}, idempotency_key=key)
    with pytest.raises(ValidationError, match="idempotency_key"):
        client.envelopes.create(envelope_payload(), idempotency_key=key)
    with pytest.raises(ValidationError, match="idempotency_key"):
        client.documents.create_from_template(
            "template", [{"role_id": "role", "id": "signer"}], idempotency_key=key
        )


@pytest.mark.parametrize("operation", ["assignment", "template"])
@pytest.mark.parametrize("status,code", [(409, "IdempotencyKeyInUse"), (429, "FreePlanEmailLimit")])
def test_creation_refusal_is_not_retried(
    client: AssinafyClient, operation: str, status: int, code: str
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            status, json={"status": status, "code": code}, headers={"Retry-After": "45"}
        )

    client._http._transport = httpx.MockTransport(handler)
    with pytest.raises(ApiError) as error:
        if operation == "assignment":
            client.assignments.create("doc", {"signers": ["s"]}, idempotency_key="example-request")
        else:
            client.documents.create_from_template(
                "template", [{"role_id": "role", "id": "signer"}], idempotency_key="example-request"
            )
    assert error.value.status_code == status
    assert error.value.code == error.value.response_data["code"] == code
    assert error.value.retry_after == 45
    assert len(seen) == 1


@pytest.mark.parametrize("workspace", [False, True])
def test_signer_search_filters_and_pagination(client: AssinafyClient, workspace: bool) -> None:
    filters = {
        "status": "pending_signature,certificated",
        "method": "virtual",
        "tags": "a,b",
        "sort": "-name",
    }
    params = {**filters, "page": 2, "per_page": 5}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/signers/s/documents/search"
        expected = {**filters, "search": "term", "envelope_id": "env", "page": "2", "per-page": "5"}
        if not workspace:
            expected["signer-access-code"] = "code"
        assert dict(request.url.params) == expected
        assert ("X-Api-Key" in request.headers) == workspace
        return httpx.Response(
            200, json={"status": 200, "data": []}, headers={"X-Pagination-Current-Page": "2"}
        )

    client._http._transport = httpx.MockTransport(handler)
    if workspace:
        result = client.signer_documents.search_as_workspace(
            "s", "term", envelope_id="env", params=params
        )
    else:
        result = client.signer_documents.search(
            "s", "code", "term", envelope_id="env", params=params
        )
    assert result == {"data": [], "meta": {"current_page": 2}}
    assert params == {**filters, "page": 2, "per_page": 5}


@pytest.mark.parametrize(
    "key", ["signer_access_code", "signer-access-code", "search", "envelope_id"]
)
def test_signer_search_rejects_conflicting_params(client: AssinafyClient, key: str) -> None:
    client._http._transport = httpx.MockTransport(lambda r: pytest.fail("unexpected I/O"))
    with pytest.raises(ValidationError):
        client.signer_documents.search_as_workspace(
            "s", "term", envelope_id="env", params={key: "other"}
        )
    with pytest.raises(ValidationError):
        client.signer_documents.search(
            "s", "code", "term", envelope_id="env", params={key: "other"}
        )


def test_signer_search_rejects_empty_envelope(client: AssinafyClient) -> None:
    with pytest.raises(ValidationError):
        client.signer_documents.search_as_workspace("signer", envelope_id="")
    with pytest.raises(ValidationError):
        client.signer_documents.search("signer", "code", envelope_id="")


def test_collect_choice_from_definition_to_signature(client: AssinafyClient) -> None:
    definition = {"name": "Billing", "type": "choice", "choices": ["Monthly", "Annual"]}
    placement = {
        "field_id": "plan",
        "signer_id": "signer",
        "display_settings": {"left": 1, "top": 1, "width": 200, "height": 50, "fontSize": 12},
    }
    pages = [{"page_id": "page", "fields": [placement]}]
    item = {"id": "item", "field": {"id": "plan", **definition}, "page": {"id": "page"}}
    assignment = {"id": "assignment", "items": [item]}
    calls = [
        ("POST", "accounts/account-id/fields", definition, {"id": "plan", **definition}),
        ("POST", "documents/doc/assignments", {"method": "collect", "entries": pages}, assignment),
        ("PUT", "accounts/account-id/fields/plan", {"choices": ["A", "B"]}, {"id": "plan"}),
        ("GET", "sign", None, {"id": "doc", "assignment": assignment}),
        (
            "POST",
            "accounts/account-id/fields/plan/validate",
            {"value": "Annual"},
            {"type": "choice", "success": True, "error_message": ""},
        ),
        (
            "POST",
            "documents/doc/assignments/assignment",
            [{"itemId": "item", "fieldId": "plan", "pageId": "page", "value": "Annual"}],
            {"id": "assignment", "items": [{**item, "completed": True, "value": "Annual"}]},
        ),
    ]
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": 200, "data": calls[len(seen) - 1][3]})

    client._http._transport = httpx.MockTransport(handler)
    field = client.fields.create(definition)
    assert placement["field_id"] == field["id"]
    created = client.assignments.create("doc", {"method": "collect", "entries": pages})
    client.fields.update(field["id"], {"choices": ["A", "B"]})
    sent = client.assignments.get_for_signer("code")["assignment"]["items"][0]
    value = sent["field"]["choices"][1]
    assert client.fields.validate(field["id"], value, "code")["success"]
    entry = {
        "itemId": sent["id"],
        "fieldId": field["id"],
        "pageId": sent["page"]["id"],
        "value": value,
    }
    signed = client.assignments.sign("doc", created["id"], [entry], "code")
    assert signed["items"][0]["completed"] and signed["items"][0]["value"] == "Annual"
    for index, (request, (verb, path, body, _)) in enumerate(zip(seen, calls, strict=True)):
        assert (request.method, request.url.path) == (verb, "/v1/" + path)
        assert (json.loads(request.content) if request.content else None) == body
        assert ("X-Api-Key" in request.headers) == (index < 3)
        assert request.url.params.get("signer-access-code") == ("code" if index >= 3 else None)


def test_scroll_declaration_flow(client: AssinafyClient) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/sign":
            data = {"require_scroll_to_end": True, "assignment": {"id": "a"}}
        elif request.method == "PUT":
            data = []
        else:
            data = {"id": "a"}
        return httpx.Response(200, json={"status": 200, "data": data})

    client._http._transport = httpx.MockTransport(handler)
    payload = {"signers": ["s"], "require_scroll_to_end": True}
    client.assignments.create("doc", payload)
    client.scheduled_sends.create_assignment(
        "another", {**payload, "send_at": "2030-01-01T10:00:00Z"}
    )
    view = client.assignments.get_for_signer("code", expand=["envelope", "require_scroll_to_end"])
    assert view["require_scroll_to_end"] is True
    client.assignments.sign("doc", view["assignment"]["id"], [], "code", scrolled_to_end=True)
    client.signer_documents.sign_multiple(["doc", "other"], "code", scrolled_to_end=True)
    assert all(json.loads(r.content)["require_scroll_to_end"] is True for r in seen[:2])
    assert seen[2].url.params["expand"] == "envelope,require_scroll_to_end"
    for r in seen[3:]:
        assert dict(r.url.params) == {"scrolled_to_end": "true", "signer-access-code": "code"}
        assert "X-Api-Key" not in r.headers and "Authorization" not in r.headers
    assert json.loads(seen[3].content) == []
    assert json.loads(seen[4].content) == {"document_ids": ["doc", "other"]}


@pytest.mark.parametrize("value", ["false", 1, [], {}])
def test_scroll_flags_require_booleans(client: AssinafyClient, value: Any) -> None:
    with pytest.raises(ValidationError, match="require_scroll_to_end"):
        client.assignments.create("doc", {"signers": ["s"], "require_scroll_to_end": value})
    with pytest.raises(ValidationError, match="scrolled_to_end"):
        client.assignments.sign("doc", "a", [], "code", scrolled_to_end=value)
    with pytest.raises(ValidationError, match="scrolled_to_end"):
        client.signer_documents.sign_multiple(["doc"], "code", scrolled_to_end=value)


@pytest.mark.parametrize(
    ("verification", "notification"),
    [
        ("Email", "Email"),
        ("Whatsapp", "Whatsapp"),
        ("DigitalCertificate", "Email"),
        ("DigitalCertificate", "Whatsapp"),
        ("IdDocumentFaceMatchBasic", "Email"),
        ("IdDocumentFaceMatchBasic", "Whatsapp"),
    ],
)
def test_estimate_and_invitation_use_same_signing_methods(
    client: AssinafyClient, verification: str, notification: str
) -> None:
    signer = {
        "id": "contact",
        "verification_method": verification,
        "notification_methods": [notification],
    }
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        data = {"total_credits": 1} if request.url.path.endswith("/estimate-cost") else {"id": "a"}
        return httpx.Response(200, json={"status": 200, "data": data})

    client._http._transport = httpx.MockTransport(handler)
    body = {"method": "virtual", "signers": [signer]}
    estimate = client.assignments.estimate_cost("doc", body)
    invitation = {**body, "max_total_credits": estimate["total_credits"]}
    assert client.assignments.create("doc", invitation)["id"] == "a"
    assert [json.loads(r.content) for r in requests] == [body, invitation]


def test_signer_list_preserves_document_readability(client: AssinafyClient) -> None:
    rows = [{"id": "first", "is_readable": False}, {"id": "second", "is_readable": True}]

    def handler(request: httpx.Request) -> httpx.Response:
        assert "X-Api-Key" not in request.headers
        assert request.url.params["signer-access-code"] == "code"
        return httpx.Response(200, json={"status": 200, "data": rows})

    client._http._transport = httpx.MockTransport(handler)
    assert client.signer_documents.list("signer", "code")["data"] == rows


@pytest.mark.parametrize("accept", [True, False])
def test_approval_before_signing(client: AssinafyClient, accept: bool) -> None:
    payload = {
        "method": "virtual",
        "signers": [{"id": "signer"}],
        "approvers": [{"id": "first"}, {"id": "second", "verification_method": "Whatsapp"}],
        "allow_handoff": True,
    }
    seen: list[httpx.Request] = []
    replies = iter(
        [
            {"total_credits": 1},
            {"id": "a"},
            {"role": "approver", "handoff": None},
            [],
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": 200, "data": next(replies)})

    client._http._transport = httpx.MockTransport(handler)
    price = client.assignments.estimate_cost("doc", payload)
    invitation = {**payload, "max_total_credits": price["total_credits"]}
    assignment = client.assignments.create("doc", invitation)
    assert client.signers.workflow("code") == {"role": "approver", "handoff": None}
    if accept:
        assert client.signers.approve("code", scrolled_to_end=True) == {}
        assert (seen[3].method, seen[3].url.path) == ("POST", "/v1/signers/approve")
        assert json.loads(seen[3].content) == {"scrolled_to_end": True}
    else:
        client.assignments.decline("doc", assignment["id"], "Needs changes", "code")
        assert (seen[3].method, seen[3].url.path) == (
            "PUT",
            "/v1/documents/doc/assignments/a/reject",
        )
        assert json.loads(seen[3].content) == {"decline_reason": "Needs changes"}
    assert json.loads(seen[0].content) == payload
    assert json.loads(seen[1].content) == invitation
    assert (seen[2].method, seen[2].url.path) == ("GET", "/v1/signers/workflow")
    assert not seen[2].content
    for request in seen[2:]:
        assert dict(request.url.params) == {"signer-access-code": "code"}
        assert "X-Api-Key" not in request.headers and "Authorization" not in request.headers


@pytest.mark.parametrize("flag", [True, False, None])
def test_workflow_options_reach_envelopes_and_scheduled_sends(
    client: AssinafyClient, flag: bool | None
) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"status": 200, "data": {}})

    client._http._transport = httpx.MockTransport(handler)
    send_at = "2030-01-01T10:00:00Z"
    common = {"signers": [{"id": "s"}], "allow_handoff": flag}
    envelope = {**common, "name": "Set", "documents": [{"id": "doc", "signer_ids": ["s"]}]}
    client.envelopes.estimate_cost(envelope)
    client.envelopes.create(envelope)
    client.scheduled_sends.create_envelope({**envelope, "send_at": send_at})
    client.scheduled_sends.create_assignment(
        "doc",
        {
            **common,
            "approvers": [{"id": "reviewer", "verification_method": None}],
            "send_at": send_at,
        },
    )
    assert seen[0] == seen[1]
    assert seen[3]["approvers"] == [{"id": "reviewer"}]
    for body in seen:
        assert ("allow_handoff" in body) == (flag is not None)
        assert body.get("allow_handoff") is flag


@pytest.mark.parametrize("value", [None, False, True])
def test_approval_scroll_is_optional_json(client: AssinafyClient, value: bool | None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == ({} if value is None else {"scrolled_to_end": value})
        return httpx.Response(200, json={"status": 200, "data": {"recorded": True}})

    client._http._transport = httpx.MockTransport(handler)
    assert client.signers.approve("code", scrolled_to_end=value) == {"recorded": True}


@pytest.mark.parametrize(
    "channel", [{"email": "new@example.com"}, {"whatsapp_phone_number": "+15550101001"}]
)
def test_handoff_uses_signer_session_only(client: AssinafyClient, channel: dict[str, str]) -> None:
    selection = {"document_ids": ["second", "first"]}
    recipient = {"full_name": "Example Recipient", "reason": "New representative", **channel}

    def handler(request: httpx.Request) -> httpx.Response:
        assert dict(request.url.params) == {"signer-access-code": "code"}
        assert "X-Api-Key" not in request.headers and "Authorization" not in request.headers
        if request.method == "GET":
            return httpx.Response(
                200, json={"status": 200, "data": {"role": "signer", "handoff": selection}}
            )
        assert (request.method, request.url.path) == ("POST", "/v1/signers/handoff")
        assert json.loads(request.content) == {**selection, **recipient}
        return httpx.Response(200, json={"status": 200, "data": []})

    client._http._transport = httpx.MockTransport(handler)
    scope = client.signers.workflow("code")["handoff"]
    assert client.signers.handoff("code", document_ids=scope["document_ids"], **recipient) == {}


@pytest.mark.parametrize("ceiling", [None, 0, 1.5])
def test_sender_replacement_keeps_preview_order(
    client: AssinafyClient, ceiling: float | None
) -> None:
    preview = {"document_ids": ["other", "doc"], "channels": ["Email"]}
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/documents/doc/signers/outgoing/replacement"
        assert request.headers["X-Api-Key"] == "workspace-key" and not request.url.query
        seen.append(request.method)
        if request.method == "GET":
            assert not request.content
            return httpx.Response(200, json={"status": 200, "data": preview})
        expected = {"document_ids": preview["document_ids"], "signer_id": "new", "reason": "Change"}
        if ceiling is not None:
            expected["max_total_credits"] = ceiling
        assert json.loads(request.content) == expected
        return httpx.Response(200, json={"status": 200, "data": {"signer_id": "new"}})

    client._http._transport = httpx.MockTransport(handler)
    current = client.assignments.preview_replacement("doc", "outgoing")
    assert current == preview
    result = client.assignments.replace_signer(
        "doc",
        "outgoing",
        document_ids=current["document_ids"],
        replacement_signer_id="new",
        reason="Change",
        max_total_credits=ceiling,
    )
    assert result == {"signer_id": "new"}
    assert seen == ["GET", "POST"]


@pytest.mark.parametrize(
    "action,status",
    [
        ("workflow", 410),
        ("approve", 409),
        ("handoff", 409),
        ("preview", 404),
        ("replace", 409),
        ("preview", 403),
    ],
)
def test_workflow_refusal_is_not_retried(client: AssinafyClient, action: str, status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={"status": status, "data": []})

    client._http._transport = httpx.MockTransport(handler)
    actions = {
        "workflow": lambda: client.signers.workflow("code"),
        "approve": lambda: client.signers.approve("code"),
        "handoff": lambda: client.signers.handoff(
            "code",
            document_ids=["d"],
            full_name="Example",
            reason="Change",
            email="recipient@example.com",
        ),
        "preview": lambda: client.assignments.preview_replacement("d", "s"),
        "replace": lambda: client.assignments.replace_signer(
            "d", "s", document_ids=["d"], replacement_signer_id="new", reason="Change"
        ),
    }
    with pytest.raises(ApiError) as exc:
        actions[action]()
    assert calls == 1 and exc.value.status_code == status


@pytest.mark.parametrize(
    "approvers",
    [
        "single",
        ["single"],
        [{}],
        [{"id": " "}],
        [{"id": "a"}, {"id": "A "}],
        [{"id": "a", "notification_methods": ["Email"]}],
        [{"id": "a", "verification_method": "DigitalCertificate"}],
        [{"id": "a", "verification_method": []}],
    ],
)
def test_invalid_approvers_fail_locally(client: AssinafyClient, approvers: Any) -> None:
    for submit in (client.assignments.estimate_cost, client.assignments.create):
        with pytest.raises(ValidationError, match="Approver|approvers"):
            submit("doc", {"signers": ["signer"], "approvers": approvers})


def test_invalid_workflow_inputs_before_io(client: AssinafyClient) -> None:
    client._http._transport = httpx.MockTransport(lambda request: pytest.fail("unexpected I/O"))
    for call in [
        lambda: client.signers.workflow(" "),
        lambda: client.signers.approve(""),
        lambda: client.signers.approve("code", scrolled_to_end=1),
        lambda: client.assignments.preview_replacement("..", "s"),
        lambda: client.assignments.preview_replacement("doc", "s/other"),
        lambda: client.assignments.create("doc", {"signers": ["s"], "allow_handoff": 1}),
        lambda: client.envelopes.create({"allow_handoff": "false"}),
    ]:
        with pytest.raises(ValidationError):
            call()
    recipient = {
        "document_ids": ["doc"],
        "full_name": "Example",
        "email": "new@example.com",
        "reason": "Change",
    }
    for change in [
        {"full_name": ""},
        {"email": "bad"},
        {"document_ids": []},
        {"document_ids": ["d", "d"]},
        {"document_ids": [" "]},
        {"reason": "  "},
        {"reason": "x" * 256},
    ]:
        with pytest.raises(ValidationError):
            client.signers.handoff("code", **{**recipient, **change})
    with pytest.raises(ValidationError):
        client.signers.handoff("", **recipient)
    for change in [
        {"replacement_signer_id": " "},
        {"replacement_signer_id": "S "},
        {"max_total_credits": -1},
        {"document_ids": "doc"},
        {"reason": False},
    ]:
        with pytest.raises(ValidationError):
            client.assignments.replace_signer(
                "doc",
                "s",
                **{
                    "document_ids": ["doc"],
                    "replacement_signer_id": "new",
                    "reason": "Change",
                    **change,
                },
            )


HIDDEN = {"hide_signers": True, "hide_signer_count": True}


def _hidden_calls(
    client: AssinafyClient, options: dict[str, Any], method: str = "Email"
) -> list[Any]:
    signer = {"id": "s", "verification_method": method}
    role = {"role_id": "r", "id": "s", "verification_method": method}
    envelope = {**envelope_payload(), "signers": [{**signer, "id": "signer"}], **options}
    assignment = {"signers": [signer], **options}
    send_at = {"send_at": "2099-01-01T12:00:00Z"}
    return [
        lambda: client.assignments.create("doc", assignment),
        lambda: client.assignments.estimate_cost("doc", assignment),
        lambda: client.scheduled_sends.create_assignment("doc", {**assignment, **send_at}),
        lambda: client.envelopes.create(envelope),
        lambda: client.envelopes.estimate_cost(envelope),
        lambda: client.scheduled_sends.create_envelope({**envelope, **send_at}),
        lambda: client.documents.create_from_template("tpl", [role], options),
        lambda: client.documents.estimate_cost_from_template("tpl", [role], options=options),
    ]


def test_hidden_signers_are_sent_on_every_creation_and_estimate() -> None:
    seen: list[httpx.Request] = []
    with recording_client({"id": "created"}, seen) as client:
        for call in _hidden_calls(client, HIDDEN):
            call()
        for call in _hidden_calls(client, {"hide_signers": None, "hide_signer_count": None}):
            call()
    bodies = [json.loads(request.content) for request in seen]
    assert len(bodies) == 16
    assert all(HIDDEN.items() <= body.items() for body in bodies[:8])
    assert not any(HIDDEN.keys() & body.keys() for body in bodies[8:])


@pytest.mark.parametrize(
    "options,method,message",
    [
        ({"hide_signers": 1}, "Email", "hide_signers"),
        ({"hide_signers": True, "hide_signer_count": "true"}, "Email", "hide_signer_count"),
        ({"hide_signer_count": True}, "Email", "requires hide_signers"),
        ({"hide_signers": False, "hide_signer_count": True}, "Email", "requires hide_signers"),
        ({"hide_signers": True}, "DigitalCertificate", "DigitalCertificate"),
    ],
)
def test_hidden_signer_rules_fail_before_io(
    options: dict[str, Any], method: str, message: str
) -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        # Only the server knows which template roles sign.
        calls = _hidden_calls(client, options, method)
        for call in calls[:6] if method == "DigitalCertificate" else calls:
            with pytest.raises(ValidationError, match=message):
                call()
    assert not seen


def _collect(**overrides: Any) -> dict[str, Any]:
    settings = {"left": 1, "top": 1, "width": 10, "height": 10, "fontSize": 12}
    field = {"signer_id": "s", "field_id": "f", "display_settings": settings, **overrides}
    return {"method": "collect", "entries": [{"page_id": "p", "fields": [field]}]}


@pytest.mark.parametrize(
    "overrides",
    [
        {"field_name": "Job title", "field_required": False},
        {"field_name": None, "field_required": None},
        {"field_name": "x" * 255},
    ],
)
def test_collect_field_overrides_are_sent(overrides: dict[str, Any]) -> None:
    seen: list[httpx.Request] = []
    body = _collect(**overrides)
    with recording_client({"id": "a"}, seen) as client:
        client.assignments.create("doc", body)
        client.assignments.estimate_cost("doc", {**body, "signers": ["s"]})
    for request in seen:
        assert json.loads(request.content)["entries"] == body["entries"]


@pytest.mark.parametrize(
    "overrides", [{"field_name": 5}, {"field_name": "x" * 256}, {"field_required": 1}]
)
def test_collect_field_overrides_are_validated(overrides: dict[str, Any]) -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        with pytest.raises(ValidationError, match=next(iter(overrides))):
            client.assignments.create("doc", _collect(**overrides))
        with pytest.raises(ValidationError, match=next(iter(overrides))):
            client.assignments.estimate_cost("doc", {**_collect(**overrides), "signers": ["s"]})
    assert not seen


def test_estimate_forwards_loose_entries_and_ignored_copy_receiver_methods() -> None:
    seen: list[httpx.Request] = []
    entries = [{"page_id": "p"}, {"fields": ["loose"]}]
    copy = {"role_id": "copy", "id": "c", "verification_method": "DigitalCertificate"}
    with recording_client({"id": "x"}, seen) as client:
        client.assignments.estimate_cost(
            "doc", {"method": "collect", "signers": ["s"], "entries": entries}
        )
        client.documents.create_from_template(
            "tpl", [{"role_id": "r", "id": "s"}, copy], {"hide_signers": True}
        )
    assert json.loads(seen[0].content)["entries"] == entries
    assert json.loads(seen[1].content)["signers"][1] == copy


def _keyed_creates(client: AssinafyClient, key: Any) -> dict[str, Any]:
    signer = {"full_name": "Example", "email": "signer@example.com"}
    return {
        "/v1/accounts": lambda: client.accounts.create("Acme", idempotency_key=key),
        "/v1/accounts/acc/documents": lambda: client.documents.upload(
            {"buffer": b"%PDF-1.4", "file_name": "a.pdf"}, idempotency_key=key
        ),
        "/v1/accounts/acc/fields": lambda: client.fields.create(
            {"name": "Title", "type": "text"}, idempotency_key=key
        ),
        "/v1/accounts/acc/signers": lambda: client.signers.create(signer, idempotency_key=key),
        "/v1/accounts/acc/tags": lambda: client.tags.create({"name": "Tag"}, idempotency_key=key),
        "/v1/accounts/acc/teams": lambda: client.teams.create(
            {"name": "Legal", "visibility": None}, idempotency_key=key
        ),
    }


@pytest.mark.parametrize("key", ["Create-Key", None])
def test_resource_creation_sends_the_idempotency_header(key: str | None) -> None:
    seen: list[httpx.Request] = []
    with recording_client({"id": "created"}, seen) as client:
        calls = _keyed_creates(client, key)
        for call in calls.values():
            call()
    assert [request.url.path for request in seen] == list(calls)
    for request in seen:
        assert request.headers.get("Idempotency-Key") == key
        assert request.headers["X-Api-Key"] == "key"
    assert seen[1].headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert json.loads(seen[5].content) == {"name": "Legal"}


def test_resource_creation_rejects_an_invalid_key_before_io() -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        for call in _keyed_creates(client, " padded").values():
            with pytest.raises(ValidationError, match="idempotency_key"):
                call()
    assert not seen


def test_template_estimate_takes_the_creation_arguments() -> None:
    seen: list[httpx.Request] = []
    roles = [{"role_id": "r", "email": "signer@example.com", "name": "Example", "step": 1}]
    options = {
        "name": "Example.pdf",
        "tags": ["Contracts"],
        "max_total_credits": 2,
        "editor_fields": [
            {"field_id": "a", "value": "text"},
            {"field_id": "b", "value": 1.5},
            {"field_id": "c", "value": True},
        ],
    }
    with recording_client({"id": "created"}, seen) as client:
        client.documents.create_from_template("tpl", roles, options)
        client.documents.estimate_cost_from_template("tpl", roles, options=options)
        client.documents.estimate_cost_from_template(
            "tpl",
            [{"role_id": "r"}],
            require_signature_image=False,
            options={"require_signature_image": True},
        )
    assert json.loads(seen[0].content) == json.loads(seen[1].content)
    assert json.loads(seen[0].content) == {**options, "signers": roles}
    assert json.loads(seen[2].content)["require_signature_image"] is False


@pytest.mark.parametrize("value", ["", False, None, [], {}, float("nan"), float("inf")])
def test_editor_field_values_are_validated(value: Any) -> None:
    seen: list[httpx.Request] = []
    options = {"editor_fields": [{"field_id": "a", "value": value}]}
    with recording_client({}, seen) as client:
        with pytest.raises(ValidationError, match="editor_fields"):
            client.documents.create_from_template("tpl", [{"role_id": "r", "id": "s"}], options)
    assert not seen


def test_signer_update_cancels_previous_links() -> None:
    seen: list[httpx.Request] = []
    body = {"email": "new@example.com", "cancel_previous_links": True}
    with recording_client({"id": "s"}, seen) as client:
        client.signers.update("s", body)
        for invalid in (1, "true"):
            with pytest.raises(ValidationError, match="cancel_previous_links"):
                client.signers.update("s", {"cancel_previous_links": invalid})
        with pytest.raises(ValidationError, match="Unknown signer fields"):
            client.signers.create({"full_name": "Example", "cancel_previous_links": True})
    assert [json.loads(request.content) for request in seen] == [body]


def test_account_brand_colors() -> None:
    seen: list[httpx.Request] = []
    with recording_client({"id": "acc"}, seen) as client:
        client.accounts.create("Acme", primary_color="aabbcc")
        client.accounts.update({"primary_color": None, "secondary_color": "112233", "name": None})
        for invalid in ("#aabbcc", "red", "", 112233, "aabbcc\n"):
            with pytest.raises(ValidationError, match="primary_color"):
                client.accounts.update({"primary_color": invalid})
            with pytest.raises(ValidationError, match="primary_color"):
                client.accounts.create("Acme", primary_color=invalid)  # type: ignore[arg-type]
    assert [json.loads(request.content) for request in seen] == [
        {"name": "Acme", "primary_color": "aabbcc"},
        {"primary_color": None, "secondary_color": "112233"},
    ]
