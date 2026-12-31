from __future__ import annotations

import builtins
import math
import os
import time
from typing import Any

from ..errors import ApiError, AssinafyError, NetworkError, ValidationError
from ..types import (
    DOCUMENT_ARTIFACT_NAMES,
    DocumentArtifactName,
)
from ..utils import (
    QUERY_PARAM_ALIASES,
    build_team_target,
    clean_params,
    idempotency_headers,
    load_file_source,
    normalize_expand,
    validate_credit_ceiling,
    validate_email,
    validate_expiration,
    validate_hidden_signers,
    validate_optional_bool,
    validate_signer_capacity,
    validate_signer_methods,
    validate_tag_name,
    validate_wait_options,
)
from .base import BaseResource
from .tags import tag_query

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# The API converts Word and OpenDocument text files to PDF on upload.
_UPLOAD_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt": "application/vnd.oasis.opendocument.text",
}

_READY_STATUSES = frozenset(
    {"metadata_ready", "pending_signature", "pending_identity_review", "certificated"}
)
_FAILED_STATUSES = frozenset({"failed", "rejected_by_signer", "rejected_by_user", "expired"})
_TEMPLATE_OPTIONS = frozenset(
    {
        "name",
        "message",
        "expires_at",
        "editor_fields",
        "tags",
        "max_total_credits",
        "team_id",
        "require_signature_image",
        "hide_signers",
        "hide_signer_count",
    }
)
_TEMPLATE_SIGNER_FIELDS = frozenset(
    {
        "role_id",
        "id",
        "email",
        "name",
        "whatsapp_phone_number",
        "verification_method",
        "notification_methods",
        "embedded",
        "step",
        "sign_as",
    }
)


class DocumentResource(BaseResource):
    """Document endpoints — upload, list, download, certify, verify, tag.

    Document-returning methods preserve this complete unwrapped top-level
    payload (nested arrays/objects use their own documented resource shapes)::

        {"resource": "document", "id": "document-id", "account_id": "account-id",
         "template_id": null, "name": "contract.pdf", "status": "metadata_ready",
         "artifacts": {"original": "https://api.example/document/original"},
         "verification_code": null, "verification_url": null,
         "is_closed": false, "signing_url": "https://app.example/sign/document-id",
         "decline_reason": null, "declined_by": null, "tags": [],
         "assignment": null, "pages": [], "team_id": null,
         "created_at": "2026-06-03T03:54:16Z",
         "updated_at": "2026-06-03T03:54:17Z"}

    ``verification_code`` and ``verification_url`` identify the public
    certification check and are null before certification; older certificated
    documents can lack a verification code. ``resource`` is present in single
    resource responses. Lists and single-document reads include ``assignment``
    and ``pages``; search omits both, and upload includes only ``pages``.
    ``team_id`` names the team the document is filed under, or is null when
    the whole workspace sees it.
    """

    def upload(
        self,
        source: dict[str, Any],
        account_id: str | None = None,
        *,
        team_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/documents`` — upload a document.

        ``source`` is either ``{"file_path": "..."}`` or
        ``{"buffer": b"...", "file_name": "name.pdf"}``. The uploader sends
        ``multipart/form-data`` with the documented ``file`` part. PDF, Word
        (``.doc``, ``.docx``) and OpenDocument text (``.odt``) files are accepted;
        the API converts the latter to PDF. Local validation enforces one of
        those extensions and the 25 MB API limit (the API additionally limits
        documents to 2000 pages).

        ``account_id`` overrides the client's default account for this call.
        ``team_id`` adds a ``team_id`` form field that files the document under
        a team the caller belongs to (an owner: any team of the workspace);
        omitted or empty, it belongs to no team and the whole workspace sees it. Teams
        need the Teams plan feature (403 ``PlanRestricted`` otherwise).
        HTTP 415 means the content is not one of the accepted formats.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the document already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running. OAuth
        tokens need the matching read scope for this.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "1031ff86...",
             "account_id": "account-id", "template_id": null, "name": "sdk.pdf",
             "status": "uploaded",
             "artifacts": {"original": "https://.../download/original"},
             "verification_code": null, "verification_url": null,
             "is_closed": false, "signing_url": "https://app.../sign/1031ff86...",
             "decline_reason": null, "declined_by": null, "tags": [],
             "team_id": null, "created_at": "2026-06-05T20:50:43Z",
             "updated_at": "2026-06-05T20:50:44Z", "pages": []}
        """
        buffer, file_name = load_file_source(source)
        media_type = _validate_upload(buffer, file_name)
        form = None if team_id in (None, "") else build_team_target(team_id)
        headers = idempotency_headers(idempotency_key)

        acc_id = self._account_id(account_id)
        self._logger.info("Uploading document", {"file_name": file_name, "size": len(buffer)})

        document = self._call_dict(
            "Document upload failed",
            lambda: self._http.post(
                f"accounts/{acc_id}/documents",
                files={"file": (file_name, buffer, media_type)},
                data=form,
                headers=headers,
            ),
        )
        if not document or not document.get("id"):
            raise AssinafyError(
                "Upload succeeded but no document ID was returned",
                {"response": document},
            )
        self._logger.info("Document uploaded", {"document_id": document["id"]})
        return document

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/documents`` — list workspace documents.

        ``params`` accepts ``page``, ``per_page`` (sent as ``per-page``; 20 by
        default, at most 50 — a larger value answers 50), ``search`` (partial
        match on document name, signer name or signer email), ``sort``
        (``name`` or ``updated_at``, prefixed by ``-`` for descending; default
        ``-updated_at``; other values are ignored), ``status`` (comma-separated
        values match any listed status), ``method``
        (``virtual`` or ``collect``), ``envelope_id`` and ``tags``
        (comma-separated tag IDs; only documents having all of them). Returns
        ``{"data": [...], "meta": {...}}`` where ``meta`` is built from the
        documented ``x-pagination-*`` response headers. Every row includes its
        ``assignment`` and ``pages``; :meth:`search` is the lighter list.

        Example response (``data`` envelope unwrapped)::

            {"data": [
                {"id": "document-id", "account_id": "account-id",
                 "template_id": null, "name": "contract.pdf",
                 "status": "metadata_ready",
                 "artifacts": {"original": "https://.../download/original",
                               "thumbnail": "https://.../thumbnail"},
                 "is_closed": false, "signing_url": "https://app.../sign/...",
                 "decline_reason": null, "declined_by": null,
                 "tags": [{"id": "1031ff85...", "name": "Contracts",
                           "color": null}],
                 "assignment": null, "pages": [], "team_id": null,
                 "verification_code": null, "verification_url": null,
                 "created_at": "2026-06-05T20:50:33Z",
                 "updated_at": "2026-06-05T20:50:41Z"}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to list documents",
            lambda: self._http.get(f"accounts/{acc_id}/documents", params=cleaned),
        )

    def statuses(self) -> builtins.list[dict[str, Any]]:
        """``GET /documents/statuses`` — list documented status codes.

        Example response (``data`` envelope unwrapped, full set)::

            [{"code": "uploading", "deletable": false},
             {"code": "uploaded", "deletable": false},
             {"code": "metadata_processing", "deletable": false},
             {"code": "metadata_ready", "deletable": true},
             {"code": "expired", "deletable": true},
             {"code": "certificating", "deletable": false},
             {"code": "certificated", "deletable": false},
             {"code": "rejected_by_signer", "deletable": true},
             {"code": "pending_signature", "deletable": true},
             {"code": "pending_identity_review", "deletable": true},
             {"code": "rejected_by_user", "deletable": true},
             {"code": "failed", "deletable": true}]

        Request body: none.
        """
        return self._call_plain_list(
            "Failed to list document statuses",
            lambda: self._http.get("documents/statuses"),
        )

    def get(
        self,
        document_id: str,
        *,
        expand: str | builtins.list[str] | None = None,
        signer_access_code: str | None = None,
    ) -> dict[str, Any]:
        """``GET /documents/{document_id}`` — fetch a single document.

        The single-document response embeds ``assignment`` (or ``null``) and
        ``pages`` once metadata processing completes. Workspace reads can
        additionally include ``has_contract`` when contract tracking is enabled:
        true means contract terms are available on this document or the contract
        it amends. An absent key means unknown, including when the lookup fails.
        ``decline_reason`` is visible only to the document's creator.
        Workspace reads accept ``expand="envelope_id,envelope"`` (or a list)
        to include the envelope ID and/or ``{id, name}``, null outside one.
        An optional ``signer_access_code`` uses only that code, finds only
        documents the signer has been sent and returns only the signer's own
        assignment items, without ``signers``, ``signing_urls``,
        ``copy_receivers`` or ``summary``; ``tags`` is then always empty. With
        a code the API answers 400 while the signer's step has not started
        (sequential signing) and 410 once the code is closed.
        Envelope expansion is for workspace reads.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "1031ff86...",
             "account_id": "account-id", "name": "sdk.pdf",
             "status": "metadata_ready",
             "artifacts": {"original": "https://.../download/original",
                           "thumbnail": "https://.../thumbnail"},
             "is_closed": false, "tags": [], "assignment": null,
             "template_id": null, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null,
             "verification_code": null, "verification_url": null, "has_contract": false,
             "team_id": null,
             "pages": [{"id": "1031ff87...", "number": 1, "height": 1651,
                        "width": 1275,
                        "download_url": "https://.../pages/1031ff87.../download"}],
             "created_at": "2026-06-05T20:50:43Z",
             "updated_at": "2026-06-05T20:50:49Z"}

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        query = self._signer_query(signer_access_code) if signer_access_code is not None else {}
        expansion = normalize_expand(expand, frozenset({"envelope_id", "envelope"}))
        if expansion is not None:
            query["expand"] = expansion
        return self._call_dict(
            "Failed to fetch document details",
            lambda: self._http.get(f"documents/{doc_id}", params=query),
        )

    def rename(
        self, document_id: str, name: str, *, expand: str | builtins.list[str] | None = None
    ) -> dict[str, Any]:
        """``PATCH /documents/{document_id}`` — rename a document.

        Only allowed before the signature process starts (the document is in
        ``uploaded`` or ``metadata_ready`` status with no signers yet); once an
        assignment exists or the document is certificated the API locks the name
        and returns a 400. ``expand="assignment,pages"`` optionally includes
        those document fields in the response. Server-side the name is
        normalized (diacritics removed, unsupported characters replaced with
        dashes) and capped at 255 characters.

        Example request body (JSON)::

            {"name": "Service agreement.pdf"}

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "103b08a1...",
             "account_id": "account-id", "template_id": null,
             "name": "Renamed via SDK.pdf", "status": "metadata_ready",
             "artifacts": {"original": "https://.../download/original",
                           "thumbnail": "https://.../thumbnail"},
             "is_closed": false, "tags": [], "team_id": null,
             "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null,
             "verification_code": null, "verification_url": null,
             "created_at": "2026-06-05T20:50:43Z",
             "updated_at": "2026-06-05T20:50:49Z"}
        """
        doc_id = self._path_id(document_id, "Document ID")
        new_name = self._require_id(name, "Document name")
        if len(new_name) > 255:
            raise ValidationError(
                "Document name must be 255 characters or fewer",
                {"length": len(new_name)},
            )
        query = clean_params(
            {"expand": normalize_expand(expand, frozenset({"assignment", "pages"}))}
        )
        return self._call_dict(
            "Failed to rename document",
            lambda: self._http.patch(f"documents/{doc_id}", json={"name": new_name}, params=query),
        )

    def search(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/documents/search`` — lightweight search.

        A compact counterpart to :meth:`list`: it returns documents **without**
        the expanded ``assignment`` / ``pages`` fields, which makes it cheaper
        for autocomplete/typeahead. ``params`` accepts ``search`` (partial match
        on document name / signer name / signer email), comma-separated ``status``
        (any match) and ``tags`` (all IDs), ``method`` (virtual or collect),
        ``envelope_id``, ``sort`` (``name``/``updated_at`` with optional ``-``
        for descending; default ``-updated_at``, other values are ignored), and
        the usual ``page`` / ``per_page`` (sent as ``per-page``; 20 by default,
        at most 50) pagination keys. Returns ``{"data": [...], "meta": {...}}``
        with ``meta`` built from the ``x-pagination-*`` response headers.

        With ``{"expand": "awaiting_certification"}``, each row includes a
        boolean. True means everyone has signed but certification has yet to
        start. The status stays ``pending_signature`` until ``certificating``.

        Example response (``data`` envelope unwrapped)::

            {"data": [
                {"id": "document-id", "account_id": "account-id",
                 "template_id": null, "name": "Renamed via SDK.pdf",
                 "status": "metadata_ready", "awaiting_certification": false,
                 "artifacts": {"original": "https://.../download/original",
                               "thumbnail": "https://.../thumbnail"},
                 "is_closed": false,
                 "signing_url": "https://app.../sign/103b08a1...",
                 "decline_reason": null, "declined_by": null, "tags": [],
                 "team_id": null,
                 "verification_code": null, "verification_url": null,
                 "created_at": "2026-06-05T20:50:43Z",
                 "updated_at": "2026-06-05T20:50:49Z"}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to search documents",
            lambda: self._http.get(f"accounts/{acc_id}/documents/search", params=cleaned),
        )

    def wait_until_ready(
        self,
        document_id: str,
        timeout: float = 30.0,
        poll_interval: float = 2.0,
    ) -> dict[str, Any]:
        """Poll :meth:`get` until the document leaves a processing state.

        Resolves (returning the document) when the status is one of
        ``metadata_ready``, ``pending_signature``, ``pending_identity_review``,
        or ``certificated``. Readiness means processing is complete; an identity
        review can still hold certification. Raises
        :class:`~assinafy.errors.AssinafyError` if the status reaches a
        terminal failure (``failed``, ``rejected_by_signer``,
        ``rejected_by_user``, ``expired``) or if the timeout elapses.
        Polls again after a network error, HTTP 408, 429 or 5xx. Retry-After
        seconds extend the next interval up to the remaining timeout. Other
        HTTP errors, including 404, propagate immediately.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "document-id", "account_id": "account-id",
             "template_id": null, "name": "contract.pdf", "status": "metadata_ready",
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "verification_code": null, "verification_url": null,
             "assignment": null, "pages": [], "team_id": null,
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T03:54:17Z"}
        """
        doc_id = self._path_id(document_id, "Document ID")
        validate_wait_options(timeout, poll_interval)
        deadline = time.monotonic() + timeout
        attempts = 0
        self._logger.info(
            "Waiting for document to be ready",
            {"document_id": doc_id, "timeout": timeout},
        )

        while time.monotonic() < deadline:
            attempts += 1
            delay = poll_interval
            try:
                document = self.get(doc_id)
            except ApiError as err:
                if err.status_code not in {408, 429} and err.status_code < 500:
                    raise
                delay = max(delay, err.retry_after or 0)
                self._logger.warning(
                    "Error checking document status", {"status_code": err.status_code}
                )
            except NetworkError as err:
                self._logger.warning(
                    "Error checking document status", {"error_type": type(err).__name__}
                )
            else:
                status = document.get("status", "unknown")
                self._logger.debug(
                    "Document status check", {"attempts": attempts, "status": status}
                )
                if status in _READY_STATUSES:
                    return document
                if status in _FAILED_STATUSES:
                    raise AssinafyError(
                        f"Document processing failed with status: {status}",
                        {"status": status},
                    )
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(delay, remaining))

        raise AssinafyError(
            "Timeout waiting for document to be ready",
            {"document_id": doc_id, "attempts": attempts},
        )

    def download(
        self,
        document_id: str,
        artifact_name: DocumentArtifactName = "certificated",
        *,
        signer_access_code: str | None = None,
    ) -> bytes:
        """``GET /documents/{document_id}/download/{artifact_name}`` — raw bytes.

        Valid artifacts: ``original``, ``certificated``, ``certificate-page``,
        ``pades``, and ``bundle``. ``pades`` exists only for documents signed
        with ICP-Brasil certificates. Returns the raw PDF/ZIP bytes.
        With ``signer_access_code``, only ``original`` is available (other
        artifacts are refused before the request, as the API answers ``403``),
        and workspace credentials are omitted; signers receive the certified
        copy by e-mail or WhatsApp. With a code the API answers 400 while the
        signer's step has not started (sequential signing) and 410 once the
        code is closed, more than 30 minutes after the signer finished.
        ``bundle`` is a ZIP of the original, certificated and certificate-page
        artifacts, plus ``pades`` when the document has one.

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        artifact = self._require_id(artifact_name, "Artifact name")
        if artifact not in DOCUMENT_ARTIFACT_NAMES:
            raise ValidationError(f"Unknown document artifact: {artifact}")
        if signer_access_code is not None and artifact != "original":
            raise ValidationError("A signer access code can download only the original artifact")
        query = self._signer_query(signer_access_code) if signer_access_code is not None else {}
        return self._call_binary(
            "Failed to download document",
            lambda: self._http.get(f"documents/{doc_id}/download/{artifact}", params=query),
        )

    def thumbnail(
        self,
        document_id: str,
        *,
        artifact: str | None = None,
        signer_access_code: str | None = None,
    ) -> bytes:
        """``GET /documents/{document_id}/thumbnail`` — first-page thumbnail (image bytes).

        ``artifact="certificated"`` renders signatures and stamps for workspace
        callers. It returns 404 before certification and 503 with
        ``Retry-After`` while rendering is busy; it is refused locally with a
        signer code (the API answers 404). Other ``artifact`` values are ignored
        by the API. The API serves the plain thumbnail as privately cacheable
        for a day with an ``ETag``; signed renders are ``no-store``.
        An optional ``signer_access_code`` sends only that code; the API then
        answers 400 while the signer's step has not started (sequential
        signing) and 410 once the code is closed.
        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        query = _render_query(self, artifact, signer_access_code)
        return self._call_binary(
            "Failed to download document thumbnail",
            lambda: self._http.get(f"documents/{doc_id}/thumbnail", params=query),
        )

    def download_page(
        self,
        document_id: str,
        page_id: str,
        *,
        artifact: str | None = None,
        signer_access_code: str | None = None,
    ) -> bytes:
        """``GET /documents/{document_id}/pages/{page_id}/download`` — page image (image bytes).

        An optional ``signer_access_code`` sends only that code; the server
        checks that the signer can access the document, answering 400 while
        the signer's step has not started (sequential signing) and 410 once
        the code is closed.
        ``page_id`` comes from the ``pages[].id`` of :meth:`get` once metadata
        processing has produced page renders. ``artifact="certificated"``
        renders signatures and stamps for workspace callers, with the same
        404/503 behavior and caching as :meth:`thumbnail`. Certificate pages
        have no page IDs; digital-certificate seals are visible only in the
        PAdES artifact. The first signed render of a page takes longer, and a
        request that finds the pages being rendered waits up to 30 seconds; use
        a suitable client timeout and honor ``ApiError.retry_after`` on HTTP
        503. No automatic retry.

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        pid = self._path_id(page_id, "Page ID")
        query = _render_query(self, artifact, signer_access_code)
        return self._call_binary(
            "Failed to download page",
            lambda: self._http.get(f"documents/{doc_id}/pages/{pid}/download", params=query),
        )

    def activities(
        self, document_id: str, params: dict[str, Any] | None = None
    ) -> builtins.list[dict[str, Any]]:
        """``GET /documents/{document_id}/activities`` — event activity log.

        Returns one page, newest first, with 20 activities by default. ``params``
        accepts ``page``, ``per_page`` (sent as ``per-page``; at most 50, a
        larger value answers 50), and ``sort``: ``-id`` (default, newest
        first), ``id`` (oldest first), or ``event`` / ``-event`` to order by
        event name. Request successive pages until an empty list is returned to
        read the full history. Each activity's ``payload`` contains an
        event-specific snapshot, or ``[]`` for events that record nothing
        (``document_uploaded``, ``document_metadata_ready``,
        ``document_prepared``). The e-mail delivery events
        (``signature_request_delivered``, ``signature_request_opened``) reach
        subscribed webhooks only and are not part of this list.

        Example response (``data`` envelope unwrapped)::

            [{"id": 8257, "event": "document_uploaded",
              "message": "Documento criado.", "payload": [],
              "origin": {"ip": "192.0.2.1",
                         "location": {"city": "Example City", "region_code": "SC",
                                      "country": "BR", "timezone": "America/Sao_Paulo"},
                         "user-agent": "Assinafy-Python-SDK/v<package-version>"},
              "created_at": "2026-06-05T20:50:44Z"}]

        ``origin`` and its ``ip`` can be null. ``location`` is present when known,
        with any of ``city``, ``region``, ``region_code``, ``postal_code``,
        ``country``, ``continent``, ``latitude``, ``longitude``, ``timezone`` and
        ``metro_code``, all text. ``origin`` is personal data of whoever acted:
        store only what you need.

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_plain_list(
            "Failed to fetch document activities",
            lambda: self._http.get(f"documents/{doc_id}/activities", params=query),
        )

    def signer_capacities(self, document_id: str) -> builtins.list[dict[str, Any]]:
        """GET /documents/{documentId}/signer-capacities; no body.

        Returns [{"signer_id": "signer-id", "sign_as": "Witness"}] in assignment
        signer order, or [] before assignment. Omitted capacities read as Sign.
        A contact signing twice appears in consecutive rows, ordered by signer
        entries for virtual signing or first field per capacity for collect.
        Only this endpoint returns capacities; they are absent from webhooks.
        OAuth requires documents:read.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_plain_list(
            "Failed to fetch signer capacities",
            lambda: self._http.get(f"documents/{doc_id}/signer-capacities"),
        )

    def notification_history(self, document_id: str) -> builtins.list[dict[str, Any]]:
        """GET /documents/{documentId}/notification-history; no body.

        Returns [] before assignment, otherwise one entry per signer::

            [{"signer_id": "signer-id", "notification_history": [{
                "event": "signature_request", "status": "sent", "error_code": null,
                "error_message": null, "sent_at": "2026-11-24T12:00:00Z",
                "failed_at": null, "delivered_at": null, "opened_at": null}]}]

        Status is sent/delivered/opened/failed; timestamps are nullable ISO 8601.
        An open/click or WhatsApp read receipt is a hint, not proof of reading.
        A failed entry has a localized ``error_message`` and an ``error_code``:
        MailboxFull, AddressNotFound, AddressSuppressed, ContentRejected,
        MarkedAsSpam, NotOnWhatsapp, RecipientRestricted, NotSent or Unknown.
        OAuth requires documents:read.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_plain_list(
            "Failed to fetch notification history",
            lambda: self._http.get(f"documents/{doc_id}/notification-history"),
        )

    def watchers(self, document_id: str) -> builtins.list[dict[str, Any]]:
        """GET /documents/{documentId}/watchers; no body.

        Returns signer objects in the order set, excluding deleted contacts::

            [{"id": "signer-id", "full_name": "Example Watcher",
              "email": "watcher@example.com", "whatsapp_phone_number": null,
              "government_id": null, "has_accepted_terms": false,
              "language": null}]

        ``language`` is ``pt-BR``, ``en`` or null until the contact chooses one.

        Requires workspace credentials; OAuth applications receive 403.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_plain_list(
            "Failed to fetch document watchers",
            lambda: self._http.get(f"documents/{doc_id}/watchers"),
        )

    def set_watchers(
        self, document_id: str, watcher_ids: builtins.list[str]
    ) -> builtins.list[dict[str, Any]]:
        """PUT /documents/{documentId}/watchers.

        JSON: {"watcher_ids": ["signer-id"]}; [] clears the list. Returns the
        signer object array documented by watchers(). Up to ten workspace
        contacts with email; repeated IDs count once. Contacts receive a queued
        email when signing finishes, is declined or expires, with no file/link;
        a signer named as a watcher gets it besides their own notices.
        Watchers can change until the document ends. The server checks contact
        membership, email and document state (400). OAuth applications receive 403.
        """
        doc_id = self._path_id(document_id, "Document ID")
        if not isinstance(watcher_ids, list) or any(
            not isinstance(item, str) or not item.strip() for item in watcher_ids
        ):
            raise ValidationError("watcher_ids must be a list of nonempty contact IDs")
        ids = list(dict.fromkeys(watcher_ids))
        if len(ids) > 10:
            raise ValidationError("A document allows at most 10 watchers")
        return self._call_plain_list(
            "Failed to set document watchers",
            lambda: self._http.put(f"documents/{doc_id}/watchers", json={"watcher_ids": ids}),
        )

    def retention(self, document_id: str) -> dict[str, Any]:
        """``GET /documents/{document_id}/retention`` — read an announced hiding date.

        No body. Requires an owner on an eligible plan. OAuth apps receive 403.
        Response: ``{"deletes_on": "2027-01-08", "kept": false}``. The date is
        null until owners are notified. Erasure follows hiding by 30 days.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_dict(
            "Failed to fetch document retention",
            lambda: self._http.get(f"documents/{doc_id}/retention"),
        )

    def keep(self, document_id: str) -> dict[str, Any]:
        """``PUT /documents/{document_id}/retention/keep`` — exempt a document permanently.

        No body. Cancels an announced hiding. Repeating the call has no effect.
        Requires an owner on an eligible plan. OAuth applications receive 403.
        Response: ``{"deletes_on": null, "kept": true}``.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_dict(
            "Failed to keep document", lambda: self._http.put(f"documents/{doc_id}/retention/keep")
        )

    def list_hidden(
        self, params: dict[str, Any] | None = None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/document-retention/hidden`` — list restorable documents.

        Owners on any plan, including after disabling retention. OAuth apps
        receive 403. No body. Query ``page=1&per-page=20`` (SDK alias ``per_page``).
        Up to 100 per page, most recently hidden first. Name can be null::

            {"data": [{"id": "doc", "name": "Agreement.pdf",
                       "hidden_on": "2027-01-08", "erases_on": "2027-02-07"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        acc_id = self._account_id(account_id)
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        if query.keys() - {"page", "per-page"}:
            raise ValidationError("Unknown hidden document query fields")
        for key, value in query.items():
            if type(value) is not int or value < 1:
                raise ValidationError(f"{key} must be a positive integer")
        return self._call_list(
            "Failed to list hidden documents",
            lambda: self._http.get(f"accounts/{acc_id}/document-retention/hidden", params=query),
        )

    def restore_hidden(self, document_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/document-retention/hidden/{document_id}/restore``.

        No body. Owners on any plan can restore a hidden document to its team
        and permanently exempt it from retention. OAuth apps receive 403.
        Response after restoration: ``{"deletes_on": null, "kept": true}``.
        A visible document keeps its current state. Member-deleted documents
        return 404. Once erasure starts the API returns 410.
        """
        acc_id = self._account_id(account_id)
        doc_id = self._path_id(document_id, "Document ID")
        path = f"accounts/{acc_id}/document-retention/hidden/{doc_id}/restore"
        return self._call_dict("Failed to restore hidden document", lambda: self._http.put(path))

    def delete(self, document_id: str, *, unassigned_only: bool | None = None) -> None:
        """``DELETE /documents/{document_id}`` — delete a document.

        The API only permits deletion when the document is in a deletable
        status (``metadata_ready``, ``expired``, ``pending_signature``,
        ``pending_identity_review``, ``rejected_by_signer``, ``rejected_by_user``,
        ``failed``). A document out for signature or awaiting identity review
        is first cancelled, as :meth:`cancel` does, which notifies its signers.
        ``unassigned_only=True`` (query ``unassigned_only=true``) deletes the
        document only when it has no assignment and never cancels one; an
        assigned document then answers 409 with ``ApiError.code``
        ``DocumentAssigned``. A scheduled send that has not run yet is not an
        assignment. A certificated, uploading or processing document
        answers 400, and a document in an open envelope 409 ``EnvelopeOpen``.
        Request body: none. OpenAPI returns ``data: []`` on success; the SDK
        maps that empty result to ``None``.
        """
        doc_id = self._path_id(document_id, "Document ID")
        if unassigned_only is not None and not isinstance(unassigned_only, bool):
            raise ValidationError("unassigned_only must be boolean")
        query = {} if unassigned_only is None else {"unassigned_only": str(unassigned_only).lower()}
        return self._call_void(
            "Failed to delete document",
            lambda: self._http.delete(f"documents/{doc_id}", params=query),
        )

    def cancel(self, document_id: str) -> dict[str, Any]:
        """``PUT /documents/{document_id}/cancel`` — cancel and keep a document.

        Cancels a document out for signature (``pending_signature``) or held
        for an identity review (``pending_identity_review``): it moves to
        ``rejected_by_user``, its signers and owner are told, and the document,
        its files and history stay. Request body: none.

        Refusals surface as :class:`~assinafy.errors.ApiError`: ``400`` when the
        document is in another status; ``409`` with ``code`` ``DocumentClosed``
        once every signer has signed (certification is underway or done), or
        ``EnvelopeOpen`` for a document of an open envelope — cancel the
        envelope or remove the document from it instead.

        Example response (``data`` envelope unwrapped; the complete document
        shape documented on :class:`DocumentResource`)::

            {"resource": "document", "id": "document-id",
             "account_id": "account-id", "name": "contract.pdf",
             "status": "rejected_by_user", "is_closed": true,
             "decline_reason": null, "declined_by": null, "tags": [],
             "assignment": {"resource": "assignment", "id": "assignment-id"},
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T04:10:02Z"}
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_dict(
            "Failed to cancel document",
            lambda: self._http.put(f"documents/{doc_id}/cancel"),
        )

    def create_from_template(
        self,
        template_id: str,
        signers: builtins.list[dict[str, Any]],
        options: dict[str, Any] | None = None,
        account_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/templates/{template_id}/documents``.

        ``signers`` assigns the template's signing roles. Each entry requires
        ``role_id`` and either an existing signer ``id`` or ``email``. With
        ``email``, the API reuses that workspace signer or creates one using
        ``name`` and optional ``whatsapp_phone_number``. When both are sent,
        ``id`` takes precedence. Every Signer role needs an entry; CopyReceiver
        entries are optional, and Editor roles are filled through
        ``editor_fields`` only. Optional ``sign_as`` sets a signing role's
        certificate capacity (default Sign). Copy receivers ignore it. The API requires
        contiguous signing ``step`` values and a DigitalCertificate signer to
        be alone in its step; copy-receiver roles ignore ``step``. At most one
        notification method is allowed per template signer. ``embedded=True``
        uses an iframe session (Email/Whatsapp only, Embed feature required),
        returns a null signing link and still sends the normal invitation. A template role
        with placed fields produces a collect assignment and therefore cannot
        use ``DigitalCertificate``, which requires a virtual assignment.

        ``options`` may include string ``name``/``message``, ISO 8601
        ``expires_at`` (a missing offset means UTC; a date means 23:59 UTC that
        day, at least one hour in the future), ``editor_fields`` entries shaped as
        ``{"field_id": "...", "value": "..."}``, a list of tag names, and
        ``team_id`` to file the document under a team the caller belongs to
        (403 ``PlanRestricted`` without the Teams plan feature).
        Set ``require_signature_image=True`` in ``options`` for the generated
        assignment to require a signature image on virtual documents.
        Certificate signers are exempt. False, null and omission keep the default.
        On paid plans ``hide_signers=True`` hides the signers from each other
        and ``hide_signer_count=True`` also hides how many they are, as on
        :meth:`~assinafy.resources.assignments.AssignmentResource.create`.
        Every placed Editor field needs a value: non-empty text, a number or
        ``True`` for a checkbox.
        A team template always assigns its team to the new document. Omit
        ``team_id`` or match that team. For a workspace template an empty
        ``team_id`` means no team. Tag names allow up to 64 characters
        after trimming and collapsing whitespace. Missing tags are created
        and merged with the template's defaults. One request takes at most 1000
        names, not counting those defaults.
        ``max_total_credits`` caps spending at a finite,
        nonnegative number (numeric text accepted). A higher estimate returns
        HTTP 409 ``CreditCeilingExceeded`` without charges; if costs rise during
        background processing the document fails without charges instead.
        Numeric expiration values/text are Unix seconds, fractions dropped;
        None, zero and empty text mean no expiration.

        ``idempotency_key`` sends the optional ``Idempotency-Key`` header.
        Use printable ASCII without leading or trailing spaces for the key.
        Use a new, case-sensitive key per intended document. A retry with the
        same key returns the first document without creating or charging again,
        regardless of body changes. The key belongs to this template and never
        expires: a failed document still answers it, deletion returns HTTP 404,
        and an in-progress request returns HTTP 409 ``IdempotencyKeyInUse``.
        Rejection before the job is queued leaves the key free. The SDK makes
        one request per call and never retries automatically.

        Example request body (JSON)::

            {"signers": [{"role_id": "role-1", "email": "signer@example.com",
                          "name": "Example Signer", "verification_method": "Email",
                          "notification_methods": ["Email"], "step": 1}],
             "require_signature_image": true,
             "name": "NDA - Example Signer", "message": "Please sign.",
             "expires_at": "2030-12-31T23:59:59Z",
             "editor_fields": [{"field_id": "field-id", "value": "Contract terms"}],
             "tags": ["Contracts"]}

        Returns the uploaded document with ``assignment: null``. Assignment
        creation runs in the background: poll :meth:`get` for
        ``pending_signature`` or listen for ``assignment_created``. On failure
        the document becomes ``failed`` and emits ``document_processing_failed``
        with the reason; nothing is charged.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "document-id", "account_id": "account-id",
             "template_id": "template-id", "name": "contract.pdf", "status": "uploaded",
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "assignment": null, "pages": [], "team_id": null,
             "verification_code": null, "verification_url": null,
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T03:54:17Z"}
        """
        tmpl_id = self._path_id(template_id, "Template ID")
        acc_id = self._account_id(account_id)
        headers = idempotency_headers(idempotency_key)
        if not isinstance(signers, list) or not signers:
            raise ValidationError("At least one signer is required")
        _validate_template_signers(signers)
        option_values = _validate_template_options(options)
        _validate_tag_count(option_values.get("tags", []))
        body: dict[str, Any] = {
            **option_values,
            "signers": [clean_params(signer) for signer in signers],
        }
        self._logger.info(
            "Creating document from template",
            {"template_id": tmpl_id, "account_id": acc_id},
        )
        return self._call_dict(
            "Failed to create document from template",
            lambda: self._http.post(
                f"accounts/{acc_id}/templates/{tmpl_id}/documents",
                json=body,
                headers=headers,
            ),
        )

    def estimate_cost_from_template(
        self,
        template_id: str,
        signers: builtins.list[dict[str, Any]],
        account_id: str | None = None,
        *,
        require_signature_image: bool | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/templates/{template_id}/documents/estimate-cost``.

        Takes the ``signers`` and ``options`` of :meth:`create_from_template`, so
        one set of arguments can be priced and then sent. Only ``role_id`` is
        required per signer; contact details, capacity and options change no
        cost. Options are validated as on creation, except for the number of
        tags. ``hide_signers`` and
        ``hide_signer_count`` get the same refusals as on creation.
        ``require_signature_image`` is also accepted as a keyword, which takes
        precedence over the same key in ``options``. Avoid
        ``DigitalCertificate`` for a role with placed fields: that template
        produces a collect assignment, while certificate signing requires a
        virtual assignment.

        Example request body (JSON)::

            {"signers": [{"role_id": "role-1", "verification_method": "Email"}],
             "name": "NDA - Example Signer", "tags": ["Contracts"],
             "require_signature_image": true}

        Returns a cost-estimate object (``data`` envelope unwrapped) with the
        same shape as :meth:`assinafy.resources.assignments.AssignmentResource.estimate_cost`.

        Example response (``data`` envelope unwrapped)::

            {"documents": 1, "credits": 0.45, "needs_extra_document": false,
             "extra_document_cost": 0, "total_credits": 0.45,
             "breakdown": [{"code": "NotificationWhatsapp",
                            "name": "Whatsapp Notification", "cost": 0.45,
                            "quantity": 1, "unit_cost": 0.45}],
             "document_balance": 66, "credit_balance": 0,
             "has_sufficient_resources": true, "blocking_reason": null,
             "message": null}
        """
        tmpl_id = self._path_id(template_id, "Template ID")
        acc_id = self._account_id(account_id)
        if not isinstance(signers, list) or not signers:
            raise ValidationError("At least one signer is required")
        _validate_template_signers(signers, estimate=True)
        option_values = _validate_template_options(options)
        if require_signature_image is not None:
            validate_optional_bool(require_signature_image, "require_signature_image")
            option_values["require_signature_image"] = require_signature_image
        body = {**option_values, "signers": [clean_params(signer) for signer in signers]}
        return self._call_dict(
            "Failed to estimate cost from template",
            lambda: self._http.post(
                f"accounts/{acc_id}/templates/{tmpl_id}/documents/estimate-cost",
                json=body,
            ),
        )

    def verify(self, signature_hash: str) -> dict[str, Any]:
        """``GET /documents/{signature_hash}/verify`` — public signature verification.

        ``signature_hash`` is the hash found on a signed document; a document's
        ``verification_code`` is accepted in the same position. No credentials
        are required. Complete unwrapped response for a valid document::

            {"hash": "0000000000000000000000000000000000000000",
             "id": "document-id",
             "agreement_code": "550E8400-E29B-41D4-A716-446655440000",
             "status": "certificated", "page_count": "1",
             "signer_count": "1", "completed_count": 1,
             "completed_at": "2026-06-03T03:54:16Z",
             "certificated_at": "2026-06-03T03:54:17Z",
             "verified_at": "2026-06-03T03:55:00Z", "is_valid": true,
             "message": "", "erased_at": null}

        After retention erases a document, its hash and dates remain verifiable.
        ``erased_at`` records when erasure occurred.
        ``certificated_at`` is null when no certification event is recorded.
        ``completed_at`` is when the last signature was made; ``verified_at``
        is the time of this request, not of signing or certification.
        ``signer_count`` and ``completed_count`` are null on a document sent
        with ``hide_signer_count``.
        ``agreement_code`` is the agreement code printed on the document
        certificate. It is nullable: it can be ``None`` (or absent) even when
        ``is_valid`` is true, so never assume a
        string. An unknown hash, or one of a document that is not signed, is
        also a successful (HTTP 200) verification response, with
        ``is_valid: false``, a ``message`` giving the reason, and null
        document-specific fields rather than an HTTP error.

        Request body: none.
        """
        h = self._path_id(signature_hash, "Signature hash")
        return self._call_dict(
            "Failed to verify document",
            lambda: self._http.get(f"documents/{h}/verify"),
        )

    def public_info(self, document_id: str) -> dict[str, Any]:
        """``GET /public/documents/{document_id}`` — public metadata, no auth required.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "1031ff86...", "name": "sdk.pdf",
             "page_count": "1", "created_by": "Acme Inc."}

        ``page_count`` is text. ``created_by`` names the sender or the workspace.

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        return self._call_dict(
            "Failed to fetch public document information",
            lambda: self._http.get(f"public/documents/{doc_id}"),
        )

    def send_token(
        self,
        document_id: str,
        recipient: str | None = None,
        channel: str | None = None,
        *,
        email: str | None = None,
    ) -> dict[str, Any]:
        """``PUT /public/documents/{document_id}/send-token`` — resend an email invitation.

        Sends the existing invitation link and verification code so the signer can
        view it. The document must be pending signature and ``recipient`` must
        be the email address of a signer who has not signed yet. ``email`` is
        the only supported channel: ``channel`` defaults to ``"email"`` and any
        other value raises :class:`~assinafy.errors.ValidationError`. The
        keyword ``email=`` is kept as an alias of ``recipient`` and sends the
        same body. Public endpoint: no client credentials are sent.
        The API resends the existing link/code without renewing it, at most once
        per two minutes per signer across an envelope. The deadline must not
        have passed and the signer's turn must have started. HTTP 200 means
        accepted, not delivered; a failed send may still count toward the limit.

        Request body (JSON; both fields required)::

            {"channel": "email", "recipient": "signer@example.com"}

        Example response (``data`` envelope unwrapped)::

            {"document": {"resource": "document", "id": "a94f...",
                          "name": "Contract.pdf", "page_count": "3",
                          "created_by": "Acme Inc."},
             "channel": "email", "recipient": "signer@example.com"}
        """
        doc_id = self._path_id(document_id, "Document ID")
        if email is not None and recipient is not None:
            raise ValidationError("Use email or recipient, not both")
        if channel is not None and channel != "email":
            raise ValidationError('Channel must be "email"')
        body = {"channel": "email", "recipient": validate_email(email or recipient, "Recipient")}
        return self._call_dict(
            "Failed to send document token",
            lambda: self._http.put(f"public/documents/{doc_id}/send-token", json=body),
        )

    def list_tags(
        self,
        document_id: str,
        account_id: str | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``GET /accounts/{account_id}/documents/{document_id}/tags`` — list document tags.

        Optional query: ``expand`` requests ``in_use``, ``documents_count``,
        ``templates_count`` and ``default_for_templates_count`` as in :class:`TagResource`.

        Example response (``data`` envelope unwrapped)::

            [{"id": "1031ff86...", "name": "Contracts",
              "color": null, "created_at": "2026-06-05T20:50:43Z",
              "updated_at": "2026-06-05T20:50:43Z"}]

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        doc_id = self._path_id(document_id, "Document ID")
        query = tag_query(expand)
        return self._call_plain_list(
            "Failed to list document tags",
            lambda: self._http.get(f"accounts/{acc_id}/documents/{doc_id}/tags", params=query),
        )

    def replace_tags(
        self,
        document_id: str,
        tags: builtins.list[str],
        account_id: str | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``PUT /accounts/{account_id}/documents/{document_id}/tags`` — replace all tags.

        Replaces all document tags. An empty list detaches every tag. ``tags``
        holds names, not IDs: each one selects the workspace tag of that name,
        ignoring case, accents and repeated whitespace, or creates it. One
        request takes at most 1000 names.

        Example request body (JSON)::

            {"tags": ["Contracts"]}

        Returns the resulting tag list (``data`` envelope unwrapped).

        Optional query: ``expand`` requests ``in_use``, ``documents_count``,
        ``templates_count`` and ``default_for_templates_count`` as in :class:`TagResource`.

        Example response (``data`` envelope unwrapped)::

            [{"id": "1031ff86...", "name": "Contracts",
              "color": null, "created_at": "2026-06-05T20:50:43Z",
              "updated_at": "2026-06-05T20:50:43Z"}]
        """
        acc_id = self._account_id(account_id)
        doc_id = self._path_id(document_id, "Document ID")
        body = {"tags": _validate_tag_names(tags)}
        query = tag_query(expand)
        return self._call_plain_list(
            "Failed to replace document tags",
            lambda: self._http.put(
                f"accounts/{acc_id}/documents/{doc_id}/tags",
                json=body,
                params=query,
            ),
        )

    def append_tags(
        self,
        document_id: str,
        tags: builtins.list[str],
        account_id: str | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``POST /accounts/{account_id}/documents/{document_id}/tags`` — add tags.

        Adds tags without removing existing ones, by name as on
        :meth:`replace_tags`, at most 1000 per request.
        An empty list leaves the document unchanged.

        Example request body (JSON)::

            {"tags": ["Contracts"]}

        Returns the resulting tag list (``data`` envelope unwrapped).

        Optional query: ``expand`` requests ``in_use``, ``documents_count``,
        ``templates_count`` and ``default_for_templates_count`` as in :class:`TagResource`.

        Example response (``data`` envelope unwrapped)::

            [{"id": "1031ff86...", "name": "Contracts",
              "color": null, "created_at": "2026-06-05T20:50:43Z",
              "updated_at": "2026-06-05T20:50:43Z"}]
        """
        acc_id = self._account_id(account_id)
        doc_id = self._path_id(document_id, "Document ID")
        body = {"tags": _validate_tag_names(tags)}
        query = tag_query(expand)
        return self._call_plain_list(
            "Failed to append document tags",
            lambda: self._http.post(
                f"accounts/{acc_id}/documents/{doc_id}/tags",
                json=body,
                params=query,
            ),
        )

    def detach_tag(
        self,
        document_id: str,
        tag_id: str,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``DELETE /accounts/{account_id}/documents/{document_id}/tags/{tag_id}``.

        Detaches one tag from a document. The tag resource itself is not deleted.
        The API answers 404 for a document outside the workspace or filed under
        a team the caller does not see. Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"detached": true}
        """
        acc_id = self._account_id(account_id)
        doc_id = self._path_id(document_id, "Document ID")
        tid = self._path_id(tag_id, "Tag ID")
        return self._call_dict(
            "Failed to detach document tag",
            lambda: self._http.delete(f"accounts/{acc_id}/documents/{doc_id}/tags/{tid}"),
        )

    def move_to_team(self, document_id: str, team_id: str | None) -> dict[str, Any]:
        """``PUT /documents/{document_id}/team`` — file a document under a team.

        ``team_id`` names the team. Only owners may move a document out of a
        team with ``None`` (JSON null) or ``""``. An owner moves any document;
        its sender moves it into a team they belong to. A document of an
        envelope moves with its envelope. Filing under a team needs the Teams
        plan feature (403 ``PlanRestricted`` otherwise); a caller who is not
        allowed to move the document also receives 403.

        Example request body (JSON)::

            {"team_id": "team-id"}

        Example response (``data`` envelope unwrapped): the complete document
        shape documented on :class:`DocumentResource`, with ``"team_id":
        "team-id"``.
        """
        doc_id = self._path_id(document_id, "Document ID")
        body = build_team_target(team_id)
        return self._call_dict(
            "Failed to move document to team",
            lambda: self._http.put(f"documents/{doc_id}/team", json=body),
        )


def _render_query(
    resource: DocumentResource, artifact: str | None, signer_access_code: str | None
) -> dict[str, Any]:
    if artifact is not None and not isinstance(artifact, str):
        raise ValidationError("artifact must be a string")
    if artifact == "certificated" and signer_access_code is not None:
        raise ValidationError("Signed renders are not available with a signer access code")
    query = resource._signer_query(signer_access_code) if signer_access_code is not None else {}
    return {**query, **clean_params({"artifact": artifact})}


def _validate_upload(buffer: bytes, file_name: str) -> str:
    """Check the upload and return the media type of its ``file`` part."""
    if not buffer:
        raise ValidationError("File buffer is empty", {"file_name": file_name})
    media_type = _UPLOAD_MEDIA_TYPES.get(os.path.splitext(file_name)[1].lower())
    if media_type is None:
        raise ValidationError(
            "Only PDF, DOC, DOCX and ODT files are supported", {"file_name": file_name}
        )
    if len(buffer) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            "File size exceeds maximum allowed (25MB)",
            {"file_size": len(buffer), "max_size": MAX_UPLOAD_BYTES},
        )
    return media_type


def _validate_tag_count(tags: list[Any]) -> None:
    if len(tags) > 1000:
        raise ValidationError("At most 1000 tags are allowed per request")


def _validate_tag_names(tags: list[str]) -> list[str]:
    if not isinstance(tags, list):
        raise ValidationError("tags must be a list")
    _validate_tag_count(tags)
    if any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        raise ValidationError("Tag names must be non-empty strings", {"tags": tags})
    return tags


def _validate_template_signers(signers: list[dict[str, Any]], *, estimate: bool = False) -> None:
    for signer in signers:
        if not isinstance(signer, dict):
            raise ValidationError("Template signers must be objects")
        unknown = signer.keys() - _TEMPLATE_SIGNER_FIELDS
        if unknown:
            raise ValidationError(f"Unknown template signer fields: {', '.join(sorted(unknown))}")
        if not isinstance(signer.get("role_id"), str) or not signer["role_id"].strip():
            raise ValidationError("Template signer role_id is required")
        if not estimate and signer.get("id") is None and signer.get("email") is None:
            raise ValidationError("Template signer id or email is required")
        if signer.get("email") is not None:
            validate_email(signer["email"])
        for key in ("id", "name", "whatsapp_phone_number"):
            value = signer.get(key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValidationError(f"Template signer {key} must be a non-empty string")
        verification = signer.get("verification_method")
        notifications = signer.get("notification_methods")
        validate_signer_methods(verification, notifications, signer.get("embedded"))
        validate_signer_capacity(signer.get("sign_as"))
        step = signer.get("step")
        if step is not None and (not isinstance(step, int) or isinstance(step, bool) or step < 1):
            raise ValidationError("Template signer step must be a positive integer")


def _is_editor_value(value: Any) -> bool:
    """Accept non-empty text, a finite number or ``True``, as the API does."""
    if isinstance(value, float):
        return math.isfinite(value)
    return value is not False and isinstance(value, (str, int)) and value != ""


def _validate_template_options(options: dict[str, Any] | None) -> dict[str, Any]:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise ValidationError("Template options must be a mapping")
    unknown = options.keys() - _TEMPLATE_OPTIONS
    if unknown:
        raise ValidationError(f"Unknown template options: {', '.join(sorted(unknown))}")
    name = options.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ValidationError("Template document name must be a non-empty string")
    message = options.get("message")
    if message is not None and not isinstance(message, str):
        raise ValidationError("Template message must be a string")
    expires_at = options.get("expires_at")
    if expires_at is not None:
        validate_expiration(expires_at, "expires_at")
    validate_credit_ceiling(options.get("max_total_credits"))
    validate_optional_bool(options.get("require_signature_image"), "require_signature_image")
    # Only the server knows which roles sign, so it checks their methods.
    validate_hidden_signers(options, [])
    if "team_id" in options:
        build_team_target(options["team_id"])
    tags = options.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            raise ValidationError("Template tags must be a list of names")
        for tag in tags:
            validate_tag_name(tag)
    editor_fields = options.get("editor_fields")
    if editor_fields is not None and (
        not isinstance(editor_fields, list)
        or any(
            not isinstance(field, dict)
            or field.keys() != {"field_id", "value"}
            or not isinstance(field["field_id"], str)
            or not field["field_id"].strip()
            or not _is_editor_value(field["value"])
            for field in editor_fields
        )
    ):
        raise ValidationError(
            "Template editor_fields need field_id and a text, number or true value"
        )
    return clean_params(options)
