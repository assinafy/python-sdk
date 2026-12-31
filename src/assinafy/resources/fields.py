from __future__ import annotations

import builtins
import re
from html.entities import html5
from typing import Any

from ..errors import ValidationError
from ..utils import QUERY_PARAM_ALIASES, clean_params, idempotency_headers
from .base import BaseResource

_ENTITY = re.compile(r"&([a-zA-Z][a-zA-Z0-9]*;|#[0-9]+;|#[xX][0-9a-fA-F]+;)")
_FIELD_KEYS = {"name", "type", "choices", "display", "regex", "is_required", "is_active"}
# Built into every account and absent from GET /field-types: the API refuses to create them.
_BUILT_IN_TYPES = frozenset({"signature", "initial", "signatureDate"})


def _validate_choices(choices: Any) -> None:
    if not isinstance(choices, list) or not 2 <= len(choices) <= 20:
        raise ValidationError("choices must contain 2–20 options")
    for option in choices:
        if (
            not isinstance(option, str)
            or not 1 <= len(option) <= 100
            or option.strip() != option
            or any(ord(char) < 32 or char in "<>\x7f" for char in option)
            or any(entity.startswith("#") or entity in html5 for entity in _ENTITY.findall(option))
        ):
            raise ValidationError("choices must be plain text of 1–100 characters without padding")
        try:
            option.encode("cp1252")
        except UnicodeEncodeError:
            raise ValidationError("choices must use Windows-1252 characters") from None
    if len(set(choices)) != len(choices):
        raise ValidationError("choices must be distinct")


class FieldResource(BaseResource):
    """Field-definition endpoints (custom and standard fields).

    Single fields have ``resource="field_definition"``. Lists omit that key.
    A choice item keeps the options available when the assignment was sent.
    Its display style follows the current field definition.
    """

    def _field_payload(self, payload: dict[str, Any], *, create: bool) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValidationError("Field payload must be a mapping")
        unknown = payload.keys() - _FIELD_KEYS
        if unknown:
            raise ValidationError(f"Unknown field attributes: {', '.join(sorted(unknown))}")
        body = {
            k: v
            for k, v in payload.items()
            if v is not None or (not create and k in {"regex", "display"})
        }
        for key in ("type", "name"):
            if create or key in body:
                self._require_id(body.get(key), key)
        if body.get("type") in _BUILT_IN_TYPES:
            raise ValidationError("signature, initial and signatureDate fields cannot be created")
        if "choices" in body or (create and body["type"] == "choice"):
            _validate_choices(body.get("choices"))
        if body.get("display") not in (None, "menu", "radio"):
            raise ValidationError("display must be menu, radio or None")
        if body.get("regex") is not None and not isinstance(body["regex"], str):
            raise ValidationError("regex must be a string or None")
        for key in ("name", "regex"):
            if len(body.get(key) or "") > 255:
                raise ValidationError(f"{key} must be 255 characters or fewer")
        for key in ("is_required", "is_active"):
            if key in body and not isinstance(body[key], bool):
                raise ValidationError(f"{key} must be boolean")
        if not body:
            raise ValidationError("At least one field attribute is required")
        return body

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/fields`` — create a custom field.

        ``payload`` requires ``type`` (one of the values returned by
        :meth:`list_types`) and ``name``. Both ``is_required`` and ``is_active``
        default to true. A required ``checkbox`` must be ticked. A ``choice`` needs
        2–20 distinct ``choices`` of 1–100 Windows-1252 characters each, without
        surrounding whitespace, control characters, angle brackets or HTML entities.
        Set ``display`` to ``radio`` for buttons or ``menu`` (the default) for a dropdown.
        The built-in ``signature``, ``initial`` and ``signatureDate`` types
        cannot be created and raise :class:`~assinafy.errors.ValidationError`
        before any request (the API answers ``400``): every workspace already
        has one definition of each, returned by :meth:`list` with
        ``include_standard``.
        ``regex`` is a delimited pattern such as ``"/^[0-9]+$/"``; the API
        answers ``400`` to an undelimited one or one that does not compile,
        whatever the field type. Only ``text``, ``personName`` and
        ``companyName`` values are checked against it, and with a pattern a value
        over 10,000 characters is not valid. ``name`` and ``regex`` take at most
        255 characters each.
        ``is_read_only``/``is_visible`` are server-controlled response fields,
        not accepted create input.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the field already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running. OAuth
        tokens need the matching read scope for this.

        Example request body (JSON)::

            {"type": "choice", "name": "Billing", "choices": ["Monthly", "Annual"],
             "display": "radio", "is_required": true, "is_active": true}

        Example response (``data`` envelope unwrapped)::

            {"resource": "field_definition", "id": "field-id", "name": "Billing",
             "type": "choice", "choices": ["Monthly", "Annual"], "display": "radio",
             "regex": null, "is_pre_defined": false,
             "is_active": true, "is_required": true, "is_standard": false,
             "is_read_only": false, "is_visible": true}
        """
        payload = self._field_payload(payload, create=True)
        headers = idempotency_headers(idempotency_key)
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to create field definition",
            lambda: self._http.post(
                f"accounts/{acc_id}/fields",
                json=payload,
                headers=headers,
            ),
        )

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/fields`` — list field definitions.

        ``params`` accepts the documented ``include_standard`` (also return
        the built-in ``signature``, ``initial`` and ``signatureDate``
        definitions) and ``include_inactive`` flags. Other keys are forwarded
        for compatibility with deployments that implement the API's global
        list-query options. Each ``id`` is the ``field_id`` to place on a
        document or template.

        Example response (``data`` envelope unwrapped, ``meta`` from
        ``x-pagination-*`` headers)::

            {"data": [
                {"id": "field-id", "name": "Nome",
                 "type": "personName", "regex": null, "is_pre_defined": true,
                 "is_active": true, "is_required": false, "is_standard": false,
                 "is_read_only": false, "is_visible": true}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 11, "last_page": 1}}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to list field definitions",
            lambda: self._http.get(f"accounts/{acc_id}/fields", params=cleaned),
        )

    def get(self, field_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/fields/{field_id}`` — fetch one field.

        Example response (``data`` envelope unwrapped)::

            {"resource": "field_definition", "id": "1031ff86...", "name": "CPF",
             "type": "text", "regex": null, "is_pre_defined": false,
             "is_active": true, "is_required": true, "is_standard": false,
             "is_read_only": false, "is_visible": true}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        fid = self._path_id(field_id, "Field ID")
        return self._call_dict(
            "Failed to fetch field definition",
            lambda: self._http.get(f"accounts/{acc_id}/fields/{fid}"),
        )

    def update(
        self,
        field_id: str,
        payload: dict[str, Any],
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/fields/{field_id}`` — update a field.

        Send only the attributes to change. The keys follow :meth:`create`.
        ``display=None`` resets a choice to the menu and ``regex=None`` clears
        the pattern. Other null values are omitted. Changing choices affects
        future assignments. The API prevents transitions into or out of
        checkbox and choice types once placed. Standard definitions cannot be
        edited and other predefined fields allow only ``is_active``. Inactive
        fields still work on existing documents and templates.

        Example request body (JSON)::

            {"name": "CPF updated", "is_active": false, "regex": null}

        Returns the updated field-definition object (``data`` envelope unwrapped).

        Example response (``data`` envelope unwrapped)::

            {"resource": "field_definition", "id": "1031ff86...", "name": "CPF updated",
             "type": "text", "regex": null, "is_pre_defined": false,
             "is_active": false, "is_required": true, "is_standard": false,
             "is_read_only": false, "is_visible": true}
        """
        acc_id = self._account_id(account_id)
        fid = self._path_id(field_id, "Field ID")
        payload = self._field_payload(payload, create=False)
        return self._call_dict(
            "Failed to update field definition",
            lambda: self._http.put(f"accounts/{acc_id}/fields/{fid}", json=payload),
        )

    def delete(self, field_id: str, account_id: str | None = None) -> None:
        """``DELETE /accounts/{account_id}/fields/{field_id}`` — delete a field.

        Request body: none. OpenAPI returns ``data: []`` on success; the SDK
        maps that empty result to ``None``.
        """
        acc_id = self._account_id(account_id)
        fid = self._path_id(field_id, "Field ID")
        self._call_void(
            "Failed to delete field definition",
            lambda: self._http.delete(f"accounts/{acc_id}/fields/{fid}"),
        )

    def validate(
        self,
        field_id: str,
        value: Any,
        signer_access_code: str | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/fields/{field_id}/validate?signer-access-code=...``.

        Validates a single value against a field definition's rules in the
        signing flow. ``signer_access_code`` (sent as ``signer-access-code``) is
        required and is the only credential sent — never the client's API key
        or bearer token; a missing or blank code raises
        :class:`~assinafy.errors.ValidationError` before any request. The
        operation accepts a signer access code or workspace credentials; this
        method selects the signer code and :meth:`validate_as_workspace` the
        workspace credentials. ``value`` is always sent and may be of any JSON
        type, including ``None`` (sent as JSON null). Zero, as a number or as
        text, counts as a value; null, ``false``, empty text and an empty list
        count as no value. A checkbox takes a boolean or null. A choice takes
        an exact option, null or empty text. Signer validation checks the options
        on any of their items for that field. Signing checks each item separately.
        The API answers ``400`` while the signer's step has not started
        (sequential signing), ``404`` for a field outside the workspace and
        ``410`` once the access code is closed.

        Example request body (JSON)::

            {"value": "hello"}

        Example response (``data`` envelope unwrapped; ``type`` echoes the field's
        type, e.g. ``cpf`` for a CPF field)::

            {"type": "text", "success": true, "error_message": ""}
        """
        query = self._signer_query(signer_access_code)
        return self._validate(field_id, value, query, account_id)

    def validate_as_workspace(
        self,
        field_id: str,
        value: Any,
        *,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/fields/{field_id}/validate`` with workspace credentials.

        Validates a single value with the configured API key or bearer token,
        the ``security`` published for this operation. No signer access code is
        sent. ``value`` may be of any JSON type, including ``None`` (JSON null),
        with the value semantics described on :meth:`validate`; the returned
        success flag reports whether the field accepts it.

        Example request body (JSON)::

            {"value": "400.676.228-36"}

        Example response (``data`` envelope unwrapped)::

            {"type": "cpf", "success": true, "error_message": ""}
        """
        return self._validate(field_id, value, {}, account_id)

    def validate_multiple(
        self,
        values: builtins.list[dict[str, Any]],
        signer_access_code: str | None = None,
        account_id: str | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``POST /accounts/{account_id}/fields/validate-multiple?signer-access-code=...``.

        ``values`` is a list of objects with exactly ``field_id`` and ``value``
        (sent as the raw JSON request body); any other shape raises
        :class:`~assinafy.errors.ValidationError`. An empty list is forwarded
        and answers ``[]``. ``signer_access_code`` (sent as
        ``signer-access-code``) is required and is the only credential sent; a
        missing or blank code raises :class:`~assinafy.errors.ValidationError`.
        Use :meth:`validate_multiple_as_workspace` with the workspace API key or
        bearer token. Value semantics and the ``400``/``410`` answers are those
        of :meth:`validate`.

        Example request body (JSON array)::

            [{"field_id": "1031ff86...", "value": "hi"}]

        Example response (``data`` envelope unwrapped)::

            [{"field_id": "1031ff86...", "type": "text", "success": true,
              "error_message": ""}]
        """
        query = self._signer_query(signer_access_code)
        return self._validate_multiple(values, query, account_id)

    def validate_multiple_as_workspace(
        self,
        values: builtins.list[dict[str, Any]],
        *,
        account_id: str | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """``POST /accounts/{account_id}/fields/validate-multiple`` with workspace credentials.

        Validates several objects with exactly ``field_id`` and ``value`` using
        the configured API key or bearer token; no signer access code is sent.
        An empty list is forwarded and answers ``[]``.

        Example request body (JSON array)::

            [{"field_id": "1031ff86...", "value": "1111111111111"}]

        Example response (``data`` envelope unwrapped)::

            [{"field_id": "1031ff86...", "type": "cpf", "success": false,
              "error_message": "CPF inválido"}]
        """
        return self._validate_multiple(values, {}, account_id)

    def _validate(
        self, field_id: str, value: Any, query: dict[str, Any], account_id: str | None
    ) -> dict[str, Any]:
        acc_id = self._account_id(account_id)
        fid = self._path_id(field_id, "Field ID")
        return self._call_dict(
            "Failed to validate field value",
            lambda: self._http.post(
                f"accounts/{acc_id}/fields/{fid}/validate", params=query, json={"value": value}
            ),
        )

    def _validate_multiple(
        self,
        values: builtins.list[dict[str, Any]],
        query: dict[str, Any],
        account_id: str | None,
    ) -> builtins.list[dict[str, Any]]:
        if not isinstance(values, list):
            raise ValidationError("Field values must be a list")
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("field_id"), str)
            or not item["field_id"]
            or item.keys() != {"field_id", "value"}
            for item in values
        ):
            raise ValidationError("Each field value requires exactly field_id and value")
        acc_id = self._account_id(account_id)
        return self._call_plain_list(
            "Failed to validate field values",
            lambda: self._http.post(
                f"accounts/{acc_id}/fields/validate-multiple", params=query, json=values
            ),
        )

    def list_types(self) -> builtins.list[dict[str, Any]]:
        """``GET /field-types`` — the types a custom field can be created with.

        The built-in ``signature``, ``initial`` and ``signatureDate`` types are
        not listed. ``cpf`` expects 11 digits and ``cnpj`` 14 characters
        (letters allowed in the first 12); punctuation is ignored.

        Example response (``data`` envelope unwrapped)::

            [{"type": "personName", "name": "Nome"},
             {"type": "cpf", "name": "CPF"},
             {"type": "text", "name": "Texto"},
             {"type": "date", "name": "Data"},
             {"type": "checkbox", "name": "Checkbox"},
             {"type": "choice", "name": "Choice"}]

        Request body: none.
        """
        return self._call_plain_list(
            "Failed to list field types",
            lambda: self._http.get("field-types"),
        )
