from __future__ import annotations

import builtins
import math
from collections import Counter
from typing import Any

from ..errors import ValidationError
from ..types import ASSIGNMENT_METHODS, NOTIFICATION_METHODS, SignerReference
from ..utils import (
    QUERY_PARAM_ALIASES,
    build_transfer_payload,
    clean_params,
    idempotency_headers,
    normalize_expand,
    validate_credit_ceiling,
    validate_decline_reason,
    validate_expiration,
    validate_hidden_signers,
    validate_optional_bool,
    validate_reminder,
    validate_signer_capacity,
    validate_signer_methods,
)
from .base import BaseResource

_SIGNER_REFERENCE_FIELDS = frozenset(
    {
        "id",
        "signer_id",
        "verification_method",
        "notification_methods",
        "embedded",
        "step",
        "sign_as",
    }
)
_ESTIMATE_FIELDS = frozenset(
    {
        "method",
        "signers",
        "signer_ids",
        "entries",
        "allow_handoff",
        "approvers",
        "hide_signers",
        "hide_signer_count",
    }
)
_ASSIGNMENT_FIELDS = _ESTIMATE_FIELDS | frozenset(
    {
        "message",
        "expires_at",
        "copy_receiver_ids",
        "copy_receivers",
        "reminder",
        "require_scroll_to_end",
        "require_signature_image",
        "max_total_credits",
    }
)


def build_assignment_payload(
    payload: dict[str, Any],
    allow_signers_without_id: bool = False,
) -> dict[str, Any]:
    """Normalize assignment payloads into the documented request body.

    Accepts ``signers`` as a list of either plain string IDs (legacy convenience)
    or ``{id, verification_method, notification_methods, embedded, step, sign_as}`` dicts. Also
    accepts the legacy ``signer_ids`` key as a synonym for ``signers``, and the
    legacy ``copy_receivers`` key as a synonym for ``copy_receiver_ids`` (the
    published request field, which is what is sent). Drops ``None`` values from
    the optional fields listed in :meth:`AssignmentResource.create`.

    ``allow_signers_without_id`` is for ``estimate-cost`` callers that supply
    signer descriptors without IDs. ``virtual`` needs at least one signer;
    ``collect`` needs ``entries`` and may leave ``signers`` out (the field owners
    sign), but each signer it lists must own a field. Listing a signer twice
    requires two explicit, distinct capacities and matching signing settings.
    """
    if not isinstance(payload, dict):
        raise ValidationError("Assignment payload must be a mapping")
    unknown = payload.keys() - _ASSIGNMENT_FIELDS
    if unknown:
        raise ValidationError(f"Unknown assignment fields: {', '.join(sorted(unknown))}")
    if "signers" in payload and "signer_ids" in payload:
        raise ValidationError("Use signers or signer_ids, not both")
    method = payload.get("method", "virtual")
    if not isinstance(method, str) or method not in ASSIGNMENT_METHODS:
        raise ValidationError('method must be "virtual" or "collect"')
    raw_signers = payload.get("signers", payload.get("signer_ids"))
    if raw_signers is None:
        raw_signers = []
    if not isinstance(raw_signers, (list, tuple)):
        raise ValidationError("signers must be a list")
    signers: list[SignerReference] = list(raw_signers)
    entries = payload.get("entries")
    if entries is not None and (
        not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries)
    ):
        raise ValidationError("entries must be a list")
    message = payload.get("message")
    if message is not None and not isinstance(message, str):
        raise ValidationError("message must be a string")
    expires_at = payload.get("expires_at")
    if expires_at is not None:
        validate_expiration(expires_at, "expires_at")
    validate_credit_ceiling(payload.get("max_total_credits"))
    if "copy_receivers" in payload and "copy_receiver_ids" in payload:
        raise ValidationError("Use copy_receiver_ids or copy_receivers, not both")
    copy_receivers = payload.get("copy_receiver_ids", payload.get("copy_receivers"))
    if copy_receivers is not None and (
        not isinstance(copy_receivers, list)
        or any(not isinstance(receiver, str) or not receiver.strip() for receiver in copy_receivers)
    ):
        raise ValidationError("copy_receiver_ids must be a list of signer IDs")
    validate_reminder(payload.get("reminder"))
    for flag in ("require_scroll_to_end", "require_signature_image", "allow_handoff"):
        validate_optional_bool(payload.get(flag), flag)

    if not signers and method == "virtual":
        raise ValidationError(
            "At least one signer is required",
            {"signers": payload.get("signers") or payload.get("signer_ids")},
        )
    if method == "collect" and not entries:
        raise ValidationError("collect assignments require at least one entry")

    body: dict[str, Any] = clean_params(
        {
            "method": method,
            "message": payload.get("message"),
            "expires_at": payload.get("expires_at"),
            "copy_receiver_ids": copy_receivers,
            "reminder": payload.get("reminder"),
            "require_scroll_to_end": payload.get("require_scroll_to_end"),
            "require_signature_image": payload.get("require_signature_image"),
            "allow_handoff": payload.get("allow_handoff"),
            "hide_signers": payload.get("hide_signers"),
            "hide_signer_count": payload.get("hide_signer_count"),
            "entries": entries,
            "max_total_credits": payload.get("max_total_credits"),
        }
    )
    if signers:
        normalised = [_normalise_signer_ref(ref, allow_signers_without_id) for ref in signers]
        if method != "virtual" and any(
            signer.get("verification_method") == "DigitalCertificate" for signer in normalised
        ):
            raise ValidationError(
                'DigitalCertificate signers require method="virtual"',
                {"code": "digital_certificate_requires_virtual_method"},
            )
        _validate_signers(
            normalised, entries if method == "collect" else None, allow_signers_without_id
        )
        body["signers"] = normalised
    validate_hidden_signers(payload, body.get("signers", []))
    if entries is not None:
        _validate_field_overrides(entries)
    if entries is not None and not allow_signers_without_id:
        _validate_collect_entries(entries)
        if method == "collect":
            signer_ids = {signer["id"] for signer in body.get("signers", [])}
            field_signers = {field["signer_id"] for entry in entries for field in entry["fields"]}
            if not field_signers:
                raise ValidationError("collect assignments require at least one field")
            if not signer_ids <= field_signers:
                raise ValidationError("Every listed collect signer must own a field")
    if payload.get("approvers") is not None:
        body["approvers"] = _normalise_approvers(payload["approvers"])
    return body


def _normalise_approvers(approvers: Any) -> list[dict[str, Any]]:
    if not isinstance(approvers, list):
        raise ValidationError("approvers must be a list")
    seen: set[str] = set()
    for approver in approvers:
        if not isinstance(approver, dict) or approver.keys() - {"id", "verification_method"}:
            raise ValidationError("Approvers accept only id and verification_method")
        contact = approver.get("id")
        if not isinstance(contact, str) or not contact.strip():
            raise ValidationError("Approver ID is required")
        key = contact.strip().casefold()
        if key in seen:
            raise ValidationError("Approvers must be distinct contacts")
        seen.add(key)
        method = approver.get("verification_method")
        if method is not None and (
            not isinstance(method, str) or method not in NOTIFICATION_METHODS
        ):
            raise ValidationError("Approver verification_method must be Email or Whatsapp")
    return [clean_params(approver) for approver in approvers]


def _signing_settings(signer: dict[str, Any]) -> tuple[str, str, int | None, bool]:
    """Resolve the default verification method, channel, step and embedding."""
    channels = signer.get("notification_methods") or []
    verification = signer.get("verification_method") or (channels[0] if channels else "Email")
    channel = channels[0] if channels else ("Whatsapp" if verification == "Whatsapp" else "Email")
    return verification, channel, signer.get("step"), signer.get("embedded", False)


def _validate_signers(
    signers: list[dict[str, Any]], entries: list[dict[str, Any]] | None, estimate: bool
) -> None:
    contacts: dict[str | int, dict[str, Any]] = {}
    pairs: dict[str, set[str]] = {}
    for index, signer in enumerate(signers):
        # Pricing counts rows independently unless both ID and capacity are explicit.
        if estimate and ("id" not in signer or "sign_as" not in signer):
            contacts[index] = signer
            continue
        sid = signer["id"]
        key = sid.strip().casefold()
        if key not in contacts:
            contacts[key] = signer
            continue
        first = contacts[key]
        if (
            sid != first["id"]
            or sid != sid.strip()
            or sid in pairs
            or "sign_as" not in first
            or "sign_as" not in signer
            or first["sign_as"] == signer["sign_as"]
            or _signing_settings(first) != _signing_settings(signer)
        ):
            raise ValidationError(
                "List a signer only once unless signing in two distinct capacities "
                "with identical settings"
            )
        pairs[sid] = {first["sign_as"], signer["sign_as"]}

    _validate_signer_steps(list(contacts.values()), estimate=estimate)
    if entries is None or not pairs:
        return
    placed: dict[str, set[str]] = {sid: set() for sid in pairs}
    for entry in entries:
        fields = entry.get("fields", [])
        if not isinstance(fields, list):
            raise ValidationError("Collect entry fields must be a list")
        for field in fields:
            if not isinstance(field, dict):
                raise ValidationError("Invalid collect field attributes")
            owner = field.get("signer_id")
            if isinstance(owner, bool) or not isinstance(owner, (str, int, float)):
                raise ValidationError("Collect field signer_id is required")
            sid = str(owner)
            if sid in pairs:
                capacity = field.get("sign_as")
                if not isinstance(capacity, str) or capacity not in pairs[sid]:
                    raise ValidationError("Each dual-capacity field needs a matching sign_as")
                placed[sid].add(capacity)
    if placed != pairs:
        raise ValidationError("Each signing capacity requires a field")


def _validate_field_overrides(entries: list[dict[str, Any]]) -> None:
    for entry in entries:
        fields = entry.get("fields")
        for field in fields if isinstance(fields, list) else []:
            if not isinstance(field, dict):
                continue
            name = field.get("field_name")
            if name is not None and (not isinstance(name, str) or len(name) > 255):
                raise ValidationError("field_name must be text of at most 255 characters")
            validate_optional_bool(field.get("field_required"), "field_required")


def _validate_collect_entries(entries: list[dict[str, Any]]) -> None:
    for entry in entries:
        if entry.keys() - {"page_id", "fields"}:
            raise ValidationError("Unknown collect entry fields")
        if not isinstance(entry.get("page_id"), str) or not entry["page_id"].strip():
            raise ValidationError("Collect entry page_id is required")
        fields = entry.get("fields")
        if not isinstance(fields, list):
            raise ValidationError("Collect entry fields must be a list")
        for field in fields:
            if not isinstance(field, dict) or field.keys() - {
                "signer_id",
                "field_id",
                "sign_as",
                "display_settings",
                "field_name",
                "field_required",
            }:
                raise ValidationError("Invalid collect field attributes")
            for key in ("signer_id", "field_id"):
                if not isinstance(field.get(key), str) or not field[key].strip():
                    raise ValidationError(f"Collect field {key} is required")
            settings = field.get("display_settings")
            if not isinstance(settings, dict) or settings.keys() - {
                "left",
                "top",
                "width",
                "height",
                "fontSize",
                "fontFamily",
                "backgroundColor",
            }:
                raise ValidationError("Invalid collect display_settings")
            for key in ("left", "top", "width", "height", "fontSize"):
                value = settings.get(key)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or (value < 0 if key in {"left", "top"} else value <= 0)
                ):
                    raise ValidationError(f"Invalid collect display_settings {key}")
            for key in ("fontFamily", "backgroundColor"):
                if key in settings and not isinstance(settings[key], str):
                    raise ValidationError(f"Collect display_settings {key} must be a string")


def _normalise_signer_ref(ref: SignerReference, allow_without_id: bool) -> dict[str, Any]:
    if isinstance(ref, str):
        if not ref.strip():
            raise ValidationError("Signer ID cannot be empty")
        return {"id": ref}

    if isinstance(ref, dict):
        unknown = ref.keys() - _SIGNER_REFERENCE_FIELDS
        if unknown:
            raise ValidationError(f"Unknown signer fields: {', '.join(sorted(unknown))}")
        if "id" in ref and "signer_id" in ref:
            raise ValidationError("Use signer id or signer_id, not both")
        signer_id = ref.get("id") if "id" in ref else ref.get("signer_id")
        if signer_id is not None and (not isinstance(signer_id, str) or not signer_id.strip()):
            raise ValidationError("Signer ID must be a non-empty string")
        verification_method = ref.get("verification_method")
        notification_methods = ref.get("notification_methods")
        validate_signer_methods(verification_method, notification_methods, ref.get("embedded"))
        capacity = ref.get("sign_as")
        validate_signer_capacity(capacity)
        step = ref.get("step")
        if step is not None and (not isinstance(step, int) or isinstance(step, bool) or step < 1):
            raise ValidationError("Signer step must be a positive integer")
        normalised = clean_params(
            {
                "id": signer_id,
                "verification_method": verification_method,
                "notification_methods": notification_methods,
                "embedded": ref.get("embedded"),
                "step": step,
                "sign_as": capacity,
            }
        )
        if signer_id or allow_without_id:
            return normalised

    raise ValidationError("Invalid signer reference", {"ref": ref})


def _validate_signer_steps(signers: list[dict[str, Any]], *, estimate: bool) -> None:
    steps = [signer.get("step") for signer in signers]
    if not estimate and any(step is not None for step in steps):
        if any(step is None for step in steps):
            raise ValidationError("Every signer must provide step when signing order is used")
        unique_steps = sorted({step for step in steps if step is not None})
        if unique_steps != list(range(1, len(unique_steps) + 1)):
            raise ValidationError("Signer steps must be contiguous starting at 1")
    counts = Counter(steps)
    for signer, step in zip(signers, steps, strict=True):
        if signer.get("verification_method") == "DigitalCertificate" and counts[step] > 1:
            raise ValidationError("DigitalCertificate signers must be alone in their step")


def _build_estimate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("Assignment estimate payload must be a mapping")
    unknown = payload.keys() - _ESTIMATE_FIELDS
    if unknown:
        raise ValidationError(f"Unknown assignment estimate fields: {', '.join(sorted(unknown))}")
    raw_signers = payload.get("signers") or payload.get("signer_ids") or []
    # The contract marks ``signers`` required only for ``virtual``, but the API prices per
    # signer in both modes and answers a signer-less estimate with
    # ``400 "Pelo menos um signatários precisa ser informado."``
    if not raw_signers:
        raise ValidationError(
            "At least one signer is required for a cost estimate",
            {"signers": payload.get("signers") or payload.get("signer_ids")},
        )
    return build_assignment_payload(payload, allow_signers_without_id=True)


class AssignmentResource(BaseResource):
    """Assignment endpoints — invitations, signing, notifications.

    Assignment-returning methods expose this complete top-level shape::

        {"resource": "assignment", "id": "assignment-id", "document_id": "document-id",
         "created_at": "2026-06-03T03:54:16Z",
         "sender_email": "sender@example.com", "method": "virtual",
         "expires_at": null, "message": null,
         "signers": [{"resource": "signer", "id": "signer-id",
                       "full_name": "Example Signer", "email": "signer@example.com",
                       "whatsapp_phone_number": null, "government_id": null,
                       "has_accepted_terms": false,
                       "verification_method": "Email",
                       "notification_methods": ["Email"], "step": 1,
                       "identity_verification_status": null,
                       "notified": true, "completed": false,
                       "notification_history": [
                           {"event": "signature_request", "status": "sent",
                            "error_code": null, "error_message": null,
                            "sent_at": "2026-08-26T12:00:00Z", "failed_at": null}
                       ]}],
         "copy_receivers": [],
         "items": [{"id": "item-id",
                    "page": {"id": "page-id", "number": 1, "height": 2100,
                             "width": 1275, "download_url": "https://api.example/page"},
                    "signer": {"id": "signer-id", "full_name": "Example Signer",
                               "email": "signer@example.com"},
                    "field": {"id": "field-id", "name": "Signature",
                              "type": "signature"},
                    "field_name": null,
                    "display_settings": {"left": 69, "top": 282, "width": 421,
                                         "height": 45.86, "fontFamily": "Arial",
                                         "fontSize": 18,
                                         "backgroundColor": "#D5EBFF"},
                    "value": null, "completed": false}],
         "summary": {"signer_count": 1, "completed_count": 0,
                     "signers": [{"id": "signer-id", "full_name": "Example Signer",
                                  "email": "signer@example.com", "completed": false}]},
         "signing_urls": [{"signer_id": "signer-id", "embedded": false,
                           "url": "https://api.example/sign/document-id"}]}

    ``copy_receivers`` reports the signers requested as ``copy_receiver_ids``;
    its entries are objects whose fields the OpenAPI document does not
    define. ``field_name`` on an item is the name this document gave the field,
    or null for the definition's own. ``signer`` and ``field`` can be null.
    ``hide_signers`` and ``hide_signer_count`` appear, as true, only on an
    assignment sent with them. Virtual/legacy items may return an empty
    or non-object ``display_settings`` value; collect items use the object shown.
    Embedded signers have ``embedded: true`` and ``url: null`` in
    ``signing_urls``; mint a fresh iframe URL with :meth:`create_embed_session`.
    Email URLs open a page for requesting another invitation; they do not grant
    signer access. Signers notified only by WhatsApp also have a null URL.
    ``document_id`` is null after document deletion; ``sender_email`` is null
    after the sender deletes their user account.

    ``DigitalCertificate`` is a published assignment verification method, but
    it requires ``method="virtual"``. The certificate flow completes the
    signer's virtual item, while :meth:`sign` rejects certificate signers, so a
    collect assignment cannot be completed. :meth:`create` and
    :meth:`estimate_cost` reject that combination with
    ``ValidationError.errors["code"] ==
    "digital_certificate_requires_virtual_method"``. The API routes virtual
    certificate signers to ``POST /signers/certificate/start`` + ``/complete``,
    a two-step handshake with the signer's Web PKI browser extension. Those two
    routes are deployed on production but are **not** listed as
    operations in the OpenAPI document, so their body and response contract is
    unpublished and this SDK does not guess them. Everything around the
    certificate signature — creating a virtual assignment, ``confirm_data``,
    cost estimation, and downloading the resulting ``pades`` artifact — is
    covered here.

    ``IdDocumentFaceMatchBasic`` uses the hosted identity-document, face-match
    and liveness flow exposed by ``signers.identity_verification`` and
    ``signers.start_identity_verification``. It requires the account feature
    and a valid CPF in the signer's ``government_id``; either notification
    channel is supported. An InReview signer may sign, but certification waits
    for :meth:`review_identity_verification` to approve every open review.
    """

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /assignments`` — list the account's assignments.

        ``params`` accepts ``page``, ``per_page`` (sent as ``per-page``; 20 by
        default, at most 50 — a larger value answers 50 a page) and
        ``sort``: ``created_at`` (default, oldest first), ``expires_at`` or
        ``id``; prefix with ``-`` for descending order. The explicit or
        client-default account is sent as ``accountId``, required unless the
        request uses an OAuth token. OAuth results are scoped to the token's
        workspace. Each assignment includes its ``document_id``.
        Returns
        ``{"data": [...], "meta": {...}}`` when the API returns ``x-pagination-*``
        headers.

        Example response (``data`` envelope unwrapped)::

            {"data": [
                {"id": "103033c9...", "document_id": "document-id",
                 "created_at": "2026-06-03T03:54:16Z", "sender_email": "owner@example.com",
                 "method": "virtual", "expires_at": null,
                 "message": "Please sign this contract",
                 "signers": [
                    {"id": "19e6b92e...", "full_name": "John Doe",
                     "email": "john@example.com", "verification_method": "Email",
                     "notification_methods": ["Email"], "step": 1,
                     "notified": true, "completed": false,
                     "has_accepted_terms": false, "notification_history": []}
                 ]}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}

        Request body: none.
        """
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        scoped_account_id = self._default_account_id if account_id is None else account_id
        if scoped_account_id is not None:
            if "accountId" in query:
                raise ValidationError("Pass account_id separately from params")
            query["accountId"] = self._path_id(scoped_account_id, "Account ID")
        return self._call_list(
            "Failed to list assignments",
            lambda: self._http.get("assignments", params=query),
        )

    def create(
        self,
        document_id: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments`` — request signatures.

        ``payload`` may contain ``method`` (``virtual``/``collect``),
        ``signers``, ``signer_ids`` (legacy alias), ``message``, ``expires_at``,
        ``copy_receiver_ids``, ``reminder``, ``max_total_credits``, ``approvers``,
        ``allow_handoff``, ``require_scroll_to_end``, ``require_signature_image``,
        ``hide_signers``, ``hide_signer_count`` and (collect only) ``entries``.
        ``copy_receiver_ids`` lists the workspace signers who receive a copy of
        the signed document; an empty or unknown ID answers ``400``. The legacy
        key ``copy_receivers`` is accepted and sent as ``copy_receiver_ids``;
        sending both is refused before the request. ``reminder`` is ``"daily"``,
        ``"weekly"`` or ``None`` (none): automatic e-mail reminders to each
        Email-notified signer who has not signed, at most 5 per signer, charged
        as a manual e-mail reminder. They stop for a signer whose identity check
        is declined or abandoned. It is set on creation only and needs a plan
        with automatic reminders (``403`` ``PlanRestricted`` otherwise, the free
        plan included); any other value is refused before the request (the API
        answers ``400``). ``max_total_credits`` is a finite nonnegative number
        (numeric text is accepted); pass the last estimate's ``total_credits``
        to cap spending. A higher cost returns HTTP 409
        ``CreditCeilingExceeded`` without charges. A document takes one
        assignment. Pass a unique, case-sensitive ``idempotency_key`` for the
        ``Idempotency-Key`` header. Repeating it on the same document returns
        the current assignment regardless of changes to the body, without
        another invitation or charge. The key never expires. HTTP 409
        ``IdempotencyKeyInUse`` means the first request is still running. Use
        printable ASCII without leading or trailing spaces for the key. The SDK
        never retries automatically. An empty key or an OAuth token without
        ``documents:read`` disables replay. Without a usable key, read the
        document after a lost response before deciding whether to retry.

        Each ``signers`` entry may carry ``verification_method``, ``notification_methods`` and a
        ``step`` (sequential signing order), and boolean ``embedded``. Embedded
        signers use Email or Whatsapp verification and need the Embed feature.
        They still receive their invitation, but their signing URL is null;
        use :meth:`create_embed_session` to open an iframe.
        ``sign_as`` takes a :class:`~assinafy.types.SignerCapacity`
        (for example Witness); omitted/null means Sign. It is fixed at creation
        and printed on the certificate, absent from invitations and webhooks.
        Read it with documents.signer_capacities(). For two capacities send
        ``[{"id": "s", "sign_as": "Buyer"}, {"id": "s", "sign_as": "Witness"}]``
        in ``signers``. Repeat the exact ID with matching methods, step and
        embedding. The contact is invited, charged and verified once, and
        signs once. For collect, put the matching ``sign_as`` on each of that
        contact's fields, with at least one field per capacity.

        On paid plans, ``"approvers": [{"id": "reviewer", "verification_method": "Email"}]``
        adds distinct contacts who must all approve before the first signing step.
        Each uses Email (default) or Whatsapp. A rejection ends the document.
        Approval does not replace a signature. Set ``allow_handoff`` to true to let
        a verified Email or Whatsapp signer transfer once at the original channel
        price (paid plans only, default false). See ``signers.workflow()``.

        On paid plans ``hide_signers`` hides the signers from each other: what a
        signer's code reads, their messages and their certified copy name no
        other signer, approver or copy receiver. The sender is still named and
        the document's own text does not change. Approvers and copy receivers
        still get the whole document, and the document's followers are told who
        declined, even when one of them is a signer. ``hide_signer_count`` also
        hides how many there are and requires ``hide_signers``. Neither works
        with a ``DigitalCertificate`` signer. The assignment then carries
        ``"hide_signers": true`` and ``"hide_signer_count": true``; without the
        option its key is absent.

        Set ``require_scroll_to_end`` to true to require a scroll declaration
        before signing. Set ``require_signature_image`` to true to require a
        stored signature image for virtual signing. An existing image counts.
        Collect always requires signature and initials images. Certificate
        signers need neither. Both options are set only on creation and default
        to false when omitted or null. Leave them out of :meth:`estimate_cost`.
        See :func:`build_assignment_payload`
        for full normalization rules.

        Verification and notification are coupled; send one, both or neither
        and the missing side is inferred (neither means ``Email``).
        ``notification_methods`` holds one method, or is empty or omitted to
        have it inferred; two are refused before the request:

        ============================  ====================  ===========================
        ``verification_method``       ``notification``      Signer needs
        ============================  ====================  ===========================
        ``Email``                     ``Email``             an e-mail address
        ``Whatsapp``                  ``Whatsapp``          ``whatsapp_phone_number``
        ``DigitalCertificate``        Email or Whatsapp     CPF or CNPJ; alone in its
                                                            step; ``virtual`` only
        ``IdDocumentFaceMatchBasic``  Email or Whatsapp     a valid CPF (CNPJ refused)
        ============================  ====================  ===========================

        The plan must include each method sent, embedded signing and
        automatic reminders (``403`` ``PlanRestricted``); a free workspace is
        held to its signer limit (``403`` ``FreePlanSignerLimit``). On the free plan, ``429``
        ``FreePlanEmailLimit`` means the invitations do not fit the daily
        signer e-mail limit now (``ApiError.retry_after`` gives the seconds
        until they do), ``429`` ``FreePlanEmailLimitExceeded`` that they are more
        than the whole daily limit (send to fewer signers, don't retry), and
        ``503`` means the limit could not be checked: nothing is kept or charged
        in either case. ``expires_at`` accepts an ISO 8601 timestamp (a missing
        offset means UTC) or a date (23:59 UTC that day). Numeric values/text
        are Unix seconds; fractions are dropped by the API. None, zero and empty
        text mean no expiration. The server requires a nonzero expiration at
        least one hour in the future and no later than ``2106-02-07T06:28:15Z``.

        Example request body (JSON)::

            {
              "method": "virtual",
              "require_signature_image": true,
              "message": "Please sign",
              "signers": [
                {"id": "1031ff86...", "verification_method": "Email",
                 "notification_methods": ["Email"], "step": 1}
              ],
              "copy_receiver_ids": ["copy-signer-id"],
              "reminder": "weekly"
            }

        A complete ``collect`` request places fields on document pages::

            {
              "method": "collect",
              "signers": [{"id": "signer-id", "verification_method": "Email",
                           "notification_methods": ["Email"], "step": 1}],
              "entries": [{
                "page_id": "page-id",
                "fields": [{
                  "signer_id": "signer-id", "field_id": "field-id",
                  "field_name": "Job title", "field_required": false,
                  "display_settings": {
                    "left": 69, "top": 282, "width": 421, "height": 45.86,
                    "fontSize": 18, "fontFamily": "Arial",
                    "backgroundColor": "#D5EBFF"
                  }
                }]
              }]
            }

        ``left``, ``top``, ``width``, ``height``, and ``fontSize`` are required
        150-DPI page-image pixel values; width/height/font size must be positive,
        coordinates non-negative, and the rectangle must stay within the page.
        ``fontFamily`` and ``backgroundColor`` are optional.
        ``field_name`` (at most 255 characters, without HTML) and
        ``field_required`` replace the definition's name and required flag on
        this document only. Omit them, or send null, to use the definition's.
        They do not apply to signature, initial and signatureDate fields. Local validation
        checks geometry and field keys; page bounds require the dimensions from
        ``documents.get()`` and must be checked by the caller.
        ``signers`` is optional for ``collect``: the signers are the field
        owners. A signer listed there (to set its methods, step, capacity or
        ``embedded``) must own at least one field, matched by exact ID (the
        API compares these case-sensitively). A collect assignment needs at
        least one placed field per capacity for a contact with two capacities.

        ``DigitalCertificate`` signers require ``method="virtual"``. A collect
        assignment raises :class:`~assinafy.errors.ValidationError` with the
        stable ``errors["code"]`` value
        ``"digital_certificate_requires_virtual_method"`` before any request.

        Example response (``data`` envelope unwrapped)::

            {
              "resource": "assignment",
              "id": "assignment-id",
              "document_id": "document-id",
              "created_at": "2026-06-03T03:54:16Z",
              "sender_email": "owner@example.com",
              "method": "virtual",
              "expires_at": null,
              "message": "Please sign",
              "signers": [
                {"id": "1031ff86...", "full_name": "John Doe",
                 "email": "john@example.com", "verification_method": "Email",
                 "notification_methods": ["Email"], "step": 1, "notified": true,
                 "completed": false}
              ],
              "copy_receivers": [],
              "items": [{"id": "1031ff87...", "field": {"type": "virtual"},
                         "completed": false}],
              "summary": {"signer_count": 1, "completed_count": 0},
              "signing_urls": [{"signer_id": "1031ff86...", "embedded": false,
                                "url": "https://app.assinafy.com.br/sign/..."}]
            }
        """
        doc_id = self._path_id(document_id, "Document ID")
        body = build_assignment_payload(payload)
        headers = idempotency_headers(idempotency_key)
        self._logger.info(
            "Creating assignment", {"document_id": doc_id, "signers": len(body.get("signers", []))}
        )
        return self._call_dict(
            "Failed to create assignment",
            lambda: self._http.post(f"documents/{doc_id}/assignments", json=body, headers=headers),
        )

    def estimate_cost(
        self,
        document_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments/estimate-cost``.

        Prices an assignment without creating it; OAuth applications need
        ``documents:write``. The published body accepts optional ``method``,
        ``entries``, ``approvers``, ``allow_handoff``, ``hide_signers`` and
        ``hide_signer_count`` as on :meth:`create`, and signer
        pricing descriptors containing ``verification_method`` and
        ``notification_methods``, plus optional ``sign_as``, ``id``, ``step``
        and ``embedded``. Pass the same signer list as :meth:`create` to price
        both capacities of one contact once. Without an explicit capacity
        on both entries the API prices them separately.
        The document marks ``signers`` required only
        for ``virtual``, but the API prices per signer in both modes and
        rejects a signer-less estimate with ``400``, so the SDK requires at
        least one signer locally. ``entries`` do not change the price and are
        needed only when a contact is listed twice. Placement is checked here
        only for those contacts, ``field_name`` and ``field_required`` for all.
        Pricing permits partial step numbering, but each ``DigitalCertificate``
        signer still needs a separate step and ``method="virtual"``. A collect
        estimate raises :class:`~assinafy.errors.ValidationError` with
        ``errors["code"] == "digital_certificate_requires_virtual_method"``
        before any request.

        Example request body (JSON)::

            {"method": "virtual",
             "signers": [{"verification_method": "Whatsapp",
                          "notification_methods": ["Whatsapp"]}]}

        Example response (``data`` envelope unwrapped)::

            {"documents": 1, "credits": 0.45, "needs_extra_document": false,
             "extra_document_cost": 0, "total_credits": 0.45,
             "breakdown": [{"code": "NotificationWhatsapp",
                            "name": "Whatsapp Notification", "cost": 0.45,
                            "quantity": 1, "unit_cost": 0.45}],
             "document_balance": 66, "credit_balance": 0,
             "has_sufficient_resources": true, "blocking_reason": null,
             "message": null}

        ``blocking_reason`` is ``PendingPayment``, ``InsufficientDocuments``,
        ``InsufficientCredits`` or null. Both balances are null when the
        account's documents or credits are not limited.
        """
        doc_id = self._path_id(document_id, "Document ID")
        body = _build_estimate_payload(payload)
        return self._call_dict(
            "Failed to estimate assignment cost",
            lambda: self._http.post(
                f"documents/{doc_id}/assignments/estimate-cost",
                json=body,
            ),
        )

    def _replacement_path(self, document_id: str, signer_id: str) -> str:
        doc_id = self._path_id(document_id, "Document ID")
        sid = self._path_id(signer_id, "Signer ID")
        return f"documents/{doc_id}/signers/{sid}/replacement"

    def preview_replacement(self, document_id: str, signer_id: str) -> dict[str, Any]:
        """``GET /documents/{document_id}/signers/{signer_id}/replacement`` — no body.

        Only the member who sent the document can read or replace its signer.
        Example response (``data`` envelope unwrapped)::

            {"documents": [{"id": "doc", "name": "contract.pdf"},
                           {"id": "annex", "name": "annex.pdf"}],
             "channels": ["Email"], "credits": 0}

        ``documents`` are the pending documents that change hands together.
        ``channels`` lists the contact details the new signer needs, and
        ``credits`` the cost of the new invitation. HTTP 404 means the signer
        has nothing left to sign here, 409 that the document no longer awaits
        signatures, and 403 a signer who cannot be replaced or a workspace
        without a paid plan (``PlanRestricted``).
        """
        path = self._replacement_path(document_id, signer_id)
        return self._call_dict("Failed to preview signer replacement", lambda: self._http.get(path))

    def replace_signer(
        self,
        document_id: str,
        signer_id: str,
        *,
        document_ids: builtins.list[str],
        replacement_signer_id: str,
        reason: str,
        max_total_credits: int | float | str | None = None,
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/signers/{signer_id}/replacement``.

        The path identifies the outgoing signer. Pass the pending IDs in preview
        order, a different workspace contact, a reason (1–255 characters) and
        an optional spending ceiling. JSON request::

            {"document_ids": ["doc", "annex"], "signer_id": "new-contact",
             "reason": "Change of representative", "max_total_credits": 0}

        Returns ``{}`` (the API answers ``data: []``). Existing
        fields and signatures are preserved. On 409, preview again and confirm
        the new selection and cost before submitting another request.
        """
        path = self._replacement_path(document_id, signer_id)
        body = build_transfer_payload(document_ids, reason)
        body["signer_id"] = self._require_id(replacement_signer_id, "Replacement signer ID")
        if replacement_signer_id.strip().casefold() == signer_id.strip().casefold():
            raise ValidationError("Replacement signer must be a different contact")
        validate_credit_ceiling(max_total_credits)
        if max_total_credits is not None:
            body["max_total_credits"] = max_total_credits
        return self._call_dict_or_empty(
            "Failed to replace signer", lambda: self._http.post(path, json=body)
        )

    def reset_expiration(
        self,
        document_id: str,
        assignment_id: str,
        expires_at: str | int | float | None,
    ) -> dict[str, Any]:
        """``PUT /documents/{document_id}/assignments/{assignment_id}/reset-expiration``.

        ``expires_at`` accepts an ISO 8601 date or timestamp, or Unix seconds
        as a number or numeric text. An offset is honored. Without one the
        timestamp is UTC, and a date means 23:59 UTC that day. The API requires
        at least one hour in the future and at most ``2106-02-07T06:28:15Z``.
        Send ``None`` (JSON null), zero or empty text to clear expiration.
        The key is always sent. Closed documents reject changes. Pending signers
        invited by email whose turn has come are told by email; sending the
        expiration the assignment already has tells nobody.

        Example request body (JSON)::

            {"expires_at": "2030-08-03T21:00:00Z"}   # or {"expires_at": null}

        Returns the complete assignment payload documented on
        :class:`AssignmentResource`, with ``expires_at`` updated.

        Example response (``data`` envelope unwrapped)::

            {"resource": "assignment", "id": "assignment-id", "document_id": "document-id",
             "created_at": "2026-06-03T03:54:16Z",
             "sender_email": "sender@example.com", "method": "virtual",
             "expires_at": "2030-08-03T21:00:00Z", "message": null,
             "signers": [{"resource": "signer", "id": "signer-id",
                           "full_name": "Example Signer", "email": "signer@example.com",
                           "whatsapp_phone_number": null, "government_id": null,
                           "has_accepted_terms": false,
                           "verification_method": "Email",
                           "notification_methods": ["Email"], "step": 1,
                           "identity_verification_status": null,
                           "notified": true, "completed": false,
                           "notification_history": [
                               {"event": "signature_request", "status": "sent",
                                "error_code": null, "error_message": null,
                                "sent_at": "2026-08-26T12:00:00Z", "failed_at": null}
                           ]}],
             "copy_receivers": [],
             "items": [{"id": "item-id",
                        "page": {"id": "page-id", "number": 1, "height": 2100,
                                 "width": 1275, "download_url": "https://api.example/page"},
                        "signer": {"id": "signer-id", "full_name": "Example Signer",
                                   "email": "signer@example.com"},
                        "field": {"id": "field-id", "name": "Signature",
                                  "type": "signature"},
                        "display_settings": {"left": 69, "top": 282, "width": 421,
                                             "height": 45.86, "fontFamily": "Arial",
                                             "fontSize": 18,
                                             "backgroundColor": "#D5EBFF"},
                        "value": null, "completed": false}],
             "summary": {"signer_count": 1, "completed_count": 0,
                         "signers": [{"id": "signer-id", "full_name": "Example Signer",
                                      "email": "signer@example.com", "completed": false}]},
             "signing_urls": [{"signer_id": "signer-id",
                               "url": "https://api.example/sign/document-id"}]}
        """
        doc_id = self._path_id(document_id, "Document ID")
        asg_id = self._path_id(assignment_id, "Assignment ID")
        validate_expiration(expires_at, "expires_at", allow_none=True)
        return self._call_dict(
            "Failed to update assignment expiration",
            lambda: self._http.put(
                f"documents/{doc_id}/assignments/{asg_id}/reset-expiration",
                json={"expires_at": expires_at},
            ),
        )

    def get_for_signer(
        self,
        signer_access_code: str,
        has_accepted_terms: bool | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /sign?signer-access-code=...`` — assignment view for a signer.

        Returns the document-and-assignment view the signer is allowed to see.
        Requires the signer access code from the signing link (it has no
        expiry; an unknown code returns 401). A ``409`` carries ``ApiError.code``
        ``DocumentNotReady`` while the document is being prepared, held for an
        identity review or certificated (retry with backoff), or
        ``DocumentClosed`` once it declined, was cancelled, expired or failed
        (do not retry). Until the signer enters the code sent to them, it
        answers ``400`` with ``EmailVerificationRequired`` or
        ``WhatsappVerificationRequired``; send that code with
        :meth:`~assinafy.resources.signers.SignerResource.verify_code` first.

        ``expand="envelope"`` adds the code's envelope ``{id, name}`` or null.
        Include ``require_scroll_to_end`` in ``expand`` to receive the top-level
        boolean on open sessions. When true, wait for the signer to scroll
        to the end before enabling the signing action.
        ``document_id`` opens another document in the same envelope that this
        signer is on; their channel verification carries across. After the
        signer finishes all their documents for more than 30 minutes (or the
        workspace is deleted), the response is a minimal closed-code summary::

            {"id": "document-id", "name": "contract.pdf", "status": "certificated",
             "current_signer": {"id": "signer-id", "verification_method": "Email",
                                "notification_methods": ["Email"], "completed": true},
             "is_signer_access_closed": true,
             "certified_copy": {"available": true, "notification_method": "Email",
                                "resends_left": null}}

        Other signer operations then return HTTP 410. Check ``certified_copy.available``
        before requesting a copy. After retention erasure the name is empty and
        no copy is available. An open-code response includes these status/copy keys too,
        as ``"is_signer_access_closed": false`` and ``"certified_copy":
        {"available": false, "notification_method": null, "resends_left": null}``.
        The unwrapped document includes ``current_signer`` with their
        ``verification_method``, ``notification_methods`` and ``completed``
        state. Its assignment contains only this signer's items and omits
        ``signers``, ``signing_urls``, ``copy_receivers`` and ``summary``.
        ``current_signer`` adds ``"role": "approver"`` for an approver and
        ``"allow_handoff": true`` for a signer who can use ``signers.handoff()``.
        ``has_accepted_terms`` must be boolean when provided.

        A ``DigitalCertificate`` signer must have confirmed their data **and**
        accepted the terms before this returns the document; otherwise it is a
        400. The ``has_accepted_terms`` query parameter is too late to open that
        gate — call
        :meth:`~assinafy.resources.signers.SignerResource.confirm_data` with
        ``has_accepted_terms=True`` (or
        :meth:`~assinafy.resources.signers.SignerResource.accept_terms` after
        confirming their data) first.

        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"resource": "document", "id": "document-id", "account_id": "account-id",
             "template_id": null, "team_id": null, "name": "contract.pdf",
             "status": "pending_signature", "require_scroll_to_end": true,
             "artifacts": {"original": "https://api.example/document/original"},
             "is_closed": false, "signing_url": "https://app.example/sign/document-id",
             "decline_reason": null, "declined_by": null, "tags": [],
             "assignment": {"id": "assignment-id", "document_id": "document-id",
                            "created_at": "2026-06-03T03:54:16Z",
                            "sender_email": "sender@example.com", "method": "virtual",
                            "expires_at": null, "message": null,
                            "items": [{"id": "item-id", "field": {"type": "virtual"},
                                       "completed": false}]},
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
        if has_accepted_terms is not None and not isinstance(has_accepted_terms, bool):
            raise ValidationError("has_accepted_terms must be boolean")
        expansion = normalize_expand(expand, frozenset({"envelope", "require_scroll_to_end"}))
        doc_id = None if document_id is None else self._path_id(document_id, "Document ID")
        query = self._signer_query(
            signer_access_code,
            has_accepted_terms=has_accepted_terms,
            expand=expansion,
            document_id=doc_id,
        )
        return self._call_dict(
            "Failed to fetch signer assignment",
            lambda: self._http.get("sign", params=query),
        )

    def sign(
        self,
        document_id: str,
        assignment_id: str,
        entries: builtins.list[dict[str, Any]],
        signer_access_code: str,
        *,
        scrolled_to_end: bool | None = None,
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments/{assignment_id}``.

        Send ``scrolled_to_end=True`` in the query only after the signer reaches
        the end. This is a declaration by the signing page. Omitting it when
        required returns HTTP 400 with code ``ScrollToEndRequired``.

        Submits a signer's completed items. ``entries`` is sent as the raw JSON
        request body. Virtual assignments have no input fields and use ``[]``
        after :meth:`~assinafy.resources.signers.SignerResource.confirm_data`.
        Collect items require ``itemId``, ``fieldId`` and ``pageId``. For ``value``,
        send text, an exact choice, a JSON number for a number field or a
        boolean for a checkbox (true when required). Omit ``value`` or send
        null to leave an optional item empty.
        HTTP 400 ``SignatureMissing`` means a required signature image is absent,
        including on virtual assignments with ``require_signature_image``.
        Use :meth:`~assinafy.resources.signers.SignerResource.upload_signature`.
        Upload both signature and initial images before collect signing, even
        without an initials field. Those items use the stored images, not value;
        signatureDate uses the server's signing time in UTC-3. Omitted read-only
        and optional fields are filled automatically; required values must be sent.

        Example request body (JSON array)::

            [{"itemId": "615605f8...", "fieldId": "61521202...",
              "pageId": "615213ed...", "value": "Annual"},
             {"itemId": "item-2", "fieldId": "checkbox-id",
              "pageId": "615213ed...", "value": true}]

        Example response (``data`` envelope unwrapped)::

            {"resource": "assignment", "id": "assignment-id",
             "document_id": "document-id", "method": "collect",
             "signers": [{"id": "signer-id", "full_name": "Example Signer",
                          "email": null, "completed": true}],
             "items": [{"id": "615605f8...", "value": "Annual", "completed": true},
                       {"id": "item-2", "value": true, "completed": true}],
             "summary": {"signer_count": 1, "completed_count": 1}}

        ``{}`` is also a valid success payload. A ``400`` carries
        ``ApiError.code`` ``SignerDataUnconfirmed``, ``EmailVerificationRequired``,
        ``WhatsappVerificationRequired``, ``IdentityVerificationRequired``,
        ``TermsNotAccepted`` or ``DigitalCertificateRequired`` when the signer
        must finish that step first. Repeating a completed signature changes nothing and returns
        the current assignment. DigitalCertificate signers must use the hosted
        certificate flow instead; this endpoint returns HTTP 400 for them.
        HTTP 403 means the code is an approver's: use ``signers.approve()``.
        HTTP 409 without a code means the signer was replaced or handed the
        document off meanwhile.
        The signer response exposes only their items, omits signing_urls and
        redacts other parties' contact details and identity numbers.
        """
        doc_id = self._path_id(document_id, "Document ID")
        asg_id = self._path_id(assignment_id, "Assignment ID")
        query = self._signer_query(signer_access_code, scrolled_to_end=scrolled_to_end)
        if not isinstance(entries, list) or any(
            not isinstance(entry, dict)
            or any(
                not isinstance(entry.get(field), str) or not entry[field].strip()
                for field in ("itemId", "fieldId", "pageId")
            )
            or entry.keys() - {"itemId", "fieldId", "pageId", "value"}
            or not isinstance(entry.get("value"), (str, int, float, type(None)))
            or (isinstance(entry.get("value"), float) and not math.isfinite(entry["value"]))
            for entry in entries
        ):
            raise ValidationError("Invalid assignment entry list")
        return self._call_dict(
            "Failed to sign assignment",
            lambda: self._http.post(
                f"documents/{doc_id}/assignments/{asg_id}", params=query, json=entries
            ),
        )

    def decline(
        self,
        document_id: str,
        assignment_id: str,
        decline_reason: str,
        signer_access_code: str,
    ) -> None:
        """``PUT /documents/{document_id}/assignments/{assignment_id}/reject``.

        Records a signer's refusal or an approver's rejection. ``decline_reason`` is required and
        limited to 2000 characters. HTTP 409 means the signer was replaced or
        handed the document off meanwhile, and nothing was declined.

        Example request body (JSON)::

            {"decline_reason": "I do not agree with the terms."}

        OpenAPI returns ``data: []`` on success; the SDK maps that empty result
        to ``None``.
        """
        doc_id = self._path_id(document_id, "Document ID")
        asg_id = self._path_id(assignment_id, "Assignment ID")
        query = self._signer_query(signer_access_code)
        reason = validate_decline_reason(decline_reason)
        self._call_void(
            "Failed to decline assignment",
            lambda: self._http.put(
                f"documents/{doc_id}/assignments/{asg_id}/reject",
                params=query,
                json={"decline_reason": reason},
            ),
        )

    def whatsapp_notifications(
        self,
        document_id: str,
        assignment_id: str,
    ) -> builtins.list[dict[str, Any]]:
        """``GET /documents/{document_id}/assignments/{assignment_id}/whatsapp-notifications``.

        Lists the rendered WhatsApp notification messages sent for the
        assignment (header/body/buttons text exactly as the signer sees them).
        OAuth applications need the ``documents:read`` scope. ``404`` when the
        document is not in the workspace or belongs to a team the member does
        not see.

        Example response (``data`` envelope unwrapped)::

            [{"sent_at": "2026-07-07T12:00:00Z",
              "header": "Documento para assinatura: Contrato",
              "body": "Oi, Maria.\\n\\nJoão enviou um documento...",
              "buttons": [{"text": "Abrir documento"}],
              "phone_number": "+5511999990001",
              "signer_id": "1031ff86..."}]

        Request body: none.
        """
        doc_id = self._path_id(document_id, "Document ID")
        asg_id = self._path_id(assignment_id, "Assignment ID")
        return self._call_plain_list(
            "Failed to list WhatsApp notifications",
            lambda: self._http.get(
                f"documents/{doc_id}/assignments/{asg_id}/whatsapp-notifications"
            ),
        )

    def identity_verification(
        self, document_id: str, assignment_id: str, signer_id: str
    ) -> dict[str, Any]:
        """``GET /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/identity-verification``.

        Workspace review of a signer's identity-document verification. Request
        body: none. HTTP 404 means the assignment, signer or verification does
        not exist. Evidence images are available only while status is InReview.
        Direct provider approval has no evidence here; see the
        ``signer_identity_verified`` document activity instead.
        OAuth applications can read this summary with ``documents:read``;
        evidence images and review decisions require a person in Assinafy or
        its own apps. An envelope has one identity check per signer, accessible
        from any of their documents; a rejection cancels the whole envelope.

        Complete response example (``data`` envelope unwrapped)::

            {"id": "verification-id", "status": "InReview",
             "verification_method": "IdDocumentFaceMatchBasic",
             "reason_codes": [{"code": "NAME_MISMATCH",
                               "description": "Registered and document names differ"}],
             "evidence_available": true,
             "expected": {"name": "Example Signer", "cpf": "00000000000"},
             "document": {"type": "CNH", "name": "EXAMPLE SIGNER",
                          "cpf": "00000000000"},
             "matches": {"cpf": true, "name": 0.52, "birth_date": null},
             "checks": [{"name": "name", "result": "review", "score": 0.52,
                         "reasons": ["NAME_MISMATCH"]}],
             "images": ["document_front", "document_back", "face"],
             "ruleset_version": "2026-10-12.2", "evidence_sha256": null,
             "reviewed_by": null, "reviewed_at": null, "review_note": null,
             "completed_at": null}

        Statuses: Pending, InReview, Approved, Declined, Expired, Abandoned.
        Evidence objects and their members may be null; unknown reason codes
        are preserved. The summary contains no image bytes or biometrics.
        """  # noqa: E501
        path = self._identity_verification_path(document_id, assignment_id, signer_id)
        return self._call_dict(
            "Failed to fetch signer identity review", lambda: self._http.get(path)
        )

    def download_identity_verification_image(
        self, document_id: str, assignment_id: str, signer_id: str, name: str
    ) -> bytes:
        """``GET /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/identity-verification/images/{name}``.

        Fetch evidence bytes for the workspace reviewer. ``name`` is one of
        ``document_front``, ``document_back``, ``document_pdf`` or ``face`` and
        must appear in the review's ``images`` list. Request body: none.
        Returns JPEG/PNG bytes, or PDF bytes for a digital document. The API
        sends ``Cache-Control: no-store``; keep evidence out of caches and logs.
        All images return HTTP 404 once the review is decided, or when absent.
        Third-party OAuth applications receive HTTP 403; images are for a
        person reviewing in Assinafy. Assinafy's own apps can use
        ``documents:read`` for their signed-in user.
        """  # noqa: E501
        path = self._identity_verification_path(document_id, assignment_id, signer_id)
        if not isinstance(name, str) or name not in {
            "document_front",
            "document_back",
            "document_pdf",
            "face",
        }:
            raise ValidationError("Invalid identity verification image name")
        return self._call_binary(
            "Failed to download signer identity review image",
            lambda: self._http.get(f"{path}/images/{name}"),
        )

    def review_identity_verification(
        self,
        document_id: str,
        assignment_id: str,
        signer_id: str,
        decision: str,
        *,
        note: str | None = None,
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/identity-verification/review``.

        Decide an InReview verification while the document is pending_signature
        or pending_identity_review. ``decision`` is Approved or Rejected; the
        optional ``note`` is at most 2000 characters and is omitted when None.
        Approval releases certification once all signers have signed and every
        review is approved. Rejection cancels the document as rejected_by_user
        and sends cancellation notices to signers and copy receivers. The note
        is recorded in activity and sent to the provider, never to the signer.
        Third-party OAuth applications receive HTTP 403: the certificate
        identifies the reviewer. Assinafy's own apps can use ``documents:write``
        for their signed-in user. An envelope's shared check is decided from
        any of the signer's documents; rejection cancels the whole envelope.

        Request body (JSON)::

            {"decision": "Approved", "note": "Identity confirmed by the reviewer"}

        Response: the complete :meth:`identity_verification` shape, for example::

            {"id": "verification-id", "status": "Approved",
             "verification_method": "IdDocumentFaceMatchBasic",
             "reason_codes": [], "evidence_available": true,
             "expected": null, "document": null, "matches": null,
             "checks": [], "images": [], "ruleset_version": null,
             "evidence_sha256": null,
             "reviewed_by": {"id": "user-id", "name": "Example Reviewer"},
             "reviewed_at": "2026-10-17T12:00:00Z",
             "review_note": "Identity confirmed by the reviewer",
             "completed_at": "2026-10-17T12:00:00Z"}

        HTTP 400 means an invalid decision or a review/document state that
        cannot be decided; HTTP 404 means no matching verification exists.
        """  # noqa: E501
        path = self._identity_verification_path(document_id, assignment_id, signer_id)
        if not isinstance(decision, str) or decision not in {"Approved", "Rejected"}:
            raise ValidationError("decision must be Approved or Rejected")
        if note is not None and (not isinstance(note, str) or len(note) > 2000):
            raise ValidationError("note must be a string of at most 2000 characters")
        body = clean_params({"decision": decision, "note": note})
        return self._call_dict(
            "Failed to decide signer identity review",
            lambda: self._http.post(f"{path}/review", json=body),
        )

    def _identity_verification_path(
        self, document_id: str, assignment_id: str, signer_id: str
    ) -> str:
        return f"{self._signer_path(document_id, assignment_id, signer_id)}/identity-verification"

    def _signer_path(self, document_id: str, assignment_id: str, signer_id: str) -> str:
        doc_id = self._path_id(document_id, "Document ID")
        asg_id = self._path_id(assignment_id, "Assignment ID")
        sid = self._path_id(signer_id, "Signer ID")
        return f"documents/{doc_id}/assignments/{asg_id}/signers/{sid}"

    def create_embed_session(
        self, document_id: str, assignment_id: str, signer_id: str
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/embed-sessions``.

        Create a single-use iframe URL for a signer marked ``embedded=True``.
        Uses workspace credentials; request body: none. Load the URL on a
        configured workspace embed origin within five minutes. Opening it
        spends its token; mint a fresh session whenever the signer reopens the
        page. Treat the returned URL as a credential and never log it.

        Response (``data`` envelope unwrapped)::

            {"url": "https://app.assinafy.com.br/embed/example-token",
             "expires_at": "2030-01-01T12:05:00Z"}

        HTTP 400: signer is not embedded; 403: plan lacks Embed, the caller is
        not an owner or organizer of the workspace, or the token belongs to a
        third-party OAuth application; 404: unknown
        document/assignment/signer; 409: already signed, document not ready or
        unavailable, or embed origins missing; 429: over 30 sessions per hour
        for this signer of the assignment, or too many API requests. Wait
        ``ApiError.retry_after`` seconds. No retries are automatic. For envelopes, a session on a
        pending document lists all of that signer's remaining documents.
        """  # noqa: E501
        path = self._signer_path(document_id, assignment_id, signer_id)
        return self._call_dict(
            "Failed to create embed session", lambda: self._http.post(f"{path}/embed-sessions")
        )

    def resend_notification(
        self,
        document_id: str,
        assignment_id: str,
        signer_id: str,
    ) -> dict[str, Any]:
        """``PUT /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/resend``.

        Resends a signer's signature-request notification and can send a real
        message. The notification channel is charged again; call
        :meth:`estimate_resend_cost` first when cost must be known.
        The signer must be incomplete and the document pending signature, with
        an unexpired deadline, an identity check that was not declined or
        abandoned (that signer needs a new assignment), at least two minutes
        since the last reminder and fewer than ten reminders in 24 hours
        (``400`` otherwise). Documents in an envelope share this signer
        limit, including envelope reminders. An ambiguous delivery counts;
        public invitation requests are separate.
        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"is_sent": true, "document_id": "1031ff86...",
             "signer_id": "1031ff86..."}
        """
        path = self._signer_path(document_id, assignment_id, signer_id)
        return self._call_dict(
            "Failed to resend signer notification", lambda: self._http.put(f"{path}/resend")
        )

    def estimate_resend_cost(
        self,
        document_id: str,
        assignment_id: str,
        signer_id: str,
    ) -> dict[str, Any]:
        """``POST /documents/{document_id}/assignments/{assignment_id}/signers/{signer_id}/estimate-resend-cost``.

        Estimates the cost of resending a signer's notification. A reminder
        uses no document. Request body: none. ``credit_balance`` is null when
        account credits are unlimited.
        An estimate does not check the deadline, a declined or abandoned
        identity check or reminder throttles; sending
        can still be refused even when the estimate reports sufficient credits.

        Example response (``data`` envelope unwrapped)::

            {"total": 0.45,
             "breakdown": [{"code": "NotificationWhatsappResend",
                            "name": "Whatsapp Notification Resend", "cost": 0.45}],
             "credit_balance": 10, "has_sufficient_credits": true}
        """  # noqa: E501
        path = self._signer_path(document_id, assignment_id, signer_id)
        return self._call_dict(
            "Failed to estimate resend cost",
            lambda: self._http.post(f"{path}/estimate-resend-cost"),
        )
