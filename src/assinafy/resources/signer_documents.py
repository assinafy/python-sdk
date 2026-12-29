from __future__ import annotations

import builtins
from typing import Any

from ..errors import ValidationError
from ..types import DOCUMENT_ARTIFACT_NAMES, DocumentArtifactName
from ..utils import QUERY_PARAM_ALIASES, clean_params, normalize_expand, validate_decline_reason
from .base import BaseResource


class SignerDocumentResource(BaseResource):
    """Signer-facing document endpoints.

    Every method that takes ``signer_access_code`` rejects a missing or blank
    code before sending anything, and the request carries only that code —
    never the client's API key or bearer token. Listing and searching a signer's
    documents with the workspace credentials is a separate, explicit call:
    :meth:`list_as_workspace` and :meth:`search_as_workspace`. Original downloads
    require the signer code; certified copies use a token from the sent link.
    Both omit workspace credentials.
    """

    def current(
        self,
        signer_id: str,
        signer_access_code: str,
        *,
        expand: str | builtins.list[str] | None = None,
    ) -> dict[str, Any]:
        """``GET /signers/{signer_id}/document?signer-access-code=...``.

        Returns the complete unwrapped
        :class:`~assinafy.resources.documents.DocumentResource` payload for the
        document the signer is currently expected to act on. ``current_signer``
        contains their verification/notification methods and completion state.
        ``expand="envelope"`` adds the code's envelope ``{id, name}`` or null,
        even if its own document was removed from the envelope. This endpoint
        works before certificate/biometric signers confirm their data.
        Read ``require_scroll_to_end`` via ``assignments.get_for_signer()``
        with that expansion. Signer reads omit workspace-only ``has_contract``.
        After the signer finishes all their documents for more than 30 minutes
        (or the workspace is deleted), the code is closed. The response then
        contains only ``id``, ``name``, ``status``, ``current_signer`` (id,
        verification_method, notification_methods, completed),
        ``is_signer_access_closed: true``, ``certified_copy`` and any requested
        ``envelope``. ``certified_copy`` has ``available``, nullable
        ``notification_method`` and nullable ``resends_left``. These status/copy
        keys also accompany open-code reads. Other signer operations return
        410 for a closed code; :meth:`request_certified_copy` remains available.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "document-id", "account_id": "account-id",
             "template_id": null, "team_id": null, "name": "contract.pdf",
             "status": "metadata_ready",
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "assignment": {"resource": "assignment", "id": "assignment-id",
                            "document_id": "document-id",
                            "created_at": "2026-06-03T03:54:16Z",
                            "sender_email": "sender@example.com", "method": "virtual",
                            "expires_at": null, "message": null, "items": []},
             "current_signer": {"resource": "signer", "id": "signer-id",
                                "full_name": "Example Signer", "email": "signer@example.com",
                                "whatsapp_phone_number": null, "government_id": null,
                                "has_accepted_terms": true, "verification_method": "Email",
                                "notification_methods": ["Email"], "completed": false},
             "is_signer_access_closed": false,
             "certified_copy": {"available": false, "notification_method": null,
                                "resends_left": null},
             "verification_code": null, "verification_url": null, "pages": [],
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T03:54:17Z"}
        """
        sid = self._path_id(signer_id, "Signer ID")
        query = self._signer_query(
            signer_access_code, expand=normalize_expand(expand, frozenset({"envelope"}))
        )
        return self._call_dict(
            "Failed to fetch current signer document",
            lambda: self._http.get(f"signers/{sid}/document", params=query),
        )

    def list(
        self,
        signer_id: str,
        signer_access_code: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``GET /signers/{signer_id}/documents?signer-access-code=...``.

        ``params`` accepts ``page``, ``per_page`` (sent as ``per-page``; 20 by
        default, at most 50), ``envelope_id``, ``search`` (document or signer name
        or email), ``status`` (comma-separated, any match), ``method`` (virtual or
        collect) and ``sort`` (name or updated_at, prefix with - for descending,
        default -updated_at). The API ignores ``tags`` for signer access.
        Other keys are forwarded for compatibility. The signer access code
        is required and is the only credential sent; an invalid code returns
        401. Use :meth:`list_as_workspace` to list with the workspace API key or
        bearer token instead.
        ``signer_id`` must be the code's signer (otherwise HTTP 403). Only
        documents whose signing step has been reached are listed (for an
        envelope code, only that envelope's). Their assignments omit
        ``signing_urls``, carry only this signer's ``items`` and null the
        contact fields of other signers and copy receivers.
        Signer-code rows include ``is_readable``. When false, open the document
        from its own invitation to complete its checks before reading files or
        pages. True can include an identity check awaiting review. It does not
        establish approval or override signing order or closure.
        HTTP 400 carries code ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired`` or ``IdentityVerificationRequired``
        while verification is not done, and ``SignerDataUnconfirmed`` or
        ``TermsNotAccepted`` for a certificate signer who has not confirmed
        their data or accepted the terms; a sequential
        step that has not started is a plain 400. A closed code returns 410.
        Returns ``{"data": [Document, ...], "meta": {...}}`` where each item
        has the complete :class:`~assinafy.resources.documents.DocumentResource`
        shape and ``meta`` contains the four documented pagination integers.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"resource": "document", "id": "document-id", "account_id": "account-id",
             "template_id": null, "team_id": null, "name": "contract.pdf",
             "status": "pending_signature", "is_readable": true,
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "assignment": null, "pages": [],
             "verification_code": null, "verification_url": null,
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T03:54:17Z"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        access_code = self._require_id(signer_access_code, "Signer access code")
        return self._list_documents(signer_id, params, access_code)

    def list_as_workspace(
        self,
        signer_id: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``GET /signers/{signer_id}/documents`` with the workspace credentials.

        Lists the documents of a signer that belongs to the client's workspace,
        authenticated with the configured API key or bearer token. No signer
        access code is sent. Use the filters and pagination of :meth:`list`
        plus ``tags`` (comma-separated tag IDs, all must match). HTTP 404 means
        the signer is not in the workspace.
        Returns the same ``{"data": [Document, ...], "meta": {...}}`` shape as
        :meth:`list`.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"resource": "document", "id": "document-id",
              "account_id": "account-id", "name": "contract.pdf",
              "template_id": null, "team_id": null, "status": "metadata_ready",
              "artifacts": {"original": "https://api.example/document/original"},
              "is_closed": false, "signing_url": "https://app.example/sign/document-id",
              "decline_reason": null, "declined_by": null, "tags": [],
              "assignment": null, "pages": [],
              "verification_code": null, "verification_url": null,
              "created_at": "2026-06-03T03:54:16Z",
              "updated_at": "2026-06-03T03:54:17Z"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        return self._list_documents(signer_id, params, None)

    def _list_documents(
        self,
        signer_id: str,
        params: dict[str, Any] | None,
        access_code: str | None,
        *,
        compact: bool = False,
        search: str | None = None,
        envelope_id: str | None = None,
    ) -> dict[str, Any]:
        sid = self._path_id(signer_id, "Signer ID")
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        if "signer-access-code" in cleaned:
            raise ValidationError("Pass signer_access_code separately from params")
        for key, value in (("search", search), ("envelope_id", envelope_id)):
            if value is not None:
                if key in cleaned:
                    raise ValidationError(f"Pass {key} only once")
                cleaned[key] = value
        if "envelope_id" in cleaned:
            self._path_id(cleaned["envelope_id"], "Envelope ID")
        if access_code is not None:
            cleaned = self._signer_query(access_code, **cleaned)
        path = f"signers/{sid}/documents"
        if compact:
            path += "/search"
        return self._call_list(
            "Failed to search signer documents" if compact else "Failed to list signer documents",
            lambda: self._http.get(path, params=cleaned),
        )

    def search(
        self,
        signer_id: str,
        signer_access_code: str,
        search: str | None = None,
        *,
        envelope_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``GET /signers/{signer_id}/documents/search?signer-access-code=...``.

        Compact counterpart to :meth:`list`. Pass the same filters and pagination
        in ``params``, for example ``{"method": "virtual", "page": 2, "per_page": 10}``.
        Supply the partial match ``search`` and ``envelope_id`` once each, directly
        or in ``params``. Returns document rows without ``assignment`` or ``pages``.
        Pagination headers add ``meta`` as in :meth:`list`.

        Only the signer access code is sent. For workspace credentials use
        :meth:`search_as_workspace`.
        ``signer_id`` must match the access code's signer (HTTP 403 otherwise).
        Only reached signing steps are included (for an envelope code, only
        that envelope's documents); ``signing_urls`` are omitted from each
        assignment. HTTP 400 carries the same verification, data-confirmation
        and terms codes as :meth:`list`; a closed code returns 410.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"id": "document-id", "account_id": "account-id",
             "template_id": null, "team_id": null, "name": "contract.pdf",
             "status": "metadata_ready",
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "verification_code": null, "verification_url": null,
             "created_at": "2026-06-03T03:54:16Z",
             "updated_at": "2026-06-03T03:54:17Z"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        access_code = self._require_id(signer_access_code, "Signer access code")
        return self._list_documents(
            signer_id, params, access_code, compact=True, search=search, envelope_id=envelope_id
        )

    def search_as_workspace(
        self,
        signer_id: str,
        search: str | None = None,
        *,
        envelope_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``GET /signers/{signer_id}/documents/search`` with the workspace credentials.

        Searches the documents of a signer that belongs to the client's
        workspace, authenticated with the configured API key or bearer token;
        no signer access code is sent. Use the same arguments and response
        as :meth:`search`, including optional pagination metadata. As in
        :meth:`list_as_workspace`, ``params`` can filter by ``tags``. HTTP 404 means
        the signer is not in the workspace.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"data": [{"id": "document-id",
              "account_id": "account-id", "name": "contract.pdf",
              "template_id": null, "team_id": null, "status": "metadata_ready",
              "artifacts": {"original": "https://api.example/document/original"},
              "is_closed": false, "signing_url": "https://app.example/sign/document-id",
              "decline_reason": null, "declined_by": null, "tags": [],
              "verification_code": null, "verification_url": null,
              "created_at": "2026-06-03T03:54:16Z",
              "updated_at": "2026-06-03T03:54:17Z"}],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}
        """
        return self._list_documents(
            signer_id, params, None, compact=True, search=search, envelope_id=envelope_id
        )

    def sign_multiple(
        self,
        document_ids: builtins.list[str],
        signer_access_code: str,
        *,
        scrolled_to_end: bool | None = None,
    ) -> None:
        """``PUT /signers/documents/sign-multiple?signer-access-code=...``.

        Set the query flag ``scrolled_to_end=True`` only after the signer has
        scrolled to the end of every listed document. A required declaration
        missing from the request returns 400 ScrollToEndRequired. A document
        sent with ``require_signature_image`` needs a stored signature image.
        HTTP 400 ``SignatureMissing`` means the signer must upload one first.

        Signs several virtual documents in one call. Each must be pending
        signature and ready for this signer at the current signing step; an
        envelope code signs only that envelope's documents. A listed document
        the signer already signed is left as it is. Invalid document state or
        method returns HTTP 400; unknown document IDs return HTTP 404 and a
        closed code 410. A 400 a client can act on carries code
        ``SignerDataUnconfirmed``, ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired``, ``IdentityVerificationRequired``,
        ``TermsNotAccepted`` (certificate signer) or
        ``DigitalCertificateRequired`` (the signer signs with a certificate on
        the signing page, never through this route). HTTP 403 means the code is
        an approver's, and 409 that the signer was replaced or handed a
        document off meanwhile.

        Example request body (JSON)::

            {"document_ids": ["doc-1", "doc-2"]}

        OpenAPI returns ``data: []`` on success; the SDK maps that empty result
        to ``None``.
        """
        query = self._signer_query(signer_access_code, scrolled_to_end=scrolled_to_end)
        _assert_document_ids(document_ids)
        self._call_void(
            "Failed to sign multiple documents",
            lambda: self._http.put(
                "signers/documents/sign-multiple",
                params=query,
                json={"document_ids": document_ids},
            ),
        )

    def decline_multiple(
        self,
        document_ids: builtins.list[str],
        decline_reason: str,
        signer_access_code: str,
    ) -> None:
        """``PUT /signers/documents/decline-multiple?signer-access-code=...``.

        Declines several documents in one call with a shared reason (maximum
        2000 characters). Each must be this signer's, pending signature and at
        a reached signing step; an envelope code declines only that envelope's
        documents. Unknown document IDs return HTTP 404, a closed code 410 and
        an approver's code 403 (use ``assignments.decline()``). HTTP 409 means the
        signer was replaced or handed a document off meanwhile. Some of the
        others may already be declined, so read each one before trying again.
        HTTP 400 carries code ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired`` or ``IdentityVerificationRequired``
        while verification is not done, and ``SignerDataUnconfirmed`` or
        ``TermsNotAccepted`` for a certificate signer who has not confirmed
        their data or accepted the terms.

        Example request body (JSON)::

            {"document_ids": ["doc-1", "doc-2"],
             "decline_reason": "Unfavorable terms."}

        OpenAPI returns ``data: []`` on success; the SDK maps that empty result
        to ``None``.
        """
        query = self._signer_query(signer_access_code)
        reason = validate_decline_reason(decline_reason)
        _assert_document_ids(document_ids)
        self._call_void(
            "Failed to decline multiple documents",
            lambda: self._http.put(
                "signers/documents/decline-multiple",
                params=query,
                json={"document_ids": document_ids, "decline_reason": reason},
            ),
        )

    def download(
        self,
        signer_id: str,
        document_id: str,
        signer_access_code: str | None = None,
        artifact_name: DocumentArtifactName = "certificated",
    ) -> bytes:
        """``GET /signers/{signer_id}/documents/{document_id}/download/{artifact}``.

        Downloads the original of a document the signer still has to sign.
        The API serves only ``artifact_name="original"`` with the signer's
        access code, so with a code the SDK raises
        :class:`~assinafy.errors.ValidationError` for any other artifact before
        sending anything. Pass the code and ``"original"`` explicitly: the
        ``"certificated"`` default is historical and is refused with a code.
        HTTP 404 means the code does not reach that signer or document, 400 a
        sequential step that has not started, and 410 a closed code. Workspace
        credentials are never sent. Returns raw PDF bytes.

        The signed copy is never downloaded with an access code: use
        :meth:`request_certified_copy` and :meth:`download_certified_copy` with
        the token delivered to the signer.

        The optional code remains for callers written against earlier
        releases. Without one the request is sent unchanged for any known
        artifact, and the API redirects (302) to the expired-link page; the
        SDK does not follow it, and surfaces it as
        :class:`~assinafy.errors.ApiError` rather than returning HTML as a PDF.

        Request body: none.
        """
        sid = self._path_id(signer_id, "Signer ID")
        doc_id = self._path_id(document_id, "Document ID")
        artifact = self._require_id(artifact_name, "Artifact name")
        if artifact not in DOCUMENT_ARTIFACT_NAMES:
            raise ValidationError(f"Unknown document artifact: {artifact}")
        query = {} if signer_access_code is None else self._signer_query(signer_access_code)
        if query and artifact != "original":
            raise ValidationError(
                "A signer access code downloads only the original; "
                "use request_certified_copy() for the signed document"
            )
        return self._call_binary(
            "Failed to download signer document",
            lambda: self._http.get(
                f"signers/{sid}/documents/{doc_id}/download/{artifact}", params=query
            ),
        )

    def theme(self, signer_access_code: str) -> dict[str, Any]:
        """``GET /sign/theme`` — workspace branding for a signing page.

        Query: ``signer-access-code`` only; no request body or workspace
        credentials. Available before verification and after document deletion.
        Colors are six hexadecimal digits without ``#``. Response::

            {"account_name": "Example Workspace", "primary_color": "aabbcc",
             "secondary_color": "ffffff",
             "logo": "https://api.assinafy.com.br/v1/sign/logo"}

        ``logo`` is null when absent. Its URL contains no access code; use
        :meth:`logo` to retrieve it with the signer code safely.
        """
        query = self._signer_query(signer_access_code)
        return self._call_dict(
            "Failed to fetch signing theme", lambda: self._http.get("sign/theme", params=query)
        )

    def logo(self, signer_access_code: str) -> bytes:
        """``GET /sign/logo`` — raw workspace logo image bytes for the signer.

        Query: ``signer-access-code`` only; no request body or workspace
        credentials. Available before verification and after document deletion.
        HTTP 404 means no logo exists. An unopened signing step returns 400.
        """
        query = self._signer_query(signer_access_code)
        return self._call_binary(
            "Failed to download signing logo", lambda: self._http.get("sign/logo", params=query)
        )

    def request_certified_copy(
        self, signer_access_code: str, *, document_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /sign/certified-copy`` — send the signer a fresh download link.

        Query: ``signer-access-code`` only, including a closed code. Sends to
        the original signing contact/channel, never a changed signer record.
        No body by default; for another document in the code's envelope send::

            {"document_id": "document-id"}

        Response (``data`` envelope unwrapped)::

            {"available": true, "notification_method": "Email",
             "resends_left": null, "sent_to": "s***@example.com"}

        The link lasts 30 minutes. Email allows one send per two minutes and
        ten per 24 hours; WhatsApp allows one resend per signature request.
        HTTP 429 enforces these limits; 409 means the signer has not signed,
        the document is not certified yet or there is no recorded contact; 404
        means ``document_id`` is outside the code's envelope or not the
        signer's. A 500 means the message was not sent and no allowance was
        used. No automatic retries.
        HTTP 400 carries code ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired`` or ``IdentityVerificationRequired``
        while verification is not done, and ``SignerDataUnconfirmed`` or
        ``TermsNotAccepted`` for a certificate signer who has not confirmed
        their data or accepted the terms.
        """
        query = self._signer_query(signer_access_code)
        body = (
            {}
            if document_id is None
            else {"document_id": self._path_id(document_id, "Document ID")}
        )
        kwargs: dict[str, Any] = {"json": body} if body else {}
        return self._call_dict(
            "Failed to request certified copy",
            lambda: self._http.post("sign/certified-copy", params=query, **kwargs),
        )

    def download_certified_copy(self, token: str, *, pades: bool = False) -> bytes:
        """``GET /signers/downloads/{token}`` — download a sent certified PDF.

        ``token`` comes from the link delivered to the signer; never log it.
        No request body, query, workspace credentials or signer code. With
        ``pades=True``, ``GET /signers/downloads/{token}/pades`` returns the
        PDF with ICP-Brasil signatures (404 if absent). Both return PDF bytes.
        Completion links last seven days; re-sent links last thirty minutes.
        An unknown/expired link returns 302 to an expired-link page, surfaced
        as :class:`~assinafy.errors.ApiError` without following the redirect.
        Use :meth:`resend_certified_copy` for a known expired token.
        """
        link_token = self._path_id(token, "Download token")
        if not isinstance(pades, bool):
            raise ValidationError("pades must be boolean")
        suffix = "/pades" if pades else ""
        return self._call_binary(
            "Failed to download certified copy",
            lambda: self._http.get(f"signers/downloads/{link_token}{suffix}"),
        )

    def resend_certified_copy(self, token: str) -> dict[str, Any]:
        """``POST /signers/downloads/{token}/resend`` — renew an expired sent link.

        No request body or workspace credentials. The token may have expired;
        never log it. Sends a new thirty-minute link to the signing contact on
        its original channel, with the same limits as :meth:`request_certified_copy`.
        Response (``data`` envelope unwrapped)::

            {"available": false, "notification_method": "Whatsapp",
             "resends_left": 0, "sent_to": "+55***0000"}

        HTTP 404 means an unknown token; 409 means no copy can be sent (such
        as a copy-receiver link, missing contact or uncertified document);
        429 means the resend limit was reached. No automatic retries.
        """
        link_token = self._path_id(token, "Download token")
        return self._call_dict(
            "Failed to resend certified copy",
            lambda: self._http.post(f"signers/downloads/{link_token}/resend"),
        )


def _assert_document_ids(document_ids: list[str]) -> None:
    if (
        not isinstance(document_ids, list)
        or not document_ids
        or any(not isinstance(document_id, str) or not document_id for document_id in document_ids)
    ):
        raise ValidationError("At least one document ID is required")
