from __future__ import annotations

import builtins
import re
from typing import Any

from ..errors import ValidationError
from ..utils import (
    QUERY_PARAM_ALIASES,
    clean_params,
    idempotency_headers,
    normalize_expand,
    validate_tag_name,
)
from .base import BaseResource

_HEX_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")


_TAG_EXPANSIONS = frozenset(
    {"in_use", "documents_count", "templates_count", "default_for_templates_count"}
)


def tag_query(expand: str | list[str] | None) -> dict[str, Any]:
    """Build the same expand query for workspace and document tags."""
    return clean_params({"expand": normalize_expand(expand, _TAG_EXPANSIONS)})


class TagResource(BaseResource):
    """Workspace tag endpoints for organizing documents and templates.

    Pass ``expand`` as a list or comma-separated names to include usage
    information on returned tags, including those on document tag routes.
    Asking for ``in_use`` or ``documents_count`` requires access to every team.
    Single objects include ``resource``. An expanded tag looks like this::

        {"resource": "tag", "id": "tag-id", "name": "Contracts", "color": null,
         "created_at": "2026-06-05T16:33:35Z", "updated_at": "2026-06-05T16:33:35Z",
         "in_use": true, "documents_count": 2, "templates_count": 1,
         "default_for_templates_count": 0}
    """

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/tags`` — list workspace tags.

        ``params`` accepts ``search``, ``expand`` (see :class:`TagResource`),
        ``sort`` (``name``, the default, ``created_at`` or ``updated_at``; prefix
        with ``-`` for descending), ``page`` and ``per_page`` (sent as
        ``per-page``; 20 by default, at most 50). Other keys are
        forwarded for compatibility with deployments that implement the API's
        global list-query options. Returns ``{"data": [...], "meta": {...}}``
        when the API returns pagination headers.

        Example response (``data`` envelope unwrapped)::

            {"data": [
                {"id": "1031f654...", "name": "Contracts",
                 "color": null, "created_at": "2026-06-05T16:33:35Z",
                 "updated_at": "2026-06-05T16:33:35Z"}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        query = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        if "expand" in query:
            query.update(tag_query(query["expand"]))
        return self._call_list(
            "Failed to list tags",
            lambda: self._http.get(
                f"accounts/{acc_id}/tags",
                params=query,
            ),
        )

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/tags`` — create a workspace tag.

        ``payload`` requires ``name`` (maximum 64 characters) and may include
        ``color`` as a 6-character hex value, with or without a leading ``#``.
        Names are unique per workspace, ignoring case and accents; a collision
        answers ``409``.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the tag already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running. OAuth
        tokens need the matching read scope for this.

        Optional query: ``expand`` as described on :class:`TagResource`.

        Example request body (JSON)::

            {"name": "Contracts", "color": "ff8800"}

        Example response (``data`` envelope unwrapped)::

            {"resource": "tag", "id": "1031ff86...", "name": "Contracts",
             "color": "ff8800", "created_at": "2026-06-05T20:50:43Z",
             "updated_at": "2026-06-05T20:50:43Z"}
        """
        acc_id = self._account_id(account_id)
        body = _build_tag_payload(payload, require_name=True)
        query = tag_query(expand)
        headers = idempotency_headers(idempotency_key)
        return self._call_dict(
            "Failed to create tag",
            lambda: self._http.post(
                f"accounts/{acc_id}/tags", json=body, params=query, headers=headers
            ),
        )

    def update(
        self,
        tag_id: str,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        expand: str | builtins.list[str] | None = None,
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/tags/{tag_id}`` — update name/color.

        Both keys are optional, but at least one is required. A ``None``
        ``name`` is omitted and leaves the name unchanged; ``{"color": None}``
        is preserved (sent as JSON ``null``) and clears the color.

        Optional query: ``expand`` as described on :class:`TagResource`.

        Example request body (JSON)::

            {"name": "Sales Contracts"}    # or {"color": null} to clear color

        Example response (``data`` envelope unwrapped)::

            {"resource": "tag", "id": "1031ff86...", "name": "Sales Contracts",
             "color": null, "created_at": "2026-06-05T20:50:43Z",
             "updated_at": "2026-06-05T20:50:43Z"}
        """
        acc_id = self._account_id(account_id)
        tid = self._path_id(tag_id, "Tag ID")
        body = _build_tag_payload(payload, require_name=False)
        query = tag_query(expand)
        return self._call_dict(
            "Failed to update tag",
            lambda: self._http.put(f"accounts/{acc_id}/tags/{tid}", json=body, params=query),
        )

    def delete(
        self,
        tag_id: str,
        account_id: str | bool | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """``DELETE /accounts/{account_id}/tags/{tag_id}`` — delete a tag.

        Set ``force=True`` to detach the tag from documents/templates before
        deletion, matching the documented ``force`` query parameter. ``force``
        is keyword-only; a positional boolean remains accepted for compatibility
        with SDK versions before 1.6. In a workspace with teams only a member
        who sees every team can delete a tag; others receive ``403``.
        Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"deleted": true}
        """
        if isinstance(account_id, bool):
            force = force or account_id
            account_id = None
        if not isinstance(force, bool):
            raise ValidationError("force must be boolean")
        acc_id = self._account_id(account_id)
        tid = self._path_id(tag_id, "Tag ID")
        return self._call_dict(
            "Failed to delete tag",
            lambda: self._http.delete(
                f"accounts/{acc_id}/tags/{tid}",
                params=clean_params({"force": force or None}),
            ),
        )


def _build_tag_payload(payload: dict[str, Any], require_name: bool) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("Tag payload must be a mapping")
    unknown = payload.keys() - {"name", "color"}
    if unknown:
        raise ValidationError(f"Unknown tag fields: {', '.join(sorted(unknown))}")
    body: dict[str, Any] = {}

    if require_name or payload.get("name") is not None:
        validate_tag_name(payload.get("name"))
        body["name"] = payload["name"]

    if "color" in payload:
        color = payload["color"]
        if color is not None:
            if not isinstance(color, str) or not _HEX_COLOR_RE.fullmatch(color):
                raise ValidationError(
                    "Tag color must be a 6-character hex value",
                    {"color": color},
                )
        body["color"] = color

    if not body:
        raise ValidationError("At least one tag field is required")
    return body
