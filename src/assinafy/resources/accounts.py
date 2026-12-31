from __future__ import annotations

import builtins
import mimetypes
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..errors import ValidationError
from ..types import DOCUMENT_RETENTION_PERIODS, NOTIFICATION_POLICY_CODES, DocumentRetentionPeriod
from ..utils import (
    clean_params,
    idempotency_headers,
    load_file_source,
    normalize_expand,
    stats_params,
    validate_boolean_preferences,
    validate_email,
)
from .base import BaseResource

_NOTIFICATION_SENDERS = frozenset({"User", "Account"})
_BRAND_COLORS = ("primary_color", "secondary_color")
_ACCOUNT_EXPANSIONS = frozenset({"signing_features"})
_ADDRESS_FIELDS = frozenset(
    {"line1", "line2", "house_number", "neighborhood", "city", "state", "postal_code"}
)
_CUSTOMER_FIELDS = frozenset(
    {
        "name",
        "taxpayer_id",
        "phone_number",
        "email",
        "municipal_inscription",
        "state_inscription",
        "company",
        "address",
    }
)


class AccountResource(BaseResource):
    """Workspace administration endpoints under ``/accounts``.

    Account-returning methods expose this complete unwrapped shape::

        {"resource": "account", "id": "account-id", "name": "Acme Inc.",
         "primary_color": "aabbcc", "secondary_color": "112233",
         "notification_sender_type": "User", "require_mfa": false, "roles": ["owner"],
         "is_delete_allowed": true, "created_at": "2026-06-03T03:54:16Z"}
    """

    def list(self) -> builtins.list[dict[str, Any]]:
        """``GET /accounts`` — list the authenticated user's workspaces.

        Example unwrapped response::

            [{"resource": "account", "id": "account-id", "name": "Acme Inc.",
              "primary_color": "aabbcc", "secondary_color": "112233",
              "notification_sender_type": "User", "require_mfa": false, "roles": ["owner"],
              "is_delete_allowed": true,
              "created_at": "2026-06-03T03:54:16Z"}]

        Request body: none. OAuth returns only the connected workspace and
        needs no particular scope. Use its ID for the connection's other calls.
        """
        return self._call_plain_list("Failed to list accounts", lambda: self._http.get("accounts"))

    def create(
        self,
        name: str,
        notification_sender_type: str | None = None,
        *,
        primary_color: str | None = None,
        secondary_color: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts`` — create a workspace.

        Sends ``{"name": "Acme"}`` and, when provided,
        ``primary_color``, ``secondary_color`` (six hexadecimal digits without
        ``#``) and ``notification_sender_type``: who signers see as the sender of this
        workspace's notifications. ``"User"`` (the default) shows the document
        owner's name; ``"Account"`` shows the workspace's name. It can also be
        set later with :meth:`update`. The authenticated user owns the new
        workspace. An additional workspace requires owning one with an active
        paid subscription or an active contract; otherwise the API answers
        ``403`` with code ``FreeWorkspaceLimit``. Returns the complete account
        payload documented on :class:`AccountResource`.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the workspace already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running.

        Example request body (JSON)::

            {"name": "Acme Inc.", "primary_color": "aabbcc",
             "secondary_color": "112233", "notification_sender_type": "User"}

        Example response (``data`` envelope unwrapped)::

            {"resource": "account", "id": "account-id", "name": "Acme Inc.",
             "primary_color": "aabbcc", "secondary_color": "112233",
             "notification_sender_type": "User", "require_mfa": false, "roles": ["owner"],
             "is_delete_allowed": true, "created_at": "2026-06-03T03:54:16Z"}
        """
        body: dict[str, Any] = {"name": self._require_id(name, "Account name")}
        if notification_sender_type is not None:
            _validate_notification_sender(notification_sender_type)
            body["notification_sender_type"] = notification_sender_type
        colors = {"primary_color": primary_color, "secondary_color": secondary_color}
        _validate_brand_colors(colors)
        body.update(clean_params(colors))
        headers = idempotency_headers(idempotency_key)
        return self._call_dict(
            "Failed to create account",
            lambda: self._http.post("accounts", json=body, headers=headers),
        )

    def get(
        self, account_id: str | None = None, *, expand: str | builtins.list[str] | None = None
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}`` — return one workspace.

        Returns the complete account payload documented on
        :class:`AccountResource`, plus ``limits`` for the current plan.
        ``limits.webhook_endpoints`` is 1 or 3; other limit keys may be added.
        This field is absent from account lists. OAuth requires ``account:read``.
        ``expand="signing_features"`` adds ``signing_features``, with the
        boolean keys ``DigitalCertificate``,
        ``VerificationIdDocumentFaceMatchBasic``, ``WhatsappNotification``,
        ``Embed`` and ``Teams``; other keys may appear and should be ignored. ``false`` means
        the matching verification or notification method (or embedded signing)
        answers ``403``; ``true`` indicates plan eligibility only: credits and
        assignment rules still apply.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"resource": "account", "id": "account-id", "name": "Acme Inc.",
             "primary_color": "aabbcc", "secondary_color": "112233",
             "notification_sender_type": "User", "require_mfa": false, "roles": ["owner"],
             "is_delete_allowed": true, "limits": {"webhook_endpoints": 1},
             "signing_features": {"DigitalCertificate": true,
                                  "VerificationIdDocumentFaceMatchBasic": false,
                                  "WhatsappNotification": true, "Embed": false, "Teams": true},
             "created_at": "2026-06-03T03:54:16Z"}

        ``signing_features`` is present only when expanded.
        """
        params = clean_params({"expand": normalize_expand(expand, _ACCOUNT_EXPANSIONS)})
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch account",
            lambda: self._http.get(f"accounts/{acc_id}", params=params),
        )

    def usage(self, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/usage`` — read plan, balances and features.

        No request body. Every member can read it. Billing data is unavailable
        to third-party OAuth applications (403), regardless of scope. Response::

            {"plan": "Pro", "type": "plan",
             "documents_renewal_date": "2026-12-01",
             "balances": {"documents": {"balance": 100, "limit": 100, "spent": 0},
                          "credits": {"balance": 10, "limit": null, "spent": 0}},
             "features": [{"id": "feature-id", "code": "WhatsappNotification",
                           "name": "WhatsApp Notification"}]}

        ``type`` is ``plan`` (standard) or ``custom_contract``. Plan and renewal
        date can be null. A null balance means unlimited; a null limit means no
        cycle limit or unlimited. ``features`` lists what the subscription
        includes.
        """
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch account usage", lambda: self._http.get(f"accounts/{acc_id}/usage")
        )

    def document_retention(self, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/document-retention`` — read the retention period.

        No body. Returns ``{"period": "P12M"}`` or ``{"period": null}`` when disabled.
        Requires an owner and an eligible plan. OAuth applications receive 403.
        """
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch document retention",
            lambda: self._http.get(f"accounts/{acc_id}/document-retention"),
        )

    def update_document_retention(
        self, period: DocumentRetentionPeriod | None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/document-retention`` — set the retention period.

        Owners with an eligible plan only. OAuth applications receive 403.
        Request and response are both ``{"period": "P12M"}``. Use P3M, P6M, P12M,
        P24M or P60M. Pass None to send ``{"period": null}`` and disable retention.

        Applies retroactively to eligible finished documents. Owners receive
        seven days' notice before hiding. Erasure follows 30 days after hiding.
        A change withdraws pending notices. Disabling retention does not save
        already hidden documents. Restore those individually before erasure.
        """
        if period is not None and (
            not isinstance(period, str) or period not in DOCUMENT_RETENTION_PERIODS
        ):
            raise ValidationError("Invalid document retention period")
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to update document retention",
            lambda: self._http.put(
                f"accounts/{acc_id}/document-retention", json={"period": period}
            ),
        )

    def notification_policy(self, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/notification-policy`` — read workspace alerts.

        No request body. Every member can read; only owners can edit.
        Third-party OAuth applications receive 403. Response::

            {"editable": true, "owners_receive_all": false,
             "events": {"DocumentCompleted": true, "SignerDeclined": true,
              "DocumentCancelled": true, "DocumentAboutToExpire": true,
              "DocumentExpired": true, "DocumentExpirationReset": true,
              "DocumentProcessingFailed": true, "TemplateProcessingFailed": true,
              "SignerWhatsappFailed": true, "SignerEmailFailed": true,
              "ContractRenewalNotice": true,
              "ContractExpiring": true, "ContractExpired": true, "ContractRenewed": true,
              "SignerViewed": false, "SignerSigned": true, "SignerIdentityReviewRequired": true}}

        Disabled events reach nobody on any channel, except the identity review
        email, which is always sent. ``owners_receive_all`` gives owners push
        alerts for every member's documents, subject to their own preferences.
        """
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch notification policy",
            lambda: self._http.get(f"accounts/{acc_id}/notification-policy"),
        )

    def update_notification_policy(
        self, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/notification-policy`` — merge alert rules.

        Owners only; third-party OAuth applications receive 403. Send a partial
        ``events`` map and/or boolean ``owners_receive_all``. Omitted values stay
        unchanged. Example JSON::

            {"events": {"SignerViewed": true}, "owners_receive_all": true}

        Returns the full policy shown in :meth:`notification_policy`, including
        ``editable`` and all event flags. Unknown fields/codes, non-boolean values
        and an empty update are rejected before sending.

        Raises:
            ValidationError: Also when the body has nothing to change, such as
                ``{"events": {}}`` alone.
        """
        if not isinstance(payload, dict) or not payload:
            raise ValidationError("Notification policy must be a non-empty mapping")
        if payload.keys() - {"events", "owners_receive_all"}:
            raise ValidationError("Unknown notification policy fields")
        if "events" in payload:
            if not isinstance(payload["events"], dict):
                raise ValidationError("Notification policy events must be a mapping")
            if payload["events"]:
                validate_boolean_preferences(payload["events"], NOTIFICATION_POLICY_CODES)
        if "owners_receive_all" in payload and not isinstance(payload["owners_receive_all"], bool):
            raise ValidationError("owners_receive_all must be boolean")
        if not payload.get("events") and "owners_receive_all" not in payload:
            raise ValidationError("Notification policy update has nothing to change")
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to update notification policy",
            lambda: self._http.put(f"accounts/{acc_id}/notification-policy", json=payload),
        )

    def list_embed_origins(self, account_id: str | None = None) -> builtins.list[dict[str, Any]]:
        """``GET /accounts/{account_id}/embed-origins`` — read allowed iframe origins.

        No request body. Requires the Embed plan feature; OAuth applications
        cannot use this endpoint. Returns oldest first::

            [{"id": "origin-id", "origin": "https://app.example.com",
              "created_at": "2026-11-04T12:05:00Z"}]

        :meth:`add_embed_origin` and :meth:`update_embed_origin` also return
        ``"resource": "account_embed_origin"``.
        """
        acc_id = self._account_id(account_id)
        return self._call_plain_list(
            "Failed to list embed origins",
            lambda: self._http.get(f"accounts/{acc_id}/embed-origins"),
        )

    def add_embed_origin(self, origin: str, account_id: str | None = None) -> dict[str, Any]:
        """``POST /accounts/{account_id}/embed-origins`` — allow an iframe origin.

        Sends ``{"origin": "https://app.example.com"}``. Use an exact HTTPS
        origin, without a path, query, fragment, credentials or wildcard; HTTP
        is allowed only for localhost and 127.0.0.1. A trailing slash is accepted.
        The server lowercases hosts and removes the slash and default port.
        An invalid or already registered origin, or an eleventh entry, returns
        400. Without the Embed plan feature the API answers 403 with code
        ``PlanRestricted``; OAuth applications are refused. Response::

            {"id": "origin-id", "origin": "https://app.example.com",
             "created_at": "2026-11-04T12:05:00Z"}
        """
        _validate_embed_origin(origin)
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to add embed origin",
            lambda: self._http.post(f"accounts/{acc_id}/embed-origins", json={"origin": origin}),
        )

    def update_embed_origin(
        self, origin_id: str, origin: str, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/embed-origins/{origin_id}`` — replace an origin.

        Sends ``{"origin": "https://app.example.com"}``, retaining the entry ID.
        The origin rules are the same as :meth:`add_embed_origin`. An invalid
        origin, or one another entry already has, returns 400; a missing ID
        returns 404. Without the Embed plan feature the API answers 403 with
        code ``PlanRestricted``; OAuth applications are refused. Response::

            {"id": "origin-id", "origin": "https://app.example.com",
             "created_at": "2026-11-04T12:05:00Z"}
        """
        _validate_embed_origin(origin)
        acc_id = self._account_id(account_id)
        oid = self._path_id(origin_id, "Origin ID")
        return self._call_dict(
            "Failed to update embed origin",
            lambda: self._http.put(
                f"accounts/{acc_id}/embed-origins/{oid}", json={"origin": origin}
            ),
        )

    def delete_embed_origin(self, origin_id: str, account_id: str | None = None) -> None:
        """``DELETE /accounts/{account_id}/embed-origins/{origin_id}`` — remove an origin.

        No request body; ``data: []`` becomes ``None``. Requires Embed; OAuth
        applications are refused. Missing entries return 404. Removing the last
        origin disables embedding: new sessions return 409/embed_origins_missing.
        """
        acc_id = self._account_id(account_id)
        oid = self._path_id(origin_id, "Origin ID")
        self._call_void(
            "Failed to delete embed origin",
            lambda: self._http.delete(f"accounts/{acc_id}/embed-origins/{oid}"),
        )

    def update(
        self,
        body: dict[str, Any],
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}`` — update workspace settings.

        Send any subset of ``{"name": "Acme Inc.", "primary_color": "aabbcc",
        "secondary_color": null, "notification_sender_type": "User",
        "require_mfa": false}``. Colors are six hexadecimal digits without ``#``;
        an explicit ``None`` is sent as null, and other ``None`` values are
        omitted. Only an owner who has enabled two-factor authentication
        can require it for members (409 OwnerMfaRequired otherwise). This policy applies
        to dashboard and first-party app logins. API keys and third-party OAuth tokens
        are unaffected.
        Returns the complete account payload documented on
        :class:`AccountResource`.

        Example response (``data`` envelope unwrapped)::

            {"resource": "account", "id": "account-id", "name": "Acme Inc.",
             "primary_color": "aabbcc", "secondary_color": "112233",
             "notification_sender_type": "User", "require_mfa": false, "roles": ["owner"],
             "is_delete_allowed": true, "created_at": "2026-06-03T03:54:16Z"}
        """
        if not isinstance(body, dict):
            raise ValidationError("Account update must be a mapping")
        unknown = body.keys() - {"name", "notification_sender_type", "require_mfa", *_BRAND_COLORS}
        if unknown:
            raise ValidationError(f"Unknown account fields: {', '.join(sorted(unknown))}")
        body = {k: v for k, v in body.items() if v is not None or k in _BRAND_COLORS}
        if not body:
            raise ValidationError("At least one account field is required")
        _validate_brand_colors(body)
        if "require_mfa" in body and not isinstance(body["require_mfa"], bool):
            raise ValidationError("require_mfa must be boolean")
        if "name" in body:
            self._require_id(body["name"], "Account name")
        if "notification_sender_type" in body:
            _validate_notification_sender(body["notification_sender_type"])
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to update account",
            lambda: self._http.put(f"accounts/{acc_id}", json=body),
        )

    def delete(self, account_id: str | None = None, *, force: bool = False) -> None:
        """``DELETE /accounts/{account_id}`` — irreversibly delete a workspace.

        When ``force=True``, sends ``{"force": true}`` to cancel an active
        paid subscription and proceed; otherwise the JSON body is omitted.
        The API returns ``data: []`` on success; the SDK maps that empty result
        to ``None``.

        A blocked deletion answers ``400`` with a ``restrictions`` list beside
        ``message`` (read it from :attr:`ApiError.response_data`), one
        ``{"code": ..., "message": ...}`` entry per blocker, which can also name
        the affected workspaces in ``account_ids``. ``code`` is
        ``ActivePaidSubscription`` or ``PendingDocuments`` (only together with
        ``ActivePaidSubscription``); ``force`` lifts both. An OAuth application token, a
        deactivated membership or an insufficient role answers ``403``.
        """
        if not isinstance(force, bool):
            raise ValidationError("force must be boolean")
        acc_id = self._account_id(account_id)
        self._call_void(
            "Failed to delete account",
            lambda: (
                self._http.request("DELETE", f"accounts/{acc_id}", json={"force": True})
                if force
                else self._http.delete(f"accounts/{acc_id}")
            ),
        )

    def theme(self, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/theme`` — return branding.

        Example: ``{"account_name": "Acme", "primary_color": "2072b9",
        "secondary_color": "ffffff", "logo": null}``.

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch account theme",
            lambda: self._http.get(f"accounts/{acc_id}/theme"),
        )

    def stats(
        self,
        granularity: str = "monthly",
        month: str | None = None,
        account_id: str | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``GET /accounts/{account_id}/stats`` — return document KPI rows.

        Complete unwrapped response example::

            [{"period": "2026-06", "documents_uploaded": 42,
              "documents_sent": 37, "signature_requests": 61,
              "signature_requests_notification_email": 55,
              "signature_requests_notification_whatsapp": 18,
              "signature_requests_verification_email": 48,
              "signature_requests_verification_whatsapp": 6,
              "signature_requests_verification_digital_certificate": 4,
              "signature_requests_viewed": 44,
              "signature_requests_completed": 52,
              "documents_certified": 30}]

        Request body: none.

        Query: ``granularity=monthly`` (default; the last 12 months, most
        recent first), or ``granularity=daily&month=2026-06``; daily queries
        require ``month``. ``period`` is ``YYYY-MM`` or ``YYYY-MM-DD`` and the
        series is zero-filled. The ``notification_*`` counters count a signer
        once per channel, so they add up to at least ``signature_requests``;
        each request has exactly one ``verification_*`` method.

        In a workspace with teams, only a member who sees every team (an owner,
        or a credential an owner made workspace-wide) can read these; anyone
        else receives ``403``. OAuth requires ``account:read``.
        """
        acc_id = self._account_id(account_id)
        params = stats_params(granularity, month)
        return self._call_plain_list(
            "Failed to fetch account stats",
            lambda: self._http.get(f"accounts/{acc_id}/stats", params=params),
        )

    def download_logo(self, account_id: str | None = None) -> bytes:
        """``GET /accounts/{account_id}/logo`` — return raw image bytes.

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        return self._call_binary(
            "Failed to download account logo",
            lambda: self._http.get(f"accounts/{acc_id}/logo"),
        )

    def upload_logo(
        self,
        source: dict[str, Any],
        account_id: str | None = None,
    ) -> None:
        """``POST /accounts/{account_id}/logo`` — upload multipart ``file``.

        ``source`` is ``{"file_path": "logo.png"}`` or
        ``{"buffer": image_bytes, "file_name": "logo.png"}``. The multipart
        part is named ``file``. Returns ``None`` for compatibility, including
        on servers with an empty response. Use :meth:`upload_logo_details`
        instead to receive the new logo's metadata.
        """
        self._call_void("Failed to upload account logo", self._logo_request(source, account_id))

    def upload_logo_details(
        self, source: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/logo`` — replace the logo and return metadata.

        Send a multipart ``file`` using the same source as :meth:`upload_logo`.
        The stored version is an integer. MIME type and timestamp can be null.
        Example unwrapped response::

            {"mime_type": "image/png", "version": 1797361154,
             "updated_at": "2026-12-15T18:59:14Z"}
        """
        return self._call_dict(
            "Failed to upload account logo", self._logo_request(source, account_id)
        )

    def _logo_request(
        self, source: dict[str, Any], account_id: str | None
    ) -> Callable[[], httpx.Response]:
        buffer, file_name = load_file_source(source)
        if not buffer:
            raise ValidationError("Logo buffer is empty")
        content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
        acc_id = self._account_id(account_id)
        return lambda: self._http.post(
            f"accounts/{acc_id}/logo", files={"file": (file_name, buffer, content_type)}
        )

    def delete_logo(self, account_id: str | None = None) -> None:
        """``DELETE /accounts/{account_id}/logo`` — remove the logo.

        Request body: none. The API returns ``data: []``, mapped to ``None``.
        HTTP 500 means the logo could not be deleted and is still there; try
        again later.
        """
        acc_id = self._account_id(account_id)
        self._call_void(
            "Failed to delete account logo",
            lambda: self._http.delete(f"accounts/{acc_id}/logo"),
        )

    def customer(self, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/customer`` — read the workspace's identity.

        The person or company behind the workspace: CPF or CNPJ, legal name,
        address and contact. Before an identity is saved every field is null,
        including every field of ``address``. Owners only; other members and
        OAuth applications (whatever their scopes) receive 403. Request body:
        none.

        Example response (``data`` envelope unwrapped)::

            {"id": "customer-id", "taxpayer_id": "12345678000195",
             "name": "Example Clinic", "phone_number": "48999999999",
             "email": "billing@example.com", "municipal_inscription": null,
             "state_inscription": "ISENTO", "company": "Example Clinic LTDA",
             "address": {"line1": "Rua das Flores", "line2": null,
                         "house_number": "123", "neighborhood": "Centro",
                         "city": "Criciúma", "state": "SC", "postal_code": "88800000"},
             "created_at": "2026-12-10T12:00:00Z", "updated_at": "2026-12-10T12:00:00Z"}

        ``taxpayer_id`` is a CPF (11 digits) or a CNPJ (14 characters, possibly
        alphanumeric). ``created_at`` is null until an identity exists. Keys
        beyond these, such as ``resource`` and ``observation``, may appear.
        """
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to fetch account identity",
            lambda: self._http.get(f"accounts/{acc_id}/customer"),
        )

    def update_customer(
        self, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/customer`` — save the workspace's identity.

        The first call creates the identity and must send ``name``,
        ``taxpayer_id`` (CPF, or CNPJ that may be alphanumeric), ``phone_number``,
        ``email`` and ``address`` with ``line1``, ``house_number``,
        ``neighborhood`` and ``postal_code``; later calls send only what
        changes. ``municipal_inscription``, ``state_inscription``, ``company``,
        ``address.line2``, ``address.city`` and ``address.state`` are optional.
        Owners only; OAuth applications receive 403. Unknown fields and
        non-string values are rejected before sending; ``None`` is omitted.

        Example request body (JSON)::

            {"name": "Example Clinic", "taxpayer_id": "12345678000195",
             "phone_number": "48999999999", "email": "billing@example.com",
             "company": "Example Clinic LTDA",
             "address": {"line1": "Rua das Flores", "house_number": "123",
                         "neighborhood": "Centro", "postal_code": "88800000"}}

        Example response (``data`` envelope unwrapped): the identity shape
        shown in :meth:`customer`.
        """
        body = _customer_payload(payload, _CUSTOMER_FIELDS, "account identity")
        if not body:
            raise ValidationError("At least one account identity field is required")
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to update account identity",
            lambda: self._http.put(f"accounts/{acc_id}/customer", json=body),
        )


def _customer_payload(payload: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    """Validate an identity (or its nested ``address``) mapping of optional strings."""
    if not isinstance(payload, dict):
        raise ValidationError(f"{label} must be a mapping")
    unknown = payload.keys() - fields
    if unknown:
        raise ValidationError(f"Unknown {label} fields: {', '.join(sorted(unknown))}")
    body: dict[str, Any] = {}
    for key, value in payload.items():
        if value is None:
            continue
        if key == "address":
            address = _customer_payload(value, _ADDRESS_FIELDS, "address")
            if address:
                body[key] = address
        elif not isinstance(value, str):
            raise ValidationError(f"{key} must be a string")
        else:
            body[key] = value
    if "email" in body:
        validate_email(body["email"])
    return body


def _validate_notification_sender(value: Any) -> None:
    if not isinstance(value, str) or value not in _NOTIFICATION_SENDERS:
        raise ValidationError('notification_sender_type must be "User" or "Account"')


def _validate_brand_colors(body: dict[str, Any]) -> None:
    for key in _BRAND_COLORS:
        color = body.get(key)
        if color is not None and (
            not isinstance(color, str) or not re.fullmatch(r"[0-9a-fA-F]{6}", color)
        ):
            raise ValidationError(f"{key} must be a 6-character hex value without #")


def _validate_embed_origin(origin: Any) -> None:
    if not isinstance(origin, str) or any(c.isspace() or ord(c) < 32 for c in origin):
        raise ValidationError("Embed origin must be an exact HTTP(S) origin")
    try:
        parsed = urlsplit(origin)
        port = parsed.port
        valid = (
            parsed.hostname
            and not any(c in origin for c in "*\\?#")
            and not parsed.username
            and not parsed.password
            and "@" not in parsed.netloc
            and not parsed.netloc.endswith(":")
            and parsed.path in {"", "/"}
            and (port is None or port > 0)
            and (
                parsed.scheme == "https"
                or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"})
            )
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError("Embed origin must be an exact HTTPS origin or local HTTP origin")
