from __future__ import annotations

import builtins
from typing import Any

from ..errors import ValidationError
from ..utils import QUERY_PARAM_ALIASES, clean_params
from .base import BaseResource

_CREATE_FIELDS = frozenset({"name", "type", "regex", "is_required"})
_UPDATE_FIELDS = frozenset({"name", "regex", "is_active"})
# Built into every account and absent from GET /field-types: the API refuses to create them.
_BUILT_IN_TYPES = frozenset({"signature", "initial", "signatureDate"})


class FieldResource(BaseResource):
    """Field-definition endpoints (custom and standard fields).

    The documented ``resource`` value is ``"field"``; ``"field_definition"``
    is also preserved when returned by the API.
    """

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/fields`` — create a custom field.

        ``payload`` requires ``type`` (one of the values returned by
        :meth:`list_types`) and ``name``. Optional: ``regex``, ``is_required``.
        The built-in ``signature``, ``initial`` and ``signatureDate`` types
        cannot be created and raise :class:`~assinafy.errors.ValidationError`
        before any request (the API answers ``400``): every workspace already
        has one definition of each, returned by :meth:`list` with
        ``include_standard``.
        ``regex`` is a delimited pattern such as ``"/^[0-9]+$/"``; the API
        answers ``400`` to an undelimited one.
        ``is_read_only``/``is_visible`` are server-controlled response fields,
        not accepted create input.

        Example request body (JSON)::

            {"type": "text", "name": "CPF"}

        Example response (``data`` envelope unwrapped)::

            {"resource": "field", "id": "1031ff86...", "name": "CPF",
             "type": "text", "regex": null, "is_pre_defined": false,
             "is_active": true, "is_required": true, "is_standard": false,
             "is_read_only": false, "is_visible": true}
        """
        if not isinstance(payload, dict):
            raise ValidationError("Field payload must be a mapping")
        unknown = payload.keys() - _CREATE_FIELDS
        if unknown:
            raise ValidationError(f"Unknown field attributes: {', '.join(sorted(unknown))}")
        payload = clean_params(payload)
        self._require_id(payload.get("type"), "type")
        if payload["type"] in _BUILT_IN_TYPES:
            raise ValidationError("signature, initial and signatureDate fields cannot be created")
        self._require_id(payload.get("name"), "name")
        if payload.get("regex") is not None and not isinstance(payload["regex"], str):
            raise ValidationError("regex must be a string or None")
        if "is_required" in payload and not isinstance(payload["is_required"], bool):
            raise ValidationError("is_required must be boolean")
        acc_id = self._account_id(account_id)
        return self._call_dict(
            "Failed to create field definition",
            lambda: self._http.post(
                f"accounts/{acc_id}/fields",
                json=payload,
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
                {"resource": "field", "id": "field-id", "name": "Nome",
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

            {"resource": "field", "id": "1031ff86...", "name": "CPF",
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

        Accepts ``name``, ``regex`` and ``is_active`` (whether the field is
        offered for new placements; documents and templates already using an
        inactive field keep working). ``regex`` is a delimited pattern such as
        ``"/^[0-9]+$/"``. Passing ``{"regex": None}`` is preserved and clears
        the field's regex, matching
        :meth:`~assinafy.resources.tags.TagResource.update`'s handling of
        ``color: None``; other ``None`` values are omitted.

        Example request body (JSON)::

            {"name": "CPF updated", "is_active": false}    # or {"regex": null}

        Returns the updated field-definition object (``data`` envelope unwrapped).

        Example response (``data`` envelope unwrapped)::

            {"resource": "field", "id": "1031ff86...", "name": "CPF updated",
             "type": "text", "regex": null, "is_pre_defined": false,
             "is_active": false, "is_required": true, "is_standard": false,
             "is_read_only": false, "is_visible": true}
        """
        acc_id = self._account_id(account_id)
        fid = self._path_id(field_id, "Field ID")
        if not isinstance(payload, dict):
            raise ValidationError("Field payload must be a mapping")
        unknown = payload.keys() - _UPDATE_FIELDS
        if unknown:
            raise ValidationError(f"Unknown field attributes: {', '.join(sorted(unknown))}")
        payload = {k: v for k, v in payload.items() if k == "regex" or v is not None}
        if "name" in payload:
            self._require_id(payload["name"], "name")
        if payload.get("regex") is not None and not isinstance(payload["regex"], str):
            raise ValidationError("regex must be a string or None")
        if "is_active" in payload and not isinstance(payload["is_active"], bool):
            raise ValidationError("is_active must be boolean")
        if not payload:
            raise ValidationError("At least one field attribute is required")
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
        count as no value. The field definition decides whether it is valid.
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
             {"type": "date", "name": "Data"}]

        Request body: none.
        """
        return self._call_plain_list(
            "Failed to list field types",
            lambda: self._http.get("field-types"),
        )
