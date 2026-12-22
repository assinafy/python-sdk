from __future__ import annotations

import ipaddress
import math
import re
import ssl
from types import TracebackType
from typing import Any

import httpx

from ._version import __version__
from .errors import AssinafyError, ValidationError
from .resources.accounts import AccountResource
from .resources.assignments import AssignmentResource, build_assignment_payload
from .resources.contracts import ContractResource
from .resources.documents import DocumentResource
from .resources.embed import EmbedResource
from .resources.envelopes import EnvelopeResource
from .resources.fields import FieldResource
from .resources.oauth import OAuthResource
from .resources.scheduled_sends import ScheduledSendResource
from .resources.signer_documents import SignerDocumentResource
from .resources.signers import SignerResource
from .resources.tags import TagResource
from .resources.teams import TeamResource
from .resources.templates import TemplateResource
from .resources.users import UserResource
from .resources.webhooks import WebhookResource
from .support.webhook_verifier import WebhookVerifier
from .types import Logger
from .utils import build_signer_payload, create_noop_logger, validate_wait_options

_DEFAULT_BASE_URL = "https://api.assinafy.com.br/v1"
_USER_AGENT = f"Assinafy-Python-SDK/v{__version__}"
_NO_CLIENT_AUTH_OPERATIONS = frozenset(
    {
        ("GET", ".well-known/oauth-authorization-server"),
        ("GET", ".well-known/oauth-protected-resource"),
        ("GET", "sign"),
        ("GET", "sign/logo"),
        ("GET", "sign/theme"),
        ("GET", "signers/self"),
        ("GET", "signers/identity-verification"),
        ("GET", "signers/workflow"),
        # Published as credential-free; the SDK has no methods for them, but raw
        # requests through get_http_client() must not carry workspace credentials.
        ("POST", "authentication/mfa/verify"),
        ("POST", "authentication/social-login"),
        ("POST", "login"),
        ("POST", "oauth/revoke"),
        ("POST", "oauth/token"),
        ("POST", "signature"),
        ("POST", "sign/certified-copy"),
        ("POST", "signers/approve"),
        ("POST", "signers/handoff"),
        ("POST", "signers/identity-verification"),
        ("POST", "verify"),
        ("PUT", "authentication/request-password-reset"),
        ("PUT", "authentication/reset-password"),
        ("PUT", "signers/accept-terms"),
        ("PUT", "signers/documents/decline-multiple"),
        ("PUT", "signers/documents/sign-multiple"),
        ("PUT", "signers/language"),
        ("PUT", "signers/stop-reminders"),
    }
)
_NO_CLIENT_AUTH_OPERATION_PATTERNS = tuple(
    (method, re.compile(pattern))
    for method, pattern in (
        ("GET", r"documents/[^/]+/verify"),
        ("GET", r"public/documents/[^/]+"),
        ("GET", r"signature/[^/]+"),
        ("GET", r"signers/downloads/[^/]+(?:/pades)?"),
        ("GET", r"signers/[^/]+/document"),
        ("GET", r"signers/[^/]+/documents/[^/]+/download/[^/]+"),
        ("POST", r"documents/[^/]+/assignments/(?!estimate-cost$)[^/]+"),
        ("POST", r"embed/sessions/[^/]+/exchange"),
        ("POST", r"signers/downloads/[^/]+/resend"),
        ("PUT", r"documents/[^/]+/assignments/[^/]+/reject"),
        ("PUT", r"documents/[^/]+/signers/confirm-data"),
        ("PUT", r"public/documents/[^/]+/send-token"),
    )
)
# Operations whose only accepted credential is a caller-supplied bearer token: the
# client's workspace API key would answer for the wrong identity, so it is dropped
# while the per-request ``Authorization`` header is left in place.
_BEARER_ONLY_OPERATIONS = frozenset({("GET", "oauth/userinfo")})
# A request carrying a signer access code authenticates with that code alone, whatever
# its route: signer-document listing/search and field validation also accept workspace
# credentials, which are sent only by the explicit ``*_as_workspace`` methods.
_SIGNER_ACCESS_CODE_PARAM = "signer-access-code"


def _normalized_path(path: str) -> str:
    """Resolve empty, ``.`` and ``..`` segments of a decoded path, as a server would.

    ``login/``, ``v1//login`` and ``v1/%2e%2e/v1/login`` then match the credential-free
    ``login`` operation, so no spelling of such a route carries workspace credentials.
    """
    segments: list[str] = []
    for segment in path.split("/"):
        if segment == "..":
            if segments:
                segments.pop()
        elif segment not in ("", "."):
            segments.append(segment)
    return "/".join(segments)


class AssinafyClient:
    """Top-level entry point for the Assinafy API.

    All resources hang off this client (``client.documents``, ``client.signers``,
    etc.). The client is synchronous, backed by ``httpx.Client``, and is safe to
    use as a context manager. The one exception is :meth:`oauth`, a factory
    rather than an attribute because it needs OAuth application credentials.

    Args:
        api_key: API key sent as the ``X-Api-Key`` header. Preferred.
        token: OAuth 2.1 access token sent as ``Authorization: Bearer ...``,
            obtained through :meth:`oauth`. Used when ``api_key`` is not provided.
        account_id: Workspace/account ID used as the default for account-scoped
            methods (e.g. ``documents.list``). May be overridden per call.
        base_url: API base URL. Defaults to ``https://api.assinafy.com.br/v1``.
            It must carry only scheme, host, port, and path: embedded credentials
            (``user:pass@``), a query string, or a fragment are rejected.
            Plaintext ``http://`` is rejected for every non-loopback host,
            because API keys, bearer tokens, signer access codes and OAuth
            client secrets would otherwise travel unencrypted.
        webhook_secret: Webhook endpoint signing secret (``whsec_...``) used by
            :attr:`webhook_verifier`; see :meth:`WebhookVerifier.verify_delivery`.
        timeout: Per-request timeout in seconds.
        logger: Optional ``Logger``-shaped object (``debug``/``info``/``warning``
            /``error`` methods). Defaults to a no-op logger.
    """

    def __init__(
        self,
        api_key: str | None = None,
        token: str | None = None,
        account_id: str | None = None,
        base_url: str | None = None,
        webhook_secret: str | None = None,
        timeout: float = 30.0,
        logger: Logger | None = None,
    ) -> None:
        self._logger: Logger = logger if logger is not None else create_noop_logger()

        for name, value in (("api_key", api_key), ("token", token), ("account_id", account_id)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValidationError(f"{name} must be a non-empty string")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValidationError("timeout must be a positive number")

        resolved_base_url = _DEFAULT_BASE_URL if base_url is None else base_url
        if not isinstance(resolved_base_url, str) or not resolved_base_url.strip():
            raise ValidationError("base_url must be a non-empty HTTP(S) URL")
        try:
            parsed_base_url = httpx.URL(resolved_base_url)
        except (TypeError, httpx.InvalidURL):
            raise ValidationError("base_url must be a non-empty HTTP(S) URL") from None
        if parsed_base_url.scheme not in {"http", "https"} or not parsed_base_url.host:
            raise ValidationError("base_url must be a non-empty HTTP(S) URL")
        if parsed_base_url.userinfo:
            raise ValidationError(
                "base_url must not embed credentials; pass api_key or token instead"
            )
        if parsed_base_url.query or parsed_base_url.fragment:
            raise ValidationError("base_url must not contain a query string or fragment")
        if parsed_base_url.scheme == "http" and not _is_loopback_host(parsed_base_url.host):
            raise ValidationError(
                "base_url must use https; plaintext http is allowed only for loopback hosts, "
                "because signer access codes and OAuth client secrets are sent even when no "
                "api_key or token is configured"
            )
        self._base_path = _normalized_path(parsed_base_url.path)
        self._base_origin = (parsed_base_url.scheme, parsed_base_url.host, parsed_base_url.port)

        headers: dict[str, str] = {
            "Accept": "*/*",
            "User-Agent": _USER_AGENT,
        }
        if api_key:
            headers["X-Api-Key"] = api_key
        elif token:
            headers["Authorization"] = f"Bearer {token}"

        # httpx's default context (certifi, SSL_CERT_FILE/DIR), refusing TLS 1.0 and 1.1.
        tls = httpx.create_ssl_context()
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self._http = httpx.Client(
            base_url=resolved_base_url.rstrip("/") + "/",
            timeout=timeout,
            verify=tls,
            headers=headers,
            event_hooks={"request": [self._prepare_request]},
        )

        self.accounts = AccountResource(self._http, account_id, self._logger)
        self.users = UserResource(self._http, account_id, self._logger)
        self.documents = DocumentResource(self._http, account_id, self._logger)
        self.embed = EmbedResource(self._http, account_id, self._logger)
        self.envelopes = EnvelopeResource(self._http, account_id, self._logger)
        self.scheduled_sends = ScheduledSendResource(self._http, account_id, self._logger)
        self.contracts = ContractResource(self._http, account_id, self._logger)
        self.signers = SignerResource(self._http, account_id, self._logger)
        self.signer_documents = SignerDocumentResource(self._http, account_id, self._logger)
        self.assignments = AssignmentResource(self._http, account_id, self._logger)
        self.webhooks = WebhookResource(self._http, account_id, self._logger)
        self.templates = TemplateResource(self._http, account_id, self._logger)
        self.tags = TagResource(self._http, account_id, self._logger)
        self.teams = TeamResource(self._http, account_id, self._logger)
        self.fields = FieldResource(self._http, account_id, self._logger)
        self.webhook_verifier = WebhookVerifier(webhook_secret)

    def upload_and_request_signatures(
        self,
        source: dict[str, Any],
        signers: list[dict[str, Any]],
        message: str | None = None,
        wait_for_ready: bool = True,
        wait_timeout: float = 30.0,
        wait_poll_interval: float = 2.0,
        expires_at: str | int | float | None = None,
        copy_receivers: list[str] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """Upload a document, create signers, and start a virtual signature workflow.

        Convenience helper that chains three documented endpoints:

        1. ``POST /accounts/{account_id}/documents`` to upload the PDF, DOC,
           DOCX or ODT file (the API converts the latter to PDF)
        2. ``POST /accounts/{account_id}/signers`` for each signer dict
        3. ``POST /documents/{document_id}/assignments`` with ``method=virtual``

        The three calls are not transactional: if signer creation or assignment
        creation fails partway through, the uploaded document and any signers
        already created are left in place (no automatic rollback). Every
        :class:`AssinafyError` raised after the upload carries ``document_id``
        and the ``signer_ids`` created so far in its ``context``, so the caller
        can delete the orphans or retry the remaining steps.

        Args:
            source: Either ``{"file_path": "..."}`` or
                ``{"buffer": b"...", "file_name": "..."}``.
            signers: List of signer payloads with ``full_name`` and at least one
                of ``email`` or ``whatsapp_phone_number``. Email is preferred
                when both are present; otherwise the assignment uses WhatsApp
                for verification and notification. WhatsApp requires account
                availability and consumes credits; use
                :meth:`AssignmentResource.estimate_cost` before sending when
                cost must be known.
            message: Optional message included in signer notifications.
            wait_for_ready: If ``True`` (default), poll ``documents.get`` until
                the document leaves ``uploaded`` / ``metadata_processing``.
            wait_timeout: Forwarded to ``documents.wait_until_ready`` when
                ``wait_for_ready`` is ``True``.
            wait_poll_interval: Forwarded to ``documents.wait_until_ready`` when
                ``wait_for_ready`` is ``True``.
            expires_at: Optional ISO 8601 expiration or Unix seconds. The server
                treats zero and empty text as no expiration.
            copy_receivers: Optional signer IDs that receive a copy of the
                completed document.
            account_id: Override the client's default account ID for this call.

        Returns:
            A mapping with ``document`` using the complete
            :class:`DocumentResource` shape, ``assignment`` using the complete
            :class:`AssignmentResource` shape, and ``signer_ids`` as the exact
            list of created signer ID strings.
        """
        if (
            not isinstance(signers, list)
            or not signers
            or any(not isinstance(signer, dict) for signer in signers)
        ):
            raise ValidationError("At least one signer is required")
        if not isinstance(wait_for_ready, bool):
            raise ValidationError("wait_for_ready must be boolean")

        validated_signers = [
            build_signer_payload(signer, require_full_name=True) for signer in signers
        ]
        assignment_signers: list[dict[str, Any]] = []
        for signer in validated_signers:
            if signer.get("email"):
                channel = "Email"
            elif signer.get("whatsapp_phone_number"):
                channel = "Whatsapp"
            else:
                raise ValidationError("Each signer requires email or whatsapp_phone_number")
            assignment_signers.append(
                {
                    # Distinct placeholders, replaced by the created IDs below.
                    "id": f"pending-{len(assignment_signers)}",
                    "verification_method": channel,
                    "notification_methods": [channel],
                }
            )
        assignment_payload = build_assignment_payload(
            {
                "method": "virtual",
                "signers": assignment_signers,
                "message": message,
                "expires_at": expires_at,
                "copy_receiver_ids": copy_receivers,
            }
        )
        if wait_for_ready:
            validate_wait_options(wait_timeout, wait_poll_interval)

        self._logger.info("Starting upload + signature workflow", {"signer_count": len(signers)})

        document = self.documents.upload(source, account_id)
        document_id = _response_id(document, "Document upload")
        signer_ids: list[str] = []
        try:
            if wait_for_ready:
                document = self.documents.wait_until_ready(
                    document_id, timeout=wait_timeout, poll_interval=wait_poll_interval
                )
                document_id = _response_id(document, "Document readiness")

            for signer in validated_signers:
                signer_ids.append(
                    _response_id(self.signers.create(signer, account_id), "Signer creation")
                )

            assignment_payload["signers"] = [
                {**signer, "id": signer_id}
                for signer, signer_id in zip(assignment_signers, signer_ids, strict=True)
            ]

            assignment = self.assignments.create(document_id, assignment_payload)
        except AssinafyError as exc:
            exc.context.update({"document_id": document_id, "signer_ids": signer_ids})
            raise
        self._logger.info("Upload + signature workflow completed", {"document_id": document_id})
        return {"document": document, "assignment": assignment, "signer_ids": signer_ids}

    def oauth(self, client_id: str, client_secret: str | None = None) -> OAuthResource:
        """Build the marketplace :class:`OAuthResource` for an OAuth application.

        OAuth is for applications acting on **someone else's** workspace with
        that person's permission. Automating your own workspace needs none of it:
        keep using ``api_key``.

        Unlike the other resources this is a method rather than an attribute,
        because it needs the application credentials issued in the Assinafy app
        under **Settings → OAuth applications**. A client configured with no
        credentials at all is enough for the whole flow up to the token
        exchange.

        Args:
            client_id: The application's public ``client_id``.
            client_secret: Confidential applications only; public applications
                authenticate with PKCE alone and are never issued a secret.

        Example::

            oauth = AssinafyClient().oauth("client-id", "client-secret")
            start = oauth.start_authorization(
                "https://myapp.example/oauth/callback",
                ["documents:read", "documents:write", "offline_access"],
            )
        """
        return OAuthResource(self._http, client_id, client_secret, self._logger)

    def get_http_client(self) -> httpx.Client:
        """Return the underlying ``httpx.Client``. Useful for advanced use only."""
        return self._http

    def _prepare_request(self, request: httpx.Request) -> None:
        """Apply the SDK identity and protect client credentials."""
        request.headers["User-Agent"] = _USER_AGENT
        path = _normalized_path(request.url.path)
        base = self._base_path
        in_base_path = not base or path == base or path.startswith(f"{base}/")
        if base and in_base_path:
            path = path[len(base) + 1 :]
        operation = (request.method, path)
        in_api = (
            request.url.scheme,
            request.url.host,
            request.url.port,
        ) == self._base_origin and in_base_path
        if (
            in_api
            and operation in _BEARER_ONLY_OPERATIONS
            and _SIGNER_ACCESS_CODE_PARAM not in request.url.params
        ):
            request.headers.pop("X-Api-Key", None)
            return
        if (
            not in_api
            or _SIGNER_ACCESS_CODE_PARAM in request.url.params
            or operation in _NO_CLIENT_AUTH_OPERATIONS
            or any(
                method == request.method and pattern.fullmatch(path)
                for method, pattern in _NO_CLIENT_AUTH_OPERATION_PATTERNS
            )
        ):
            request.headers.pop("X-Api-Key", None)
            request.headers.pop("Authorization", None)

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._http.close()

    def __enter__(self) -> AssinafyClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _is_loopback_host(host: str) -> bool:
    """True when plaintext traffic to ``host`` cannot leave the local machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _response_id(payload: dict[str, Any], operation: str) -> str:
    resource_id = payload.get("id")
    if not isinstance(resource_id, str) or not resource_id:
        raise AssinafyError(f"{operation}: API response is missing a resource ID")
    return resource_id
