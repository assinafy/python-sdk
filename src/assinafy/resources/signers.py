from __future__ import annotations

import builtins
import re
from typing import Any

from ..errors import AssinafyError, ValidationError
from ..utils import (
    QUERY_PARAM_ALIASES,
    build_signer_payload,
    build_transfer_payload,
    clean_params,
    idempotency_headers,
    validate_email,
    validate_optional_bool,
)
from .base import BaseResource

_SIGNATURE_TYPES = frozenset({"signature", "initial"})
# pt-BR or en, with regional variants the API folds into them (en-US is saved as en).
_LANGUAGE = re.compile(r"(pt|en)(-[a-z0-9]{2,8})*", re.IGNORECASE | re.ASCII)
_SIGNATURE_CONTENT_TYPES = frozenset({"image/png", "image/jpeg"})
_CONFIRM_DATA_FIELDS = frozenset(
    {"full_name", "email", "government_id", "whatsapp_phone_number", "has_accepted_terms"}
)


class SignerResource(BaseResource):
    """Signer endpoints — workspace CRUD plus signer-access-code flows.

    The account-scoped methods (``create``/``get``/``list``/``update``/
    ``delete``) authenticate with the workspace API key or bearer token. The signer-session
    methods (``get_self``/``set_language``/``verify_code``/``confirm_data``/
    ``workflow``/``approve``/``handoff``/
    ``accept_terms``/``identity_verification``/``start_identity_verification``/
    ``upload_signature``/``download_signature``/``stop_reminders``) send only
    the per-signer access code from the signing link.

    Signer-returning methods expose this complete unwrapped shape::

        {"resource": "signer", "id": "signer-id", "full_name": "Example Signer",
         "email": "signer@example.com", "whatsapp_phone_number": null,
         "government_id": null, "has_accepted_terms": false, "language": null}

    ``language`` is ``pt-BR``, ``en`` or null until the signer chooses one.

    Signer-session refusals a client can act on are HTTP 400 with
    :attr:`~assinafy.errors.ApiError.code`: ``EmailVerificationRequired``,
    ``WhatsappVerificationRequired`` and ``IdentityVerificationRequired``
    (verification not done), ``SignerDataUnconfirmed`` (call
    :meth:`confirm_data`) and ``TermsNotAccepted`` (call :meth:`accept_terms`).
    Each method names the ones it can return. A sequential step that has not
    started is a plain 400, and a closed access code is 410.
    """

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/signers`` — create a workspace signer.

        ``payload`` requires ``full_name``. Include ``email`` and/or
        ``whatsapp_phone_number`` (E.164, e.g. ``+5548999990000``) depending on
        the verification/notification channels you plan to use, and
        ``government_id`` (CPF or CNPJ) when the signer will use the
        ``DigitalCertificate`` verification method, or a valid CPF for
        ``IdDocumentFaceMatchBasic`` (identity document, face match and liveness).
        The phone number and ``government_id`` are normalized on save. An
        undeliverable email returns HTTP 400 with code ``InvalidEmail``.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the signer already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running. OAuth
        tokens need the matching read scope for this.

        Example request body (JSON)::

            {"full_name": "John Doe", "email": "john@example.com"}

        Example response (``data`` envelope unwrapped)::

            {"resource": "signer", "id": "1031ff86...", "full_name": "John Doe",
             "email": "john@example.com", "whatsapp_phone_number": null,
             "government_id": null, "has_accepted_terms": false, "language": null}
        """
        body = build_signer_payload(payload, require_full_name=True)
        headers = idempotency_headers(idempotency_key)
        acc_id = self._account_id(account_id)
        self._logger.info("Creating signer", {"has_email": bool(body.get("email"))})
        signer = self._call_dict(
            "Failed to create signer",
            lambda: self._http.post(f"accounts/{acc_id}/signers", json=body, headers=headers),
        )
        if not isinstance(signer.get("id"), str) or not signer["id"]:
            raise AssinafyError("Signer creation succeeded without an ID", {"response": signer})
        return signer

    def get(self, signer_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/signers/{signer_id}`` — fetch one signer.

        Example response (``data`` envelope unwrapped)::

            {"resource": "signer", "id": "1031ff86...", "full_name": "John Doe",
             "email": "john@example.com", "whatsapp_phone_number": null,
             "government_id": null, "has_accepted_terms": false, "language": null}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        sid = self._path_id(signer_id, "Signer ID")
        return self._call_dict(
            "Failed to fetch signer",
            lambda: self._http.get(f"accounts/{acc_id}/signers/{sid}"),
        )

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/signers`` — list workspace signers.

        ``params`` accepts ``page``, ``per_page`` (sent as ``per-page``; 20 by
        default, at most 50, a larger value answers 50), ``search`` (matches
        ``full_name`` or ``email``) and ``sort`` (``full_name``, the default, or
        ``updated_at``; prefix with ``-`` for descending). Other keys are
        forwarded for compatibility with older deployments. Returns ``{"data":
        [...], "meta": {...}}``.

        Example response (``data`` envelope unwrapped)::

            {"data": [
                {"resource": "signer", "id": "19e6b92e...", "full_name": "John Doe",
                 "email": "john@example.com", "whatsapp_phone_number": null,
                 "government_id": null, "has_accepted_terms": false, "language": null}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 3, "last_page": 1}}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to list signers",
            lambda: self._http.get(f"accounts/{acc_id}/signers", params=cleaned),
        )

    def update(
        self,
        signer_id: str,
        payload: dict[str, Any],
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/signers/{signer_id}`` — update a signer.

        Supported fields are ``full_name``, ``email``,
        ``whatsapp_phone_number``, and ``government_id``.
        Send an empty string to clear ``email``, ``whatsapp_phone_number`` or
        ``government_id``. The SDK omits ``None`` for compatibility; use ``""``
        when clearing a field. ``full_name`` cannot be cleared.
        An undeliverable new email returns HTTP 400 with code ``InvalidEmail``.
        Verification integrity rules apply server-side: ``email`` cannot be
        changed once email-verified for an in-flight document, and the same for
        ``whatsapp_phone_number`` (HTTP 400 naming the documents). Changes to an
        unverified channel invalidate
        its in-flight access links and codes; resend the signature request to
        deliver new ones. Certificated documents do not block updates, except a
        document of an envelope while another of the signer's documents in it is
        still in flight.

        ``DigitalCertificate`` and ``IdDocumentFaceMatchBasic`` links open without
        a typed code. Send ``cancel_previous_links=True`` with a new ``email`` or
        ``whatsapp_phone_number`` to stop the ones already sent through that
        channel. Nothing is sent: resend the request to deliver new links. The
        API answers 400 when the change clears the contact instead of replacing
        it. A signer who has signed keeps their link.

        HTTP 400 ``Error create or update signer. Please try again.`` means
        another save of the same email or number is still running, or the signer
        verified the contact being replaced meanwhile. Read the signer again
        before repeating the update.

        Example request body (JSON)::

            {"full_name": "Johnny Doe", "email": "signer@example.com",
             "government_id": "00000000000", "cancel_previous_links": true}

        Returns the updated signer object (``data`` envelope unwrapped).

        Example response (``data`` envelope unwrapped)::

            {"resource": "signer", "id": "signer-id", "full_name": "Johnny Doe",
             "email": "signer@example.com", "whatsapp_phone_number": null,
             "government_id": "00000000000", "has_accepted_terms": false,
             "language": null}
        """
        acc_id = self._account_id(account_id)
        sid = self._path_id(signer_id, "Signer ID")
        body = build_signer_payload(payload, require_full_name=False)
        if not body:
            raise ValidationError("At least one signer field is required")
        return self._call_dict(
            "Failed to update signer",
            lambda: self._http.put(
                f"accounts/{acc_id}/signers/{sid}",
                json=body,
            ),
        )

    def delete(self, signer_id: str, account_id: str | None = None) -> None:
        """``DELETE /accounts/{account_id}/signers/{signer_id}`` — delete a signer.

        Request body: none. OpenAPI returns ``data: []`` on success; the SDK
        maps that empty result to ``None``.
        """
        acc_id = self._account_id(account_id)
        sid = self._path_id(signer_id, "Signer ID")
        return self._call_void(
            "Failed to delete signer",
            lambda: self._http.delete(f"accounts/{acc_id}/signers/{sid}"),
        )

    def find_by_email(self, email: str, account_id: str | None = None) -> dict[str, Any] | None:
        """Convenience wrapper around :meth:`list` that filters by exact email.

        Pages through ``GET /accounts/{account_id}/signers?search={email}`` and
        returns the first signer whose ``email`` matches case-insensitively, or
        ``None``. API errors are surfaced unchanged.

        Example return value::

            {"resource": "signer", "id": "1031ff86...", "full_name": "John Doe",
             "email": "john@example.com", "whatsapp_phone_number": null,
             "government_id": null, "has_accepted_terms": false, "language": null}
        """
        validate_email(email)
        target = email.lower()
        page = 1
        while True:
            result = self.list({"search": email, "page": page, "per_page": 50}, account_id)
            for signer in result.get("data", []):
                if not isinstance(signer, dict):
                    continue
                candidate = signer.get("email")
                if isinstance(candidate, str) and candidate.lower() == target:
                    return signer
            meta = result.get("meta")
            last_page = meta.get("last_page") if isinstance(meta, dict) else None
            if not isinstance(last_page, int) or page >= last_page:
                return None
            page += 1

    def get_self(self, signer_access_code: str) -> dict[str, Any]:
        """``GET /signers/self?signer-access-code={access_code}`` — signer self-view.

        Adds ``has_signature``, ``has_initial``, ``is_signature_reusable`` and
        this request's ``verification_method`` to the base signer fields.
        Available before verification, so a signing page can pick its first
        step. When ``is_signature_reusable`` is false, do not pre-render a
        stored image. HTTP 400 means a sequential step has not started; 410
        means the code is closed.

        Example response (``data`` envelope unwrapped)::

            {"resource": "signer", "id": "1031ff86...", "full_name": "John Doe",
             "email": "john@example.com", "whatsapp_phone_number": null,
             "government_id": null, "has_accepted_terms": true, "language": null,
             "has_signature": true, "has_initial": false,
             "is_signature_reusable": false, "verification_method": "Email"}

        Request body: none.
        """
        query = self._signer_query(signer_access_code)
        return self._call_dict(
            "Failed to fetch signer self",
            lambda: self._http.get("signers/self", params=query),
        )

    def workflow(self, signer_access_code: str) -> dict[str, Any]:
        """``GET /signers/workflow?signer-access-code={access_code}`` — no body.

        Read the verified participant's role and transfer scope. Example response::

            {"role": "signer",
             "handoff": {"documents": [{"id": "doc", "name": "contract.pdf"}],
                         "channels": ["Email"], "credits": 0}}

        Role is ``approver`` or ``signer``. ``handoff`` is null when no transfer
        is available. Otherwise pass its document IDs to :meth:`handoff` in this
        order, with a contact detail for each channel. ``credits`` is always 0
        here. Never infer the pending documents from a previous invitation.
        """
        query = self._signer_query(signer_access_code)
        return self._call_dict(
            "Failed to read signer workflow",
            lambda: self._http.get("signers/workflow", params=query),
        )

    def approve(
        self, signer_access_code: str, *, scrolled_to_end: bool | None = None
    ) -> dict[str, Any]:
        """``POST /signers/approve?signer-access-code={access_code}``.

        A verified approver accepts the current document without signing.
        Send ``{}`` or ``{"scrolled_to_end": true}`` after reaching its end.
        This flag belongs in JSON. Returns ``{}`` (the API answers ``data:
        []``). HTTP 409 means the review is no longer pending. To reject, call
        ``assignments.decline()`` with the reason.
        """
        query = self._signer_query(signer_access_code)
        validate_optional_bool(scrolled_to_end, "scrolled_to_end")
        body = clean_params({"scrolled_to_end": scrolled_to_end})
        return self._call_dict_or_empty(
            "Failed to approve document",
            lambda: self._http.post("signers/approve", params=query, json=body),
        )

    def handoff(
        self,
        signer_access_code: str,
        *,
        document_ids: builtins.list[str],
        full_name: str,
        reason: str,
        email: str | None = None,
        whatsapp_phone_number: str | None = None,
    ) -> dict[str, Any]:
        """``POST /signers/handoff?signer-access-code={access_code}``.

        A verified signer can transfer the pending documents once when the
        sender enabled handoff. Use the IDs from :meth:`workflow`, a reason of
        1–255 characters and the contact details needed by the original channels.
        Example JSON request::

            {"document_ids": ["doc", "annex"], "full_name": "Example Recipient",
             "reason": "New representative", "email": "recipient@example.com"}

        Supply ``whatsapp_phone_number`` for WhatsApp. The original invitation
        rates apply. Success expires the old pending links and returns ``{}``
        (the API answers ``data: []``). The recipient cannot transfer the
        documents again. HTTP 400 includes an email or number that is the
        signer's own or already belongs to a workspace contact, and another
        save of the same contact still running. On HTTP 409
        reload the workflow and confirm the changed selection before trying again.
        """
        query = self._signer_query(signer_access_code)
        body = build_transfer_payload(document_ids, reason)
        body.update(
            build_signer_payload(
                {
                    "full_name": full_name,
                    "email": email,
                    "whatsapp_phone_number": whatsapp_phone_number,
                },
                require_full_name=True,
            )
        )
        return self._call_dict_or_empty(
            "Failed to transfer pending documents",
            lambda: self._http.post("signers/handoff", params=query, json=body),
        )

    def identity_verification(self, signer_access_code: str) -> dict[str, Any]:
        """``GET /signers/identity-verification`` — get biometric verification state.

        Query: ``signer-access-code``; no workspace credentials or request body.
        The API backfills pending decisions from the provider. ``can_start`` is
        true before a session exists or after it expires. Pending, InReview,
        Approved, Declined and Abandoned sessions cannot be restarted here.
        Declined/Abandoned require a new document and assignment. InReview lets
        the signer continue signing while the account reviews the evidence.
        For an envelope, every code of this signer shares one verification;
        ``can_start`` is false once none of their remaining documents needs signing.

        Example response (``data`` envelope unwrapped)::

            {"can_start": false, "status": "Pending",
             "url": "https://verify.assinafy.com.br/c/session-id#t=example-token",
             "expires_at": "2026-10-17T12:00:00Z", "completed_at": null}

        ``url`` is null outside Pending. It is a bearer credential: open it
        unchanged, including its fragment; never log it or store it in the browser.
        Timestamps may be null when the provider does not supply them.
        """
        query = self._signer_query(signer_access_code)
        return self._call_dict(
            "Failed to fetch signer identity verification",
            lambda: self._http.get("signers/identity-verification", params=query),
        )

    def start_identity_verification(
        self, signer_access_code: str, *, consent: bool
    ) -> dict[str, Any]:
        """``POST /signers/identity-verification`` — consent and open a capture session.

        Query: ``signer-access-code``; no workspace credentials. The application
        must obtain explicit biometric-processing consent before passing True.
        One live session is allowed per signer; only an Expired session can be
        replaced. Restarting does not bill again: pricing is per signer at
        assignment creation. Other existing session states return HTTP 400.
        An envelope shares one check per signer, started from any of their
        document codes and billed once for the envelope.

        Request body (JSON)::

            {"consent": true}

        Example response (``data`` envelope unwrapped)::

            {"id": "verification-id",
             "url": "https://verify.assinafy.com.br/c/session-id#t=example-token",
             "expires_at": "2026-10-17T12:00:00Z"}

        Redirect to ``url`` unchanged, including the fragment. It is a bearer
        credential: never log it or store it in the browser. ``expires_at`` may
        be null. Capture uses the provider's hosted flow; no biometric uploads
        pass through the SDK.
        """
        query = self._signer_query(signer_access_code)
        if consent is not True:
            raise ValidationError("consent must be True for biometric processing")
        return self._call_dict(
            "Failed to start signer identity verification",
            lambda: self._http.post(
                "signers/identity-verification", params=query, json={"consent": True}
            ),
        )

    def accept_terms(self, signer_access_code: str) -> dict[str, Any]:
        """``PUT /signers/accept-terms`` — record terms acceptance for a signer.

        The access code is sent in the documented ``signer-access-code`` query
        parameter. The request has no body. Response (``data`` unwrapped)::

            {"full_name": "Example Signer", "email": "signer@example.com",
             "has_accepted_terms": true}

        ``email`` may be null. Certificate signers must first confirm their
        data; terms acceptance is mandatory for them and recorded for other
        methods. HTTP 400 carries code ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired`` or ``IdentityVerificationRequired``
        while verification is not done and ``SignerDataUnconfirmed`` for a
        certificate signer without confirmed data; a sequential step that has
        not started is a plain 400. A closed code returns 410.
        """
        query = self._signer_query(signer_access_code)
        return self._call_dict(
            "Failed to accept signer terms",
            lambda: self._http.put("signers/accept-terms", params=query),
        )

    def stop_reminders(self, signer_access_code: str) -> None:
        """``PUT /signers/stop-reminders`` — stop automatic signer reminders.

        Query: ``signer-access-code`` from the reminder link. Request body:
        none. The documented empty ``data: []`` success maps to ``None``.

        For a document in an envelope, this stops automatic reminders for the
        whole envelope. Manual reminders and the notice before the deadline
        still go out. No verification code is required, and repeated calls are
        idempotent. HTTP 400 means a sequential step has not started, 401 means
        no request has the code, and 410 means signer access has closed.
        """
        query = self._signer_query(signer_access_code)
        self._call_void(
            "Failed to stop signer reminders",
            lambda: self._http.put("signers/stop-reminders", params=query),
        )

    def set_language(self, signer_access_code: str, language: str) -> dict[str, Any]:
        """``PUT /signers/language`` — choose the signer's language.

        Query: ``signer-access-code``. Saves the language of the signing page
        and the signer's messages; it stays on the signer, so their later
        requests in the same workspace use it too. Available before
        verification, so the first screen can offer it. ``language`` is
        ``pt-BR`` or ``en``; regional variants are accepted (``en-US`` is saved
        as ``en``); any other value raises :class:`~assinafy.errors.ValidationError`
        before the request. The choice is the
        ``language`` of the signer object. HTTP 410 means signer access has
        closed.

        Example request body (JSON)::

            {"language": "en"}

        Example response (``data`` envelope unwrapped)::

            {"language": "en"}
        """
        query = self._signer_query(signer_access_code)
        lang = self._require_id(language, "Language")
        if not _LANGUAGE.fullmatch(lang):
            raise ValidationError('language must be "pt-BR", "en" or a regional variant')
        return self._call_dict(
            "Failed to set signer language",
            lambda: self._http.put("signers/language", params=query, json={"language": lang}),
        )

    def verify_email(
        self,
        signer_access_code: str,
        verification_code: str,
    ) -> dict[str, Any]:
        """``POST /verify`` — backward-compatible alias for :meth:`verify_code`.

        The API code may arrive through email or WhatsApp; new callers should
        prefer the channel-neutral method name. The query is
        ``signer-access-code=<access-code>``; JSON request body::

            {"verification-code": "123456"}

        Response: ``{}`` for the current empty ``data: []`` success. Legacy
        object/no-data-envelope responses are preserved.
        """
        return self.verify_code(signer_access_code, verification_code)

    def verify_code(
        self,
        signer_access_code: str,
        verification_code: str,
    ) -> dict[str, Any]:
        """``POST /verify`` — confirm a signer verification code.

        The signer access code is sent in the documented query parameter; the
        verification code is the only JSON field. Five wrong codes within
        fifteen minutes lock the request until that window ends (HTTP 429),
        including correct attempts during the lock. Envelope codes share the
        attempt count across the signer's documents.

        Example request body (JSON)::

            {"verification-code": "123456"}

        Success ``data: []`` maps to ``{}``; legacy object/no-data-envelope
        responses are preserved. HTTP 409 means the signer was replaced or their
        email or WhatsApp number changed meanwhile, so the code no longer counts.
        A closed signer code returns HTTP 410.
        """
        query = self._signer_query(signer_access_code)
        code = self._require_id(verification_code, "Verification code")
        return self._call_dict_or_empty(
            "Failed to verify signer code",
            lambda: self._http.post("verify", params=query, json={"verification-code": code}),
        )

    def confirm_data(
        self,
        document_id: str,
        signer_access_code: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """``PUT /documents/{document_id}/signers/confirm-data``.

        The API reads ``email``, ``whatsapp_phone_number`` and
        ``has_accepted_terms`` (``true`` also records terms acceptance) and
        ignores other keys. Send the contact needed by the verification or
        notification channel; it must match the signer's existing contact, or
        is saved when absent. ``full_name`` and ``government_id`` remain
        accepted by the SDK for compatibility with earlier deployments; set
        identity on workspace signer creation/update instead. The access code
        is sent as the ``signer-access-code`` query parameter. With an envelope
        code, ``document_id`` may name another document of that envelope the
        signer is on, carrying the code's channel verification to it.

        Example request body (JSON)::

            {"email": "signer@example.com", "has_accepted_terms": true}

        Success ``data: []`` maps to ``{}``. Older deployments returning a
        signer object keep that object unchanged. HTTP 400 means a required
        contact is missing, invalid or not the signer's, another save of the
        same new contact is still running (try again), or a sequential step has
        not started; a newly supplied undeliverable email carries code
        ``InvalidEmail``. HTTP 404 means the code does not reach
        ``document_id``; a closed code returns 410.
        """
        doc_id = self._path_id(document_id, "Document ID")
        query = self._signer_query(signer_access_code)
        if not isinstance(payload, dict):
            raise ValidationError("Signer data must be a mapping")
        unknown = payload.keys() - _CONFIRM_DATA_FIELDS
        if unknown:
            raise ValidationError(f"Unknown signer-data fields: {', '.join(sorted(unknown))}")
        for field in ("full_name", "government_id", "whatsapp_phone_number"):
            value = payload.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValidationError(f"{field} must be a non-empty string")
        if payload.get("email") is not None:
            validate_email(payload["email"])
        validate_optional_bool(payload.get("has_accepted_terms"), "has_accepted_terms")
        body = clean_params(payload)
        if not body:
            raise ValidationError("At least one signer-data field is required")
        return self._call_dict_or_empty(
            "Failed to confirm signer data",
            lambda: self._http.put(
                f"documents/{doc_id}/signers/confirm-data", params=query, json=body
            ),
        )

    def upload_signature(
        self,
        signer_access_code: str,
        content: bytes,
        signature_type: str = "signature",
        content_type: str = "image/png",
        reuse: bool | None = None,
    ) -> None:
        """``POST /signature?signer-access-code=...&type={signature|initial}&reuse=...``.

        Uploads the signer's signature (or initials) image. ``content`` is the
        raw PNG (``image/png``) or JPEG (``image/jpeg``) request body. Virtual
        signing with ``require_signature_image`` needs the signature image only.
        Collect requires both images even without an initials field. One
        image per type is stored on the signer and serves all their documents:
        an upload replaces it for what is signed next, while a completed
        signature keeps the images it was made with, so documents already
        signed do not change. Images over 1000 pixels on a side are scaled to
        fit, retaining transparency. ``reuse`` sets the signer's
        ``is_signature_reusable`` flag when given; omit it to leave the flag
        unchanged. Success is ``None``; the API returns ``data: []``. Legacy
        envelopes containing only ``status`` and ``message`` also work.

        HTTP 400 carries code ``SignatureImageInvalid`` (not a PNG or JPEG
        file), ``SignatureImageBlank``, ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired``, ``IdentityVerificationRequired``, or
        for a certificate signer ``SignerDataUnconfirmed`` or
        ``TermsNotAccepted``; a sequential step that has not started is a plain
        400. HTTP 403 means the code is an approver's. A closed code returns 410.

        The API also keeps images under other names, which no signature uses;
        the SDK accepts only ``signature`` and ``initial`` so that a misspelled
        type is not stored silently.
        """
        _assert_signature_type(signature_type)
        if not isinstance(content, (bytes, bytearray, memoryview)) or not content:
            raise ValidationError("Signature content is required")
        if not isinstance(content_type, str) or content_type not in _SIGNATURE_CONTENT_TYPES:
            raise ValidationError("Signature content type must be image/png or image/jpeg")
        if reuse is not None and not isinstance(reuse, bool):
            raise ValidationError("reuse must be boolean")
        query = self._signer_query(signer_access_code, type=signature_type, reuse=reuse)
        self._call_void(
            "Failed to upload signer signature",
            lambda: self._http.post(
                "signature",
                params=query,
                content=bytes(content),
                headers={"Content-Type": content_type},
            ),
        )

    def download_signature(
        self,
        signer_access_code: str,
        signature_type: str = "signature",
    ) -> bytes:
        """``GET /signature/{type}?signer-access-code=...`` — download signature bytes.

        ``signature_type`` is ``signature`` or ``initial``. Returns the raw image
        bytes of the signer's stored image. HTTP 404 is an error; a closed
        code returns 410.

        Request body: none.
        """
        _assert_signature_type(signature_type)
        query = self._signer_query(signer_access_code)
        return self._call_binary(
            "Failed to download signer signature",
            lambda: self._http.get(f"signature/{signature_type}", params=query),
        )


def _assert_signature_type(signature_type: str) -> None:
    if not isinstance(signature_type, str) or signature_type not in _SIGNATURE_TYPES:
        raise ValidationError(
            "Signature type must be 'signature' or 'initial'",
            {"type": signature_type},
        )
