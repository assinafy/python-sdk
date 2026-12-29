from __future__ import annotations

from typing import Any

from ..utils import QUERY_PARAM_ALIASES, build_team_target, clean_params
from .base import BaseResource


class TemplateResource(BaseResource):
    """Template discovery and team placement.

    Document creation from a template lives on
    :meth:`assinafy.resources.documents.DocumentResource.create_from_template`.

    Use ``get`` to read a single template with its default document tags.
    Team members see all team templates, including in sender-only teams.
    """

    def list(
        self,
        params: dict[str, Any] | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """``GET /accounts/{account_id}/templates`` — list workspace templates.

        ``params`` accepts the published ``page``, ``per_page`` (sent as
        ``per-page``; 20 by default, at most 50, and a larger value answers 50)
        and ``search``. Filter by comma-separated ``tags`` (all IDs must match)
        or ``status`` (New, Uploading, Uploaded, Processing, Ready, Failed).
        Set ``sort`` to ``name`` or ``updated_at``. Prefix with - for descending
        order (default ``-updated_at``). ``expand="default_document_tags"`` adds
        those tags to each row.

        Example response (``data`` envelope unwrapped, ``meta`` from
        ``x-pagination-*`` headers)::

            {"data": [
                {"resource": "template", "id": "fa7f3e52...", "name": "nda.pdf",
                 "document_name": "nda.pdf", "message": null, "status": "Ready", "team_id": null,
                 "pages": [{"id": "fa7f3e52...", "number": 1, "height": 2100,
                            "width": 1275, "download_url": "https://api.example/page",
                            "fields": [{"id": "placement-id", "field_id": "field-id",
                                        "role_id": "role-id", "label": "Signature",
                                        "display_settings": {"left": 69, "top": 282},
                                        "created_at": "2024-07-19T15:23:03Z",
                                        "updated_at": "2024-07-19T15:23:03Z"}]}],
                 "roles": [{"id": "fa7f3e52...", "name": "Editor",
                            "assignment_type": "Editor",
                            "created_at": "2024-07-19T15:23:03Z",
                            "updated_at": "2024-07-19T15:23:03Z"}],
                 "tags": [{"id": "fa8c09f3...", "name": "HR"}],
                 "created_at": "2024-07-19T15:23:03Z",
                 "updated_at": "2024-07-19T15:23:03Z"}
             ],
             "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}

        ``default_document_tags`` is omitted from lists without that expansion.
        Request body: none.
        """
        acc_id = self._account_id(account_id)
        cleaned = clean_params(params if params is not None else {}, QUERY_PARAM_ALIASES)
        return self._call_list(
            "Failed to list templates",
            lambda: self._http.get(f"accounts/{acc_id}/templates", params=cleaned),
        )

    def move_to_team(
        self, template_id: str, team_id: str | None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/templates/{template_id}/team``.

        Send ``{"team_id": "team-id"}`` to move the template. The creator may
        select a team they belong to. Owners may select any team or use null
        or an empty string for workspace visibility. Requires ``templates:write``
        with OAuth. Only future documents inherit the new team.

        Returns the template object shown in :meth:`get`, with the new
        ``team_id`` (null outside a team) and without ``default_document_tags``.
        """
        acc_id = self._account_id(account_id)
        tmpl_id = self._path_id(template_id, "Template ID")
        body = build_team_target(team_id)
        path = f"accounts/{acc_id}/templates/{tmpl_id}/team"
        return self._call_dict("Failed to move template", lambda: self._http.put(path, json=body))

    def get(self, template_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/templates/{template_id}`` — fetch one template.

        Production serves this legacy route for an existing workspace
        template. A missing template or unavailable route returns HTTP 404.
        ``default_document_tags`` lists the tags auto-applied to documents
        created from this template.

        Example response (``data`` envelope unwrapped)::

            {"resource": "template", "id": "fa7f3e52...", "name": "nda.pdf",
             "document_name": "nda.pdf", "message": null, "status": "Ready", "team_id": null,
             "pages": [{"id": "page-id", "number": 1, "height": 2100,
                        "width": 1275, "download_url": "https://api.example/page",
                        "fields": [{"id": "placement-id", "field_id": "field-id",
                                    "role_id": "role-id", "label": "Signature",
                                    "display_settings": {"left": 69, "top": 282},
                                    "created_at": "2024-07-19T15:23:03Z",
                                    "updated_at": "2024-07-19T15:23:03Z"}]}],
             "roles": [{"id": "role-id", "name": "Signer",
                        "assignment_type": "Signer",
                        "created_at": "2024-07-19T15:23:03Z",
                        "updated_at": "2024-07-19T15:23:03Z"}],
             "tags": [{"id": "tag-id", "name": "HR"}],
             "default_document_tags": [{"id": "tag-id", "name": "Signed"}],
             "created_at": "2024-07-19T15:23:03Z",
             "updated_at": "2024-07-19T15:23:03Z"}

        Request body: none.
        """
        acc_id = self._account_id(account_id)
        tmpl_id = self._path_id(template_id, "Template ID")
        return self._call_dict(
            "Failed to fetch template",
            lambda: self._http.get(f"accounts/{acc_id}/templates/{tmpl_id}"),
        )
