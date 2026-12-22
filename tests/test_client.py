import json
import ssl

import httpx
import pytest

from assinafy import __version__
from assinafy.client import AssinafyClient
from assinafy.errors import ApiError, AssinafyError, ValidationError
from assinafy.resources.oauth import OAuthResource


class TestAssinafyClient:
    def test_allows_public_client_without_credentials(self) -> None:
        client = AssinafyClient(account_id="acc")
        assert "X-Api-Key" not in client.get_http_client().headers
        assert "Authorization" not in client.get_http_client().headers
        client.close()

    def test_accepts_api_key_credentials(self) -> None:
        client = AssinafyClient(api_key="k", account_id="acc")
        assert client.documents is not None
        assert client.embed is not None
        assert client.envelopes is not None
        assert client.signers is not None
        assert client.assignments is not None
        assert client.webhooks is not None
        assert client.fields is not None
        assert client.tags is not None
        assert client.signer_documents is not None
        assert client.webhook_verifier is not None
        client.close()

    def test_requires_tls_1_2_or_newer_with_certificate_verification(self) -> None:
        client = AssinafyClient(api_key="k")
        context = client.get_http_client()._transport._pool._ssl_context  # type: ignore[attr-defined]
        assert context.minimum_version == ssl.TLSVersion.TLSv1_2
        assert context.verify_mode == ssl.CERT_REQUIRED
        client.close()

    def test_accepts_legacy_token_credentials(self) -> None:
        client = AssinafyClient(token="t", account_id="acc")
        assert client.documents is not None
        client.close()

    def test_api_key_takes_precedence_when_both_credentials_are_provided(self) -> None:
        client = AssinafyClient(api_key="key", token="token")
        assert client.get_http_client().headers["X-Api-Key"] == "key"
        assert "Authorization" not in client.get_http_client().headers
        client.close()

    def test_rejects_blank_credentials(self) -> None:
        with pytest.raises(ValidationError, match="api_key"):
            AssinafyClient(api_key="   ")
        with pytest.raises(ValidationError, match="account_id"):
            AssinafyClient(account_id="   ")

    def test_constructor_accepts_kwargs_dict(self) -> None:
        client = AssinafyClient(**{"api_key": "k", "account_id": "acc", "webhook_secret": "s"})
        assert client.documents is not None
        client.close()

    def test_sends_x_api_key_header_when_api_key_provided(self) -> None:
        client = AssinafyClient(api_key="my-key", account_id="acc")
        assert client.get_http_client().headers["X-Api-Key"] == "my-key"
        assert (
            client.get_http_client().headers["User-Agent"] == f"Assinafy-Python-SDK/v{__version__}"
        )
        client.close()

    @pytest.mark.parametrize(
        "base_url",
        ["https://api.assinafy.com.br/v1", "https://api.example.test/v1"],
    )
    def test_every_request_uses_versioned_sdk_user_agent(self, base_url: str) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"status": 200, "data": {}})

        client = AssinafyClient(api_key="secret", account_id="acc", base_url=base_url)
        client._http._transport = httpx.MockTransport(handler)
        client.get_http_client().headers["User-Agent"] = "overridden"
        client.get_http_client().get("accounts/acc", headers={"User-Agent": "also-overridden"})
        client.get_http_client().get("public/documents/doc")

        assert [request.headers["User-Agent"] for request in requests] == [
            f"Assinafy-Python-SDK/v{__version__}",
            f"Assinafy-Python-SDK/v{__version__}",
        ]
        client.close()

    def test_does_not_set_global_content_type_header(self) -> None:
        client = AssinafyClient(api_key="my-key", account_id="acc")
        assert "Content-Type" not in client.get_http_client().headers
        assert client.get_http_client().headers["Accept"] == "*/*"
        client.close()

    def test_sends_bearer_authorization_when_only_token_provided(self) -> None:
        client = AssinafyClient(token="legacy", account_id="acc")
        assert client.get_http_client().headers["Authorization"] == "Bearer legacy"
        client.close()

    @pytest.mark.parametrize(
        "credentials",
        [{"api_key": "secret"}, {"token": "secret"}],
    )
    def test_omits_client_credentials_from_public_and_signer_routes(
        self, credentials: dict[str, str]
    ) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"status": 200, "data": {}})

        client = AssinafyClient(account_id="acc", **credentials)
        client._http._transport = httpx.MockTransport(handler)
        http = client.get_http_client()
        public_routes = [
            ("POST", "login"),
            ("PUT", "authentication/request-password-reset"),
            ("PUT", "authentication/reset-password"),
            ("POST", "authentication/mfa/verify"),
            ("POST", "authentication/social-login"),
            ("GET", "documents/hash/verify"),
            ("GET", "public/documents/doc"),
            ("PUT", "public/documents/doc/send-token"),
            ("GET", "signers/self"),
            ("GET", "signers/identity-verification"),
            ("GET", "signers/workflow"),
            ("POST", "signers/approve"),
            ("POST", "signers/handoff"),
            ("POST", "signers/identity-verification"),
            ("GET", "signers/signer/document"),
            ("GET", "sign"),
            ("GET", "sign/theme"),
            ("GET", "sign/logo"),
            ("POST", "sign/certified-copy"),
            ("POST", "embed/sessions/session-token/exchange"),
            ("GET", "signers/downloads/download-token"),
            ("GET", "signers/downloads/download-token/pades"),
            ("POST", "signers/downloads/download-token/resend"),
            ("POST", "documents/doc/assignments/assignment"),
            ("PUT", "documents/doc/assignments/assignment/reject"),
            ("PUT", "signers/documents/sign-multiple"),
            ("PUT", "signers/documents/decline-multiple"),
            ("POST", "verify"),
            ("PUT", "documents/doc/signers/confirm-data"),
            ("PUT", "signers/accept-terms"),
            ("PUT", "signers/stop-reminders"),
            ("PUT", "signers/language"),
            ("POST", "signature"),
            ("GET", "signature/signature"),
            ("GET", "signers/signer/documents/doc/download/original"),
            ("POST", "oauth/token"),
            ("POST", "oauth/revoke"),
            # Non-canonical spellings of credential-free routes.
            ("POST", "login/"),
            ("POST", "https://api.assinafy.com.br/v1//login"),
            ("GET", "sign/"),
            ("GET", "https://api.assinafy.com.br/%2e%2e/v1/signers/workflow"),
            ("GET", "documents/hash/verify/"),
            ("POST", "https://api.assinafy.com.br/v1/%2e%2e/v1/login"),
            ("POST", "sign/%2e%2e/login"),
        ]
        for method, path in public_routes:
            http.request(method, path)
        signer_code_routes = [
            ("GET", "signers/signer/documents"),
            ("GET", "signers/signer/documents/search"),
            ("POST", "accounts/acc/fields/field/validate"),
            ("POST", "accounts/acc/fields/validate-multiple"),
        ]
        for method, path in signer_code_routes:
            http.request(method, path, params={"signer-access-code": "code"})
        public_routes += signer_code_routes
        http.get("https://other.example.test/accounts/acc")
        http.get("https://api.assinafy.com.br/outside-v1")
        http.post("documents/doc/assignments/estimate-cost")
        http.put("documents/doc/assignments/assignment/signers/signer/resend")
        http.put("documents/doc/assignments/assignment/reset-expiration")
        http.put("documents/doc/cancel")
        for method, path in signer_code_routes:
            http.request(method, path)
        http.get("accounts/acc")

        credential_header = "X-Api-Key" if "api_key" in credentials else "Authorization"
        for request in requests[: len(public_routes)]:
            assert credential_header not in request.headers, request.url.path
            assert request.headers["User-Agent"] == f"Assinafy-Python-SDK/v{__version__}"
        assert credential_header not in requests[len(public_routes)].headers
        assert credential_header not in requests[len(public_routes) + 1].headers
        for request in requests[len(public_routes) + 2 :]:
            assert credential_header in request.headers, request.url.path
        client.close()

    def test_userinfo_drops_the_api_key_but_keeps_a_supplied_bearer_token(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"sub": "user"})

        client = AssinafyClient(api_key="workspace-key", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)
        client.get_http_client().get(
            "oauth/userinfo", headers={"Authorization": "Bearer oauth-access-token"}
        )

        assert "X-Api-Key" not in requests[0].headers
        assert requests[0].headers["Authorization"] == "Bearer oauth-access-token"
        client.close()

    def test_signer_code_always_suppresses_bearer_even_on_userinfo(self) -> None:
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(403)

        with AssinafyClient(token="workspace-token") as client:
            client._http._transport = httpx.MockTransport(handler)
            client.get_http_client().get(
                "oauth/userinfo", params={"signer-access-code": "synthetic-code"}
            )
        assert "Authorization" not in seen[0].headers
        assert "X-Api-Key" not in seen[0].headers

    def test_oauth_factory_returns_a_resource_bound_to_the_shared_transport(self) -> None:
        client = AssinafyClient(api_key="k", account_id="acc")

        oauth = client.oauth("client-id", "client-secret")

        assert isinstance(oauth, OAuthResource)
        assert oauth._http is client.get_http_client()
        client.close()

    def test_strips_trailing_slash_from_base_url(self) -> None:
        client = AssinafyClient(
            api_key="k",
            account_id="acc",
            base_url="https://api.example.test/v1/",
        )
        base_url_str = str(client.get_http_client().base_url).rstrip("/")
        assert base_url_str == "https://api.example.test/v1"
        client.close()

    @pytest.mark.parametrize("base_url", ["", "   ", "ftp://example.com", "https:///v1"])
    def test_rejects_invalid_explicit_base_url(self, base_url: str) -> None:
        with pytest.raises(ValidationError, match="base_url"):
            AssinafyClient(base_url=base_url)

    @pytest.mark.parametrize(
        ("base_url", "message"),
        [
            ("https://user:pw@api.assinafy.com.br/v1", "must not embed credentials"),
            ("https://user@api.assinafy.com.br/v1", "must not embed credentials"),
            ("https://api.assinafy.com.br/v1?x=1", "query string or fragment"),
            ("https://api.assinafy.com.br/v1#frag", "query string or fragment"),
        ],
    )
    def test_rejects_base_url_with_credentials_query_or_fragment(
        self, base_url: str, message: str
    ) -> None:
        """Embedded userinfo would replace SDK auth with HTTP Basic; a query or
        fragment silently glues the request path into the wrong URL component."""
        with pytest.raises(ValidationError, match=message):
            AssinafyClient(api_key="k", account_id="acc", base_url=base_url)
        with pytest.raises(ValidationError, match=message):
            AssinafyClient(base_url=base_url)

    @pytest.mark.parametrize(
        "credentials",
        [{"api_key": "secret"}, {"token": "secret"}, {}],
    )
    def test_rejects_plaintext_http_base_url_for_non_loopback_hosts(
        self, credentials: dict[str, str]
    ) -> None:
        """A credential-free client still sends signer access codes and OAuth client
        secrets, so plaintext http off the loopback interface is refused whether or not
        api_key is set."""
        with pytest.raises(ValidationError, match="must use https"):
            AssinafyClient(
                account_id="acc", base_url="http://api.assinafy.com.br/v1", **credentials
            )
        with pytest.raises(ValidationError, match="must use https"):
            AssinafyClient(base_url="http://mock.internal.test/v1", **credentials)

    @pytest.mark.parametrize(
        "base_url",
        [
            "http://localhost:8080/v1",
            "http://LOCALHOST:8080/v1",
            "http://127.0.0.1:8080/v1",
            "http://127.0.0.2:8080/v1",
            "http://[::1]:8080/v1",
        ],
    )
    def test_allows_plaintext_http_for_loopback_hosts(self, base_url: str) -> None:
        with AssinafyClient(api_key="k", account_id="acc", base_url=base_url) as client:
            assert client.documents is not None

    def test_allows_plaintext_http_for_loopback_without_credentials(self) -> None:
        with AssinafyClient(base_url="http://127.0.0.1:8080/v1") as client:
            assert client.documents is not None

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"api_key": ""}, "api_key"),
            ({"token": ""}, "token"),
            ({"account_id": ""}, "account_id"),
            ({"timeout": 0}, "timeout"),
            ({"timeout": True}, "timeout"),
        ],
    )
    def test_rejects_invalid_constructor_values(
        self, kwargs: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValidationError, match=message):
            AssinafyClient(**kwargs)  # type: ignore[arg-type]

    def test_context_manager_closes_client(self) -> None:
        with AssinafyClient(api_key="k", account_id="acc") as client:
            assert client.documents is not None

    def test_upload_and_request_signatures_requires_signers(self) -> None:
        client = AssinafyClient(api_key="k", account_id="acc")
        with pytest.raises(ValidationError, match="At least one signer"):
            client.upload_and_request_signatures(
                source={"file_path": "contract.pdf"},
                signers=[],
            )
        client.close()

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"signers": [{"full_name": "Valid"}, {"full_name": "Bad", "email": "bad"}]},
            {"signers": [{"full_name": "No contact"}]},
            {"signers": [{"full_name": "Valid"}], "message": 1},
            {"signers": [{"full_name": "Valid"}], "expires_at": 1},
            {"signers": [{"full_name": "Valid"}], "copy_receivers": [1]},
            {"signers": [{"full_name": "Valid"}], "wait_timeout": 0},
            {"signers": [{"full_name": "Valid"}], "wait_for_ready": "yes"},
        ],
    )
    def test_upload_and_request_signatures_preflights_before_writes(
        self, kwargs: dict[str, object]
    ) -> None:
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(500)

        client = AssinafyClient(api_key="k", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)
        with pytest.raises(ValidationError):
            client.upload_and_request_signatures(
                source={"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
                **kwargs,  # type: ignore[arg-type]
            )
        assert calls == []
        client.close()

    def test_upload_and_request_signatures_rejects_malformed_resource_response(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/documents"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "doc-1"}})
            assert request.method == "GET" and request.url.path.endswith("/documents/doc-1")
            return httpx.Response(
                200,
                json={"status": 200, "data": {"status": "metadata_ready"}},
            )

        client = AssinafyClient(api_key="k", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)

        with pytest.raises(AssinafyError, match="missing a resource ID"):
            client.upload_and_request_signatures(
                source={"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
                signers=[{"full_name": "John Doe", "email": "john@example.com"}],
                wait_timeout=1.0,
                wait_poll_interval=0.01,
            )
        client.close()

    def test_upload_and_request_signatures_reports_orphans_on_failure(self) -> None:
        """A mid-workflow failure must hand back the IDs already created, or the
        caller has no way to delete the orphaned document and signers."""

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if request.method == "POST" and path.endswith("/documents"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "doc-1"}})
            if request.method == "POST" and path.endswith("/signers"):
                if b"first@example.com" in request.content:
                    return httpx.Response(200, json={"status": 200, "data": {"id": "signer-1"}})
                return httpx.Response(500, json={"status": 500, "message": "boom"})
            raise AssertionError(f"unexpected call {request.method} {path}")

        client = AssinafyClient(api_key="k", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)

        with pytest.raises(AssinafyError) as excinfo:
            client.upload_and_request_signatures(
                source={"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
                signers=[
                    {"full_name": "First", "email": "first@example.com"},
                    {"full_name": "Second", "email": "second@example.com"},
                ],
                wait_for_ready=False,
            )
        assert excinfo.value.context["document_id"] == "doc-1"
        assert excinfo.value.context["signer_ids"] == ["signer-1"]
        client.close()

    def test_upload_and_request_signatures_chains_all_three_calls(self) -> None:
        calls: list[str] = []
        assignment_body: dict[str, object] | None = None

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal assignment_body
            calls.append(f"{request.method} {request.url.path}")
            if request.method == "POST" and request.url.path.endswith("/documents"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "doc-1"}})
            if request.method == "GET" and request.url.path.endswith("/documents/doc-1"):
                return httpx.Response(
                    200,
                    json={
                        "status": 200,
                        "data": {"id": "doc-1", "status": "metadata_ready"},
                    },
                )
            if request.method == "POST" and request.url.path.endswith("/signers"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "signer-1"}})
            if request.method == "POST" and request.url.path.endswith("/assignments"):
                assignment_body = json.loads(request.content)
                return httpx.Response(200, json={"status": 200, "data": {"id": "assignment-1"}})
            raise AssertionError(f"unexpected request: {request.method} {request.url}")

        client = AssinafyClient(api_key="k", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)

        result = client.upload_and_request_signatures(
            source={"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
            signers=[{"full_name": "John Doe", "email": "john@example.com"}],
            wait_for_ready=True,
            wait_timeout=1.0,
            wait_poll_interval=0.01,
        )

        assert result["document"]["id"] == "doc-1"
        assert result["document"]["status"] == "metadata_ready"
        assert result["assignment"]["id"] == "assignment-1"
        assert result["signer_ids"] == ["signer-1"]
        assert assignment_body == {
            "method": "virtual",
            "signers": [
                {
                    "id": "signer-1",
                    "verification_method": "Email",
                    "notification_methods": ["Email"],
                }
            ],
        }
        assert any(c.endswith("/documents") for c in calls)
        assert any(c.endswith("/signers") for c in calls)
        assert any(c.endswith("/assignments") for c in calls)
        client.close()

    def test_upload_and_request_signatures_uses_whatsapp_for_phone_only_signer(self) -> None:
        assignment_body: dict[str, object] | None = None

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal assignment_body
            if request.url.path.endswith("/documents"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "doc-1"}})
            if request.url.path.endswith("/signers"):
                return httpx.Response(200, json={"status": 200, "data": {"id": "signer-1"}})
            if request.url.path.endswith("/assignments"):
                assignment_body = json.loads(request.content)
                return httpx.Response(200, json={"status": 200, "data": {"id": "assignment-1"}})
            raise AssertionError(f"unexpected request: {request.method} {request.url}")

        client = AssinafyClient(api_key="k", account_id="acc")
        client._http._transport = httpx.MockTransport(handler)
        client.upload_and_request_signatures(
            source={"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
            signers=[{"full_name": "John Doe", "whatsapp_phone_number": "+5511999999999"}],
            wait_for_ready=False,
        )

        assert assignment_body == {
            "method": "virtual",
            "signers": [
                {
                    "id": "signer-1",
                    "verification_method": "Whatsapp",
                    "notification_methods": ["Whatsapp"],
                }
            ],
        }
        client.close()


def test_rate_limited_response_exposes_quota_and_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={
                "X-Rate-Limit-Limit": "120",
                "X-Rate-Limit-Remaining": "0",
                "X-Rate-Limit-Reset": "42",
                "Retry-After": "42",
            },
            json={"status": 429, "data": None, "message": "Too Many Requests"},
        )

    client = AssinafyClient(api_key="k", account_id="acc")
    client._http._transport = httpx.MockTransport(handler)
    with pytest.raises(ApiError) as exc_info:
        client.documents.list()
    client.close()

    err = exc_info.value
    assert err.status_code == 429
    assert (err.rate_limit_limit, err.rate_limit_remaining, err.rate_limit_reset) == (120, 0, 42)
    assert err.retry_after == 42


def test_api_error_without_rate_limit_headers_leaves_them_unset() -> None:
    err = ApiError.from_response(
        500, None, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}
    )
    assert err.retry_after is None
    assert err.rate_limit_limit is None
    assert ApiError("x", 400).rate_limit_remaining is None


def test_oversized_retry_after_preserves_the_api_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "9" * 5000},
            json={"status": 429, "message": "Too Many Requests", "data": None},
        )

    with AssinafyClient(account_id="account-id") as client:
        client._http._transport = httpx.MockTransport(handler)
        with pytest.raises(ApiError) as error:
            client.documents.list()
    assert error.value.status_code == 429
    assert error.value.retry_after is None


def test_invalid_base_url_does_not_expose_input_in_traceback() -> None:
    import traceback

    secret = "PRIVATE_PORT_VALUE"
    with pytest.raises(ValidationError) as caught:
        AssinafyClient(base_url=f"https://example.test:{secret}/v1")
    assert secret not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize(
    "base_url", ["https://h.example.test/api//v1", "https://h.example.test/api/v1/"]
)
def test_a_non_canonical_base_path_keeps_workspace_credentials(base_url: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": 200, "data": {}})

    with AssinafyClient(api_key="workspace-key", base_url=base_url) as client:
        client._http._transport = httpx.MockTransport(handler)
        client.get_http_client().get("accounts/acc")
        client.get_http_client().post("login")
    assert "X-Api-Key" in seen[0].headers
    assert "X-Api-Key" not in seen[1].headers


_API = "https://api.assinafy.com.br"


@pytest.mark.parametrize(
    ("url", "params", "sends_key"),
    [
        ("accounts/acc", None, True),
        ("accounts/acc//documents", None, True),
        (f"{_API}/v1/accounts/acc", None, True),
        ("https://API.assinafy.com.br/v1/accounts/acc", None, True),
        ("sign/%2E%2E/login", None, False),
        ("sign%2f..%2flogin", None, False),
        ("accounts/acc/../../login", None, False),
        (f"{_API}/v1/../v2/accounts/acc", None, False),
        (f"{_API}/v1/../.well-known/oauth-protected-resource", None, False),
        (f"{_API}:8443/v1/accounts/acc", None, False),
        ("http://api.assinafy.com.br/v1/accounts/acc", None, False),
        ("https://api.assinafy.com.br.example.test/v1/accounts/acc", None, False),
        ("accounts/acc", {"signer-access-code": "code"}, False),
        ("accounts/acc", [("signer-access-code", "a"), ("signer-access-code", "b")], False),
    ],
)
@pytest.mark.parametrize(
    ("credentials", "header", "value"),
    [
        ({"api_key": "workspace-key"}, "X-Api-Key", "workspace-key"),
        ({"token": "workspace-token"}, "Authorization", "Bearer workspace-token"),
    ],
)
def test_credential_scoping_by_request_shape(
    url: str,
    params: object,
    sends_key: bool,
    credentials: dict[str, str],
    header: str,
    value: str,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": 200, "data": {}})

    with AssinafyClient(account_id="acc", **credentials) as client:
        client._http._transport = httpx.MockTransport(handler)
        client.get_http_client().post(url, params=params)  # type: ignore[arg-type]
        client.get_http_client().post("accounts/acc")
    other = "Authorization" if header == "X-Api-Key" else "X-Api-Key"
    assert seen[0].headers.get(header) == (value if sends_key else None)
    assert other not in seen[0].headers
    # Stripping is per request: the client's next workspace call still carries the credential.
    assert seen[1].headers.get(header) == value
