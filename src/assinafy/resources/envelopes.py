from __future__ import annotations

import builtins
from typing import Any

from ..errors import ValidationError
from ..types import DOCUMENT_ARTIFACT_NAMES, DocumentArtifactName
from ..utils import (
    QUERY_PARAM_ALIASES,
    build_team_target,
    clean_params,
    idempotency_headers,
    validate_credit_ceiling,
    validate_hidden_signers,
    validate_ids,
    validate_optional_bool,
    validate_reminder,
)
from .assignments import build_assignment_payload
from .base import BaseResource


def _editable(payload: Any, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("Envelope payload must be a mapping")
    unknown = payload.keys() - allowed
    if unknown:
        raise ValidationError(f"Unknown envelope fields: {', '.join(sorted(unknown))}")
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 255 or "<" in name:
            raise ValidationError("name must contain 1–255 characters without <")
    if payload.get("message") is not None and not isinstance(payload["message"], str):
        raise ValidationError("message must be text or null")
    if "max_total_credits" in payload and payload["max_total_credits"] is not None:
        validate_credit_ceiling(payload["max_total_credits"])
    return dict(payload)


def _document(payload: Any, signers: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.keys() - {
        "id",
        "method",
        "entries",
        "signer_ids",
        "expires_at",
        "copy_receiver_ids",
        "max_total_credits",
    }:
        raise ValidationError("Invalid envelope document fields")
    if not isinstance(payload.get("id"), str) or not payload["id"].strip():
        raise ValidationError("Envelope document id is required")
    ids = validate_ids(payload.get("signer_ids"), "signer_ids")
    if signers is not None and any(signer_id not in signers for signer_id in ids):
        raise ValidationError("Every document signer must belong to the envelope")
    # Each document follows the assignment rules for its signers and fields.
    build_assignment_payload(
        {
            **{
                key: value
                for key, value in payload.items()
                if key in {"method", "entries", "expires_at", "max_total_credits"}
            },
            "signers": [
                signers[signer_id] if signers is not None else {"id": signer_id}
                for signer_id in ids
            ],
            "copy_receiver_ids": payload.get("copy_receiver_ids"),
        }
    )
    if payload.get("method") == "collect":
        owners = {field["signer_id"] for entry in payload["entries"] for field in entry["fields"]}
        if owners != set(ids):
            raise ValidationError(
                "Every collect signer must own a field; field owners must be listed"
            )
    return clean_params(dict(payload))


def build_envelope_payload(payload: Any) -> dict[str, Any]:
    """Validate the shared immediate and scheduled envelope creation body."""
    body = _editable(
        payload,
        {
            "name",
            "message",
            "signers",
            "documents",
            "max_total_credits",
            "reminder",
            "allow_handoff",
            "require_signature_image",
            "hide_signers",
            "hide_signer_count",
        },
    )
    validate_reminder(body.get("reminder"))
    for flag in ("allow_handoff", "require_signature_image"):
        validate_optional_bool(body.get(flag), flag)
    if "name" not in body:
        raise ValidationError("Envelope name is required")
    for name, items in (("signers", body.get("signers")), ("documents", body.get("documents"))):
        if not isinstance(items, list) or not 1 <= len(items) <= 20:
            raise ValidationError(f"{name} must contain 1–20 items")
    signers = body["signers"]
    documents = body["documents"]
    by_id: dict[str, dict[str, Any]] = {}
    for signer in signers:
        if not isinstance(signer, dict) or signer.keys() - {
            "id",
            "verification_method",
            "notification_methods",
            "embedded",
            "sign_as",
        }:
            raise ValidationError(
                "Envelope signers accept only id, verification_method, "
                "notification_methods, embedded and sign_as (no step)"
            )
        normalized = build_assignment_payload({"signers": [signer]})["signers"][0]
        signer_id = normalized["id"]
        if signer_id.strip().casefold() in {key.strip().casefold() for key in by_id}:
            raise ValidationError("Envelope signer IDs must be unique")
        by_id[signer_id] = normalized
    body["signers"] = list(by_id.values())
    validate_hidden_signers(body, body["signers"])
    body["documents"] = []
    for document in documents:
        if isinstance(document, dict) and "max_total_credits" in document:
            raise ValidationError("Set max_total_credits on the envelope, not its documents")
        body["documents"].append(_document(document, by_id))
    validate_ids([document["id"] for document in body["documents"]], "document IDs")
    used = {signer_id for document in body["documents"] for signer_id in document["signer_ids"]}
    if used != by_id.keys():
        raise ValidationError("Every envelope signer must be on at least one document")
    fields = sum(
        sum(len(entry["fields"]) for entry in document["entries"])
        if document.get("method") == "collect"
        else len(document["signer_ids"])
        for document in body["documents"]
    )
    copies = sum(len(document.get("copy_receiver_ids", [])) for document in body["documents"])
    if fields > 2000 or copies > 100:
        raise ValidationError("An envelope allows at most 2000 fields and 100 copy receivers")
    return clean_params(body)


class EnvelopeResource(BaseResource):
    """Send documents together while retaining each document's assignment and artifacts.

    Object responses from create/get/update/add_document/remove_document have::

        {"resource": "envelope", "id": "envelope-id", "name": "Agreement",
         "team_id": null, "message": null, "created_at": "2026-11-11T12:00:00Z",
         "documents": [{"id": "document-id", "position": 1, "name": "agreement.pdf",
             "status": "pending_signature", "artifacts": {"original": "https://..."},
             "signers": [{"id": "signer-id", "full_name": "Example Signer",
                 "email": "signer@example.com", "whatsapp_phone_number": null,
                 "completed": false, "signed_at": null}]}],
         "counts": {"pending_signature": 1},
         "signing_urls": [{"signer_id": "signer-id", "url": "https://...",
             "embedded": false}]}

    ``counts`` is null when no documents remain; the envelope has no status of
    its own. Embedded signers have a null signing URL. URLs are credentials:
    never log them. Lists omit ``resource`` and expose only thumbnail artifacts.
    ``team_id`` is the team its documents share, or null when the whole
    workspace sees them. Reads need documents:read, writes documents:write;
    create/estimate/add also require the Envelopes plan feature (``403``
    ``PlanRestricted``). HTTP 200 creation does not guarantee
    delivery: inspect each assignment's notification_history.
    """

    def _collection_path(self, account_id: str | None = None) -> str:
        return f"accounts/{self._account_id(account_id)}/envelopes"

    def _path(self, envelope_id: str, account_id: str | None = None) -> str:
        envelope_id = self._path_id(envelope_id, "envelope_id")
        return f"{self._collection_path(account_id)}/{envelope_id}"

    def list(
        self, params: dict[str, Any] | None = None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``GET /accounts/{accountId}/envelopes`` — list envelopes, newest first.

        Query: ``page``, ``per_page`` (sent as ``per-page``; default 20, the
        server caps at 50), ``search`` (name) and ``status`` (``open`` when at
        least one document remains open, or ``closed``). Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"id": "envelope-id", "name": "Agreement",
                       "team_id": null, "message": null,
                       "created_at": "2026-11-11T12:00:00Z",
                       "documents": [{"id": "document-id", "position": 1,
                                      "name": "agreement.pdf",
                                      "status": "pending_signature",
                                      "artifacts": {"thumbnail": "https://..."},
                                      "signers": []}],
                       "counts": {"pending_signature": 1}, "signing_urls": []}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        if query.get("status") is not None and query["status"] not in ("open", "closed"):
            raise ValidationError("status must be open or closed")
        if "search" in query and not isinstance(query["search"], str):
            raise ValidationError("search must be text")
        path = self._collection_path(account_id)
        return self._call_list(
            "Failed to list envelopes", lambda: self._http.get(path, params=query)
        )

    def get(self, envelope_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{accountId}/envelopes/{envelopeId}`` — read one envelope.

        Request body: none. Returns the envelope object documented on this
        class; 404 if absent.
        """
        path = self._path(envelope_id, account_id)
        return self._call_dict("Failed to fetch envelope", lambda: self._http.get(path))

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{accountId}/envelopes`` — send documents together.

        ``name`` takes 1–255 characters without ``<``; ``message`` is text or
        null; ``max_total_credits`` is a nonnegative number or numeric text.
        On paid plans, ``allow_handoff=True`` lets a verified Email or Whatsapp
        signer transfer all their remaining eligible documents once. One
        invitation is charged at the original channel price. Default false.
        Set ``require_signature_image=True`` on the envelope to require a stored
        signature image on every virtual document, including later additions.
        Certificate signers are exempt. False, null and omission keep the default.
        On paid plans ``hide_signers`` hides the signers from each other on every
        document, including later additions, and ``hide_signer_count`` also
        hides how many they are. Neither works with a certificate signer.
        ``reminder`` is ``"daily"``, ``"weekly"`` or ``None`` (none): automatic
        e-mail reminders for the whole envelope, as on an assignment; it needs
        a plan with automatic reminders (``403`` ``PlanRestricted`` otherwise,
        the free plan included) and any other value is refused before the
        request. Signers take ``id`` plus optional ``verification_method``,
        ``notification_methods``, ``embedded`` and ``sign_as``. One capacity per
        signer applies to every document they sign, including later additions.
        The estimate checks the capacity without charging for it.
        Each document takes ``id``,
        ``signer_ids`` and optional ``method`` (``virtual``/``collect``),
        ``entries`` (collect pages and fields, as on an assignment),
        ``expires_at`` (ISO date/datetime, Unix seconds or null) and
        ``copy_receiver_ids``. Example request body (JSON)::

            {"name": "Agreement", "message": "Please sign both documents.",
             "max_total_credits": 2, "reminder": "weekly", "allow_handoff": true,
             "require_signature_image": true,
             "signers": [{"id": "signer-id", "verification_method": "Email",
                          "notification_methods": ["Email"]}],
             "documents": [
                 {"id": "document-id", "signer_ids": ["signer-id"]},
                 {"id": "annex-id", "signer_ids": ["signer-id"], "method": "collect",
                  "entries": [{"page_id": "page-id", "fields": [
                      {"signer_id": "signer-id", "field_id": "field-id",
                       "display_settings": {"left": 100, "top": 200, "width": 180,
                                            "height": 40, "fontSize": 14}}]}],
                  "expires_at": "2026-12-31", "copy_receiver_ids": []}]}

        Returns the envelope object documented on this class.

        Up to 20 unique signers and documents; every signer must appear on a
        document. No signing steps. Certificate signers require virtual and are
        alone on each document. Collect fields must belong exactly to its signers.
        All documents must be metadata_ready and unassigned; the server checks
        membership, state, contact details, plan and balance. Envelope limits:
        2000 fields and 100 copy receivers. The envelope is charged as one
        document; notification/biometric charges count once per signer and
        certificate charges on every document signed. The plan needs the
        Envelopes feature (``403`` ``PlanRestricted``); a free workspace takes
        up to three distinct signers across the envelope by default (``403``
        ``FreePlanSignerLimit``). A refused request creates and charges nothing.

        Optional Idempotency-Key header identifies one creation permanently in
        this workspace; reuse returns the first envelope regardless of body.
        Use printable ASCII without leading or trailing spaces for the key.
        409 IdempotencyKeyInUse means creation is in progress; CreditCeilingExceeded
        means the total exceeds the ceiling. A 429 FreePlanEmailLimit means the
        invitations exceed the remaining daily allowance. Wait for the number of
        seconds in ``ApiError.retry_after``. A 429 FreePlanEmailLimitExceeded
        means they exceed the whole daily limit: send to fewer signers. The SDK
        never retries automatically.
        """
        path = self._collection_path(account_id)
        body = build_envelope_payload(payload)
        headers = idempotency_headers(idempotency_key)
        return self._call_dict(
            "Failed to create envelope", lambda: self._http.post(path, json=body, headers=headers)
        )

    def estimate_cost(
        self, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /accounts/{accountId}/envelopes/estimate-cost`` — price a creation.

        Send the :meth:`create` body with the same ``signers``. ``max_total_credits`` is
        dropped. ``reminder``, ``require_signature_image``, ``hide_signers`` and
        ``hide_signer_count`` add no cost.
        The same plan and free-workspace signer limits apply (``403``).
        No documents, invitations or charges are created. Balances,
        ``blocking_reason`` (``PendingPayment``, ``InsufficientDocuments`` or
        ``InsufficientCredits``) and ``message`` can be null. Contact/page
        existence and race-dependent state must still pass at creation.

        Example response (``data`` envelope unwrapped)::

            {"documents": 1, "credits": 0.9, "needs_extra_document": false,
             "extra_document_cost": 1, "total_credits": 0.9,
             "breakdown": [{"code": "NotificationWhatsapp",
                            "name": "Whatsapp Notification", "quantity": 1,
                            "unit_cost": 0.9, "cost": 0.9}],
             "document_balance": 10, "credit_balance": 25,
             "has_sufficient_resources": true, "blocking_reason": null,
             "message": null}
        """
        path = f"{self._collection_path(account_id)}/estimate-cost"
        if isinstance(payload, dict):
            payload = {k: v for k, v in payload.items() if k != "max_total_credits"}
        body = build_envelope_payload(payload)
        return self._call_dict(
            "Failed to estimate envelope cost", lambda: self._http.post(path, json=body)
        )

    def update(
        self, envelope_id: str, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``PATCH /accounts/{accountId}/envelopes/{envelopeId}`` — rename or reorder.

        ``document_ids`` names every current document once, in its new order.
        Omitted values stay unchanged; ``message=None`` clears it. Sends no
        notices; later notices use the new values. Works on closed envelopes
        too. Invalid changes are rejected atomically. Example request body::

            {"name": "Agreement (signed copy)", "message": null,
             "document_ids": ["annex-id", "document-id"]}

        Returns the envelope object documented on this class.
        """
        path = self._path(envelope_id, account_id)
        body = _editable(payload, {"name", "message", "document_ids"})
        if "document_ids" in body:
            validate_ids(body["document_ids"], "document_ids")
        return self._call_dict(
            "Failed to update envelope", lambda: self._http.patch(path, json=body)
        )

    def delete(self, envelope_id: str, account_id: str | None = None) -> None:
        """``DELETE /accounts/{accountId}/envelopes/{envelopeId}`` — delete; returns None.

        Request body: none; the API answers ``data: []``.

        Every document must be closed (409 EnvelopeOpen otherwise). Documents
        and certificates remain; the envelope and its idempotency lookup disappear.
        """
        path = self._path(envelope_id, account_id)
        self._call_void("Failed to delete envelope", lambda: self._http.delete(path))

    def cancel(self, envelope_id: str, account_id: str | None = None) -> builtins.list[Any]:
        """``PUT /accounts/{accountId}/envelopes/{envelopeId}/cancel`` — cancel open documents.

        Request body: none. Cancels open documents and notifies owners, signers
        and copy receivers. Closed, fully signed and certificating documents stay
        unchanged; repeating cancels nothing new. Example response (``data``
        envelope unwrapped), in document order::

            [{"id": "document-id", "status": "rejected_by_user", "cancelled": true},
             {"id": "annex-id", "status": "certificated", "cancelled": false}]
        """
        path = f"{self._path(envelope_id, account_id)}/cancel"
        return self._call_plain_list("Failed to cancel envelope", lambda: self._http.put(path))

    def resend_notification(
        self, envelope_id: str, signer_id: str, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{accountId}/envelopes/{envelopeId}/signers/{signerId}/resend``.

        Request body: none. Sends one reminder for the envelope, charging paid
        channels once per sent message. ``400`` when the signer has nothing left
        to sign, the deadline passed, their identity check was declined or
        abandoned (they need a new signature request), credits are insufficient, or the signer
        was reminded less than two minutes ago or ten times in 24 hours (shared
        with reminders through any document of the envelope); ``409``
        ``EnvelopeClosed`` once every document closed; ``404`` when the signer
        or envelope is absent. Example response (``data`` envelope unwrapped)::

            {"is_sent": true, "envelope_id": "envelope-id", "signer_id": "signer-id"}
        """
        signer_id = self._path_id(signer_id, "signer_id")
        path = f"{self._path(envelope_id, account_id)}/signers/{signer_id}/resend"
        return self._call_dict(
            "Failed to resend envelope notification", lambda: self._http.put(path)
        )

    def estimate_resend_cost(
        self, envelope_id: str, signer_id: str, account_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /accounts/{accountId}/envelopes/{envelopeId}/signers/{id}/estimate-resend-cost``.

        Request body: none; sends and charges nothing. Returns::

            {"total": 0, "breakdown": [{"code": "NotificationEmailResend",
             "name": "Email Notification Resend", "cost": 0}],
             "credit_balance": null, "has_sufficient_credits": true}

        One reminder covers all envelope documents. This estimate does not check
        whether the signer can be reminded now; resend applies state/rate limits.
        OAuth requires documents:write.
        """
        signer_id = self._path_id(signer_id, "signer_id")
        path = f"{self._path(envelope_id, account_id)}/signers/{signer_id}/estimate-resend-cost"
        return self._call_dict(
            "Failed to estimate envelope resend cost", lambda: self._http.post(path)
        )

    def add_document(
        self, envelope_id: str, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /accounts/{accountId}/envelopes/{envelopeId}/documents`` — add one.

        Request body: one ``documents[]`` entry from :meth:`create`, optionally
        with ``max_total_credits`` for this document alone::

            {"id": "document-id", "signer_ids": ["signer-id"], "method": "virtual",
             "expires_at": "2026-12-31", "copy_receiver_ids": [],
             "max_total_credits": 0}

        Collect documents need ``entries`` as in :meth:`create`.
        Only existing envelope signers can be named; they receive a new
        envelope invitation. Charges only digital-certificate signatures. An
        envelope holds up to 20 documents at a time and 60 over its life,
        ones taken out included (``400`` past that). The
        server checks the envelope-wide limits and existing signers' certificate
        constraints. ``409`` ``EnvelopeClosed`` or ``CreditCeilingExceeded``
        leaves it unchanged. Returns the envelope object documented on this class.
        """
        path = f"{self._path(envelope_id, account_id)}/documents"
        body = _document(payload)
        return self._call_dict(
            "Failed to add envelope document", lambda: self._http.post(path, json=body)
        )

    def remove_document(
        self, envelope_id: str, document_id: str, account_id: str | None = None
    ) -> dict[str, Any]:
        """``DELETE /accounts/{accountId}/envelopes/{envelopeId}/documents/{documentId}``.

        Request body: none. Cancels and removes an open document, notifying its recipients;
        returns the envelope object. Its original invitation still reaches the
        other documents. 409 DocumentClosed if it can no longer be cancelled;
        404 if absent/already removed. Other documents continue unchanged.
        """
        document_id = self._path_id(document_id, "document_id")
        path = f"{self._path(envelope_id, account_id)}/documents/{document_id}"
        return self._call_dict(
            "Failed to remove envelope document", lambda: self._http.delete(path)
        )

    def activities(
        self,
        envelope_id: str,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{accountId}/envelopes/{envelopeId}/activities`` — history.

        Query: ``page``, ``per_page`` (sent as ``per-page``; 20 default, at most
        50) and ``sort``: ``-id`` (default, newest first) or ``id``; ``event``
        or ``-event`` orders by event name. Request body: none.
        Includes removed documents, excluding deleted ones. ``payload`` is an
        object, array or null; ``origin`` is ``{ip, location, user-agent}`` or
        null, as on ``documents.activities()``.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"id": 8257, "event": "signer_signed_document",
                       "message": "Documento assinado.", "payload": {},
                       "origin": {"ip": "192.0.2.1", "user-agent": "Mozilla/5.0"},
                       "created_at": "2026-11-11T12:30:00Z",
                       "document_id": "document-id",
                       "document_name": "agreement.pdf"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        path = f"{self._path(envelope_id, account_id)}/activities"
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to list envelope activities", lambda: self._http.get(path, params=query)
        )

    def download(
        self,
        envelope_id: str,
        artifact_name: DocumentArtifactName = "certificated",
        account_id: str | None = None,
    ) -> bytes:
        """``GET /accounts/{accountId}/envelopes/{envelopeId}/download/{artifactName}``.

        Request body: none. Returns ZIP bytes for original, certificated, certificate-page,
        pades or bundle. Only documents with the requested artifact are included,
        in envelope order, named '1 - document.pdf' (bundle: a folder per document).
        404 when no document has the artifact; pades includes certificate signatures.
        """
        if not isinstance(artifact_name, str) or artifact_name not in DOCUMENT_ARTIFACT_NAMES:
            raise ValidationError("Invalid envelope artifact_name")
        path = f"{self._path(envelope_id, account_id)}/download/{artifact_name}"
        return self._call_binary("Failed to download envelope", lambda: self._http.get(path))

    def move_to_team(
        self, envelope_id: str, team_id: str | None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{accountId}/envelopes/{envelopeId}/team`` — file under a team.

        Files the envelope and its documents under ``team_id``, or under no team
        when it is ``None`` (JSON null) or ``""`` (owners only). An owner moves
        any envelope; its sender moves it into a team they belong to when every
        document it has held, taken-out ones included, is theirs (403
        otherwise). Filing under a team needs the Teams plan feature (``403``
        ``PlanRestricted``).

        Example request body (JSON)::

            {"team_id": "team-id"}

        Example response (``data`` envelope unwrapped): the envelope shape
        documented on :class:`EnvelopeResource`, with ``"team_id": "team-id"``.
        """
        body = build_team_target(team_id)
        path = f"{self._path(envelope_id, account_id)}/team"
        return self._call_dict(
            "Failed to move envelope to team", lambda: self._http.put(path, json=body)
        )
