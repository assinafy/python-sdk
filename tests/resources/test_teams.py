from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from assinafy import ValidationError
from tests.conftest import recording_client

TEAM = {
    "id": "team-1",
    "name": "Legal",
    "visibility": "team",
    "member_ids": [],
    "created_at": "2026-12-10T12:00:00Z",
    "updated_at": "2026-12-10T12:00:00Z",
}


def _body(request: httpx.Request) -> Any:
    return json.loads(request.content)


def test_list_returns_the_bare_array() -> None:
    seen: list[httpx.Request] = []
    with recording_client([TEAM], seen) as client:
        assert client.teams.list() == [TEAM]
    assert (seen[0].method, seen[0].url.path) == ("GET", "/v1/accounts/acc/teams")


def test_create_and_update_send_only_the_given_fields() -> None:
    seen: list[httpx.Request] = []
    with recording_client(TEAM, seen) as client:
        client.teams.create({"name": "Legal", "visibility": "sender"})
        client.teams.update("team-1", {"visibility": "team"}, account_id="other")
    assert (seen[0].method, seen[0].url.path) == ("POST", "/v1/accounts/acc/teams")
    assert _body(seen[0]) == {"name": "Legal", "visibility": "sender"}
    assert (seen[1].method, seen[1].url.path) == ("PUT", "/v1/accounts/other/teams/team-1")
    assert _body(seen[1]) == {"visibility": "team"}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"visibility": "team"},
        {"name": " "},
        {"name": "x" * 65},
        {"name": "Legal", "visibility": "everyone"},
        {"name": "Legal", "color": "red"},
        "Legal",
    ],
)
def test_create_validates_before_sending(payload: Any) -> None:
    seen: list[httpx.Request] = []
    with recording_client(TEAM, seen) as client, pytest.raises(ValidationError):
        client.teams.create(payload)
    assert seen == []


def test_update_requires_a_field() -> None:
    with recording_client(TEAM, []) as client, pytest.raises(ValidationError, match="At least one"):
        client.teams.update("team-1", {})


@pytest.mark.parametrize(
    ("move_to", "query"),
    [(None, ""), ("team-2", "team_id=team-2"), ("", "team_id=")],
)
def test_delete_sends_the_optional_destination_query(move_to: str | None, query: str) -> None:
    seen: list[httpx.Request] = []
    with recording_client({"deleted": True}, seen) as client:
        assert client.teams.delete("team-1", move_to_team_id=move_to) == {"deleted": True}
    assert (seen[0].method, seen[0].url.path) == ("DELETE", "/v1/accounts/acc/teams/team-1")
    assert seen[0].url.query.decode() == query


@pytest.mark.parametrize("move_to", [" ", 1])
def test_delete_rejects_an_invalid_destination(move_to: Any) -> None:
    with (
        recording_client({}, []) as client,
        pytest.raises(ValidationError, match="move_to_team_id"),
    ):
        client.teams.delete("team-1", move_to_team_id=move_to)


@pytest.mark.parametrize(("target", "body"), [("team-2", "team-2"), (None, None)])
def test_move_contents_sends_team_id_or_null(target: str | None, body: str | None) -> None:
    seen: list[httpx.Request] = []
    with recording_client({"documents": 2, "envelopes": 1}, seen) as client:
        assert client.teams.move_contents("team-1", target) == {"documents": 2, "envelopes": 1}
    assert (seen[0].method, seen[0].url.path) == ("PUT", "/v1/accounts/acc/teams/team-1/move")
    assert _body(seen[0]) == {"team_id": body}


@pytest.mark.parametrize("target", ["", " ", 3])
def test_move_contents_refuses_an_empty_team_id(target: Any) -> None:
    with recording_client({}, []) as client, pytest.raises(ValidationError, match="team_id"):
        client.teams.move_contents("team-1", target)


def test_members_are_added_and_removed() -> None:
    seen: list[httpx.Request] = []
    with recording_client({"team": TEAM, "credentials": []}, seen) as client:
        client.teams.add_members("team-1", ["user-1", "user-2"])
    with recording_client(TEAM, seen) as client:
        client.teams.remove_member("team-1", "user-1")
    assert (seen[0].method, seen[0].url.path) == ("POST", "/v1/accounts/acc/teams/team-1/members")
    assert _body(seen[0]) == {"user_ids": ["user-1", "user-2"]}
    assert (seen[1].method, seen[1].url.path) == (
        "DELETE",
        "/v1/accounts/acc/teams/team-1/members/user-1",
    )


@pytest.mark.parametrize("user_ids", [[], [""], ["ok", 2], "user-1"])
def test_add_members_validates_user_ids(user_ids: Any) -> None:
    with recording_client({}, []) as client, pytest.raises(ValidationError, match="user_ids"):
        client.teams.add_members("team-1", user_ids)


def test_member_credentials_read_and_write() -> None:
    seen: list[httpx.Request] = []
    reach = {"user_id": "user-1", "api_key": True, "oauth_grants": []}
    with recording_client(reach, seen) as client:
        assert client.teams.member_credentials("user-1") == reach
        client.teams.set_member_credentials(
            "user-1", {"api_key": True, "oauth_grants": {"grant-1": False}}
        )
    path = "/v1/accounts/acc/members/user-1/credentials"
    assert (seen[0].method, seen[0].url.path) == ("GET", path)
    assert (seen[1].method, seen[1].url.path) == ("PUT", path)
    assert _body(seen[1]) == {"api_key": True, "oauth_grants": {"grant-1": False}}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"api_key": "yes"},
        {"oauth_grants": ["grant-1"]},
        {"oauth_grants": {"grant-1": 1}},
        {"oauth_grants": {"": True}},
        {"scope": "all"},
    ],
)
def test_set_member_credentials_validates_before_sending(payload: Any) -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client, pytest.raises(ValidationError):
        client.teams.set_member_credentials("user-1", payload)
    assert seen == []


@pytest.mark.parametrize("team_id", ["../x", "a/b"])
def test_team_ids_are_path_safe(team_id: str) -> None:
    with recording_client({}, []) as client, pytest.raises(ValidationError, match="Team ID"):
        client.teams.update(team_id, {"name": "Legal"})


@pytest.mark.parametrize(
    "call",
    [
        lambda teams: teams.delete(None),
        lambda teams: teams.move_contents(None, "team-2"),
        lambda teams: teams.add_members(None, ["user-1"]),
        lambda teams: teams.delete("team-1", move_to_team_id="team-1"),
        lambda teams: teams.move_contents("team-1", "team-1"),
        lambda teams: teams.create({"name": "Legal", "visibility": []}),
    ],
)
def test_item_operations_need_a_team_id_and_another_destination(call: Any) -> None:
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client, pytest.raises(ValidationError):
        call(client.teams)
    assert seen == []


@pytest.mark.parametrize("target", ["team", "", None])
def test_template_team_placement(target: str | None) -> None:
    seen: list[httpx.Request] = []
    template = {"id": "tpl", "team_id": target or None}
    with recording_client(template, seen) as client:
        assert client.templates.move_to_team("tpl", target, "other") == template
        with pytest.raises(ValidationError):
            client.templates.move_to_team("tpl/other", target)
        with pytest.raises(ValidationError):
            client.templates.move_to_team("tpl", " ")
    assert len(seen) == 1
    assert seen[0].method == "PUT"
    assert seen[0].url.path == "/v1/accounts/other/templates/tpl/team"
    assert _body(seen[0]) == {"team_id": target}
