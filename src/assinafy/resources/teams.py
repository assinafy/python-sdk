from __future__ import annotations

import builtins
from typing import Any

from ..errors import ValidationError
from ..types import TEAM_VISIBILITIES
from ..utils import build_team_target, clean_params, idempotency_headers
from .base import BaseResource


class TeamResource(BaseResource):
    """Workspace teams: visibility of documents, envelopes and templates.

    Members see all team templates, regardless of visibility.
    A document or envelope filed under a team is seen by the team's members
    (for a ``sender`` team, each record only by its sender) and by owners; one
    with no team is seen by the whole workspace. A record a member does not see
    answers 404 to them and is left out of lists. File records with
    :meth:`DocumentResource.move_to_team`, :meth:`EnvelopeResource.move_to_team`
    and :meth:`TemplateResource.move_to_team`.

    Owners manage teams and decide which API keys and OAuth grants see every
    team. Plans without the Teams feature answer 403 with code
    ``PlanRestricted`` to creating or changing a team, adding members and
    filing under one; listing still works there (``[]`` without teams), and a
    workspace that loses the feature keeps its teams enforced so owners can
    unwind them: moving records out and narrowing credentials are not
    plan-gated. OAuth applications need ``teams:read`` to list and
    ``teams:write`` for every change; member credential reach is never
    available to OAuth applications.

    Single teams have this shape. List items omit ``resource``::

        {"resource": "team", "id": "team-id", "name": "Legal", "visibility": "team",
         "member_ids": ["user-id"], "created_at": "2026-12-10T12:00:00Z",
         "updated_at": "2026-12-10T12:00:00Z"}
    """

    def _path(self, account_id: str | None) -> str:
        return f"accounts/{self._account_id(account_id)}/teams"

    def _team_path(self, team_id: str, account_id: str | None) -> str:
        return f"{self._path(account_id)}/{self._path_id(team_id, 'Team ID')}"

    def list(self, account_id: str | None = None) -> builtins.list[dict[str, Any]]:
        """``GET /accounts/{account_id}/teams`` — list the workspace's teams by name.

        Request body: none. Requires ``teams:read`` for OAuth applications.
        Available on every plan; a workspace without teams answers ``[]``.

        Example response (``data`` envelope unwrapped)::

            [{"id": "team-id", "name": "Legal", "visibility": "team",
              "member_ids": ["user-id"], "created_at": "2026-12-10T12:00:00Z",
              "updated_at": "2026-12-10T12:00:00Z"}]
        """
        path = self._path(account_id)
        return self._call_plain_list("Failed to list teams", lambda: self._http.get(path))

    def create(
        self,
        payload: dict[str, Any],
        account_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/teams`` — create a team (owners only).

        ``name`` is required (at most 64 characters). ``visibility`` is
        ``team`` (default: members see the team's records) or ``sender``
        (each record is seen by its sender only, and by owners). A plan
        without Teams answers 403 with code ``PlanRestricted``. Requires
        ``teams:write`` for OAuth applications.

        ``idempotency_key`` sends the ``Idempotency-Key`` header. After a lost
        response, repeating the key returns the team already created, as it is
        now, instead of creating another. HTTP 404 means it was deleted and 409
        ``IdempotencyKeyInUse`` that the first call is still running. OAuth
        tokens need the matching read scope for this.

        Example request body (JSON)::

            {"name": "Legal", "visibility": "team"}

        Example response (``data`` envelope unwrapped)::

            {"id": "team-id", "name": "Legal", "visibility": "team",
             "member_ids": [], "created_at": "2026-12-10T12:00:00Z",
             "updated_at": "2026-12-10T12:00:00Z"}
        """
        body = _team_payload(payload, require_name=True)
        headers = idempotency_headers(idempotency_key)
        path = self._path(account_id)
        return self._call_dict(
            "Failed to create team", lambda: self._http.post(path, json=body, headers=headers)
        )

    def update(
        self, team_id: str, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/teams/{team_id}`` — rename or change visibility.

        Owners only. Send ``name`` (at most 64 characters) and/or
        ``visibility``; omitted fields stay unchanged. A plan without Teams
        answers 403 with code ``PlanRestricted``; an unknown team answers 404.
        Requires ``teams:write`` for OAuth applications.

        Example request body (JSON)::

            {"visibility": "sender"}

        Example response (``data`` envelope unwrapped)::

            {"id": "team-id", "name": "Legal", "visibility": "sender",
             "member_ids": ["user-id"], "created_at": "2026-12-10T12:00:00Z",
             "updated_at": "2026-12-10T12:30:00Z"}
        """
        body = _team_payload(payload, require_name=False)
        path = self._team_path(team_id, account_id)
        return self._call_dict("Failed to update team", lambda: self._http.put(path, json=body))

    def delete(
        self,
        team_id: str,
        account_id: str | None = None,
        *,
        move_to_team_id: str | None = None,
    ) -> dict[str, Any]:
        """``DELETE /accounts/{account_id}/teams/{team_id}`` — delete a team.

        Owners only. A team that still holds documents, envelopes or templates answers
        409 unless ``move_to_team_id`` says where they go first: another team's
        ID (naming this team raises :class:`~assinafy.errors.ValidationError`,
        the API's 400), or ``""`` for no team (the whole workspace sees them). It is sent as
        the ``team_id`` query parameter; moving into a team needs the Teams
        plan feature. Requires ``teams:write`` for OAuth applications. Request
        body: none.

        Example response (``data`` envelope unwrapped)::

            {"deleted": true}
        """
        if move_to_team_id is not None and (
            not isinstance(move_to_team_id, str)
            or (move_to_team_id and not move_to_team_id.strip())
        ):
            raise ValidationError("move_to_team_id must be a team ID, an empty string or None")
        path = self._team_path(team_id, account_id)
        if move_to_team_id == team_id:
            raise ValidationError("move_to_team_id must name another team")
        query = {} if move_to_team_id is None else {"team_id": move_to_team_id}
        return self._call_dict(
            "Failed to delete team", lambda: self._http.delete(path, params=query)
        )

    def move_contents(
        self, team_id: str, target_team_id: str | None, account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/teams/{team_id}/move`` — move everything a team holds.

        Owners only. Files every document, envelope and template of the team under
        ``target_team_id``, or under no team when it is ``None`` (sent as JSON
        ``null``; the API refuses an empty string, and naming this team raises
        :class:`~assinafy.errors.ValidationError`, the API's 400). Moving into a team needs
        the Teams plan feature; taking records out does not. Scheduled sends
        of the moved documents still go at their time. Requires ``teams:write``
        for OAuth applications. The response counts what moved.

        Example request body (JSON)::

            {"team_id": "other-team-id"}

        Example response (``data`` envelope unwrapped)::

            {"documents": 12, "envelopes": 2, "templates": 3}
        """
        if target_team_id == "":
            raise ValidationError("Use None for a bulk move without a team_id")
        body = build_team_target(target_team_id)
        path = f"{self._team_path(team_id, account_id)}/move"
        if target_team_id == team_id:
            raise ValidationError("target_team_id must name another team")
        return self._call_dict(
            "Failed to move team contents", lambda: self._http.put(path, json=body)
        )

    def add_members(
        self, team_id: str, user_ids: builtins.list[str], account_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /accounts/{account_id}/teams/{team_id}/members`` — add team members.

        Owners only. ``user_ids`` are workspace member IDs. The response holds
        the team and, for each member added, the reach of their credentials:
        whether their API key and each integration's OAuth grant see every
        team. Widen or narrow it with :meth:`set_member_credentials`. A plan
        without Teams answers 403 with code ``PlanRestricted``. Requires
        ``teams:write`` for OAuth applications, which receive an empty
        ``credentials`` list.

        Example request body (JSON)::

            {"user_ids": ["user-id"]}

        Example response (``data`` envelope unwrapped)::

            {"team": {"id": "team-id", "name": "Legal", "visibility": "team",
                      "member_ids": ["user-id"], "created_at": "2026-12-10T12:00:00Z",
                      "updated_at": "2026-12-10T12:05:00Z"},
             "credentials": [{"user_id": "user-id", "api_key": true,
                              "oauth_grants": [{"id": "grant-id", "client": "Example App",
                                                "workspace_wide": false}]}]}
        """
        if (
            not isinstance(user_ids, builtins.list)
            or not user_ids
            or any(not isinstance(uid, str) or not uid.strip() for uid in user_ids)
        ):
            raise ValidationError("user_ids must be a non-empty list of user IDs")
        path = f"{self._team_path(team_id, account_id)}/members"
        return self._call_dict(
            "Failed to add team members",
            lambda: self._http.post(path, json={"user_ids": user_ids}),
        )

    def remove_member(
        self, team_id: str, user_id: str, account_id: str | None = None
    ) -> dict[str, Any]:
        """``DELETE /accounts/{account_id}/teams/{team_id}/members/{user_id}``.

        Owners only. Removes one member and returns the updated team. Requires
        ``teams:write`` for OAuth applications. Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"id": "team-id", "name": "Legal", "visibility": "team",
             "member_ids": [], "created_at": "2026-12-10T12:00:00Z",
             "updated_at": "2026-12-10T12:10:00Z"}
        """
        uid = self._path_id(user_id, "User ID")
        path = f"{self._team_path(team_id, account_id)}/members/{uid}"
        return self._call_dict("Failed to remove team member", lambda: self._http.delete(path))

    def member_credentials(self, user_id: str, account_id: str | None = None) -> dict[str, Any]:
        """``GET /accounts/{account_id}/members/{user_id}/credentials`` — read credential reach.

        Owners only; OAuth applications receive 403 whatever their scopes.
        Reports whether the member's API key in this workspace and each of
        their integrations' active OAuth grants see every team. ``api_key`` is
        false without a key, a grant's ``client`` name may be null, and
        Assinafy's own apps follow their member and are not listed. ``user_id``
        appears only in the :meth:`add_members` response. Request body: none.

        Example response (``data`` envelope unwrapped)::

            {"api_key": false,
             "oauth_grants": [{"id": "grant-id", "client": "Example App",
                               "workspace_wide": false}]}
        """
        path = self._member_credentials_path(user_id, account_id)
        return self._call_dict("Failed to fetch member credentials", lambda: self._http.get(path))

    def set_member_credentials(
        self, user_id: str, payload: dict[str, Any], account_id: str | None = None
    ) -> dict[str, Any]:
        """``PUT /accounts/{account_id}/members/{user_id}/credentials`` — set credential reach.

        Owners only; OAuth applications receive 403 whatever their scopes.
        ``api_key`` and each ``oauth_grants`` entry (grant ID to boolean) take
        ``True`` to see every team or ``False`` to see only what the member
        sees. Widening (``True``) needs the Teams plan feature (403 with code
        ``PlanRestricted`` without it); narrowing never does. An API key keeps
        its reach when rotated; a member who leaves has their apps' grants
        narrowed again. Returns the resulting reach, shaped as in
        :meth:`member_credentials`.

        Example request body (JSON)::

            {"api_key": true, "oauth_grants": {"grant-id": false}}

        Example response (``data`` envelope unwrapped)::

            {"api_key": true,
             "oauth_grants": [{"id": "grant-id", "client": "Example App",
                               "workspace_wide": false}]}
        """
        if not isinstance(payload, dict) or not payload:
            raise ValidationError("Credential reach must be a non-empty mapping")
        unknown = payload.keys() - {"api_key", "oauth_grants"}
        if unknown:
            raise ValidationError(f"Unknown credential fields: {', '.join(sorted(unknown))}")
        if "api_key" in payload and not isinstance(payload["api_key"], bool):
            raise ValidationError("api_key must be boolean")
        grants = payload.get("oauth_grants", {})
        if not isinstance(grants, dict) or any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, bool)
            for key, value in grants.items()
        ):
            raise ValidationError("oauth_grants must map grant IDs to booleans")
        path = self._member_credentials_path(user_id, account_id)
        return self._call_dict(
            "Failed to update member credentials", lambda: self._http.put(path, json=payload)
        )

    def _member_credentials_path(self, user_id: str, account_id: str | None) -> str:
        uid = self._path_id(user_id, "User ID")
        return f"accounts/{self._account_id(account_id)}/members/{uid}/credentials"


def _team_payload(payload: Any, *, require_name: bool) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("Team payload must be a mapping")
    unknown = payload.keys() - {"name", "visibility"}
    if unknown:
        raise ValidationError(f"Unknown team fields: {', '.join(sorted(unknown))}")
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Team name is required")
        if len(name) > 64:
            raise ValidationError("Team name cannot exceed 64 characters")
    elif require_name:
        raise ValidationError("Team name is required")
    visibility = payload.get("visibility")
    if visibility is not None and (
        not isinstance(visibility, str) or visibility not in TEAM_VISIBILITIES
    ):
        raise ValidationError("Team visibility must be 'team' or 'sender'")
    body = clean_params(payload)
    if not body:
        raise ValidationError("At least one team field is required")
    return body
