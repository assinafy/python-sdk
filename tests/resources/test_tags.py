from __future__ import annotations

import pytest

from assinafy.errors import ValidationError
from assinafy.resources.tags import TagResource
from tests.conftest import make_envelope, make_response


class MockHttp:
    def __init__(self) -> None:
        self.last_url = ""
        self.last_kwargs: dict[str, object] = {}

    def get(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope([]))

    def post(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"id": "tag-1"}))

    def put(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"id": "tag-1"}))

    def delete(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"deleted": True}))


class TestTagResource:
    def test_list_uses_workspace_tag_endpoint_and_search_param(self) -> None:
        http = MockHttp()
        resource = TagResource(http, "acc")

        result = resource.list({"search": "contract", "per_page": 5})

        assert http.last_url == "accounts/acc/tags"
        assert http.last_kwargs["params"] == {"search": "contract", "per-page": 5}
        assert result == {"data": []}

    def test_create_posts_documented_body(self) -> None:
        http = MockHttp()
        resource = TagResource(http, "acc")

        resource.create({"name": "Contracts", "color": "#ff8800"})

        assert http.last_url == "accounts/acc/tags"
        assert http.last_kwargs["json"] == {"name": "Contracts", "color": "#ff8800"}

    def test_update_preserves_null_color_to_clear_server_side(self) -> None:
        http = MockHttp()
        resource = TagResource(http, "acc")

        resource.update("tag-1", {"color": None})

        assert http.last_url == "accounts/acc/tags/tag-1"
        assert http.last_kwargs["json"] == {"color": None}

    def test_delete_sends_force_only_when_true(self) -> None:
        http = MockHttp()
        resource = TagResource(http, "acc")

        resource.delete("tag-1")
        assert http.last_kwargs["params"] == {}

        resource.delete("tag-1", force=True)
        assert http.last_url == "accounts/acc/tags/tag-1"
        assert http.last_kwargs["params"] == {"force": True}

        resource.delete("tag-1", "other-acc", force=True)
        assert http.last_url == "accounts/other-acc/tags/tag-1"

        resource.delete("tag-1", True)  # pre-1.6 positional-force compatibility
        assert http.last_kwargs["params"] == {"force": True}

        with pytest.raises(ValidationError, match="force must be boolean"):
            resource.delete("tag-1", force="acc-2")  # type: ignore[arg-type]

    def test_create_requires_name(self) -> None:
        resource = TagResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="Tag name"):
            resource.create({"color": "ff8800"})

    @pytest.mark.parametrize("changes", [[], {}, {"name": None}])
    def test_rejects_invalid_or_empty_tag_updates(self, changes: object) -> None:
        with pytest.raises(ValidationError):
            TagResource(MockHttp(), "acc").update("tag", changes)

    def test_rejects_invalid_color(self) -> None:
        resource = TagResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="Tag color"):
            resource.create({"name": "Contracts", "color": "orange"})

    def test_rejects_unknown_fields(self) -> None:
        resource = TagResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="Unknown tag fields"):
            resource.create({"name": "Contracts", "hidden": True})

    def test_rejects_name_over_documented_limit(self) -> None:
        with pytest.raises(ValidationError, match="64"):
            TagResource(MockHttp(), "acc").create({"name": "x" * 65})


def test_name_limit_applies_after_whitespace_is_collapsed() -> None:
    http = MockHttp()
    name = "  " + "x" * 64 + "  "
    TagResource(http, "acc").create({"name": name})
    assert http.last_kwargs["json"] == {"name": name}


def test_update_omits_a_none_name() -> None:
    class MockHttp:
        def put(self, url: str, **kwargs: object) -> object:
            self.json = kwargs["json"]
            return make_response(make_envelope({"id": "tag-1"}))

    http = MockHttp()
    TagResource(http, "acc").update("tag-1", {"name": None, "color": "ff0000"})  # type: ignore[arg-type]
    assert http.json == {"color": "ff0000"}


def test_workspace_and_document_tags_expand_usage_without_changing_bodies() -> None:
    from tests.conftest import recording_client

    seen = []
    counts = ["in_use", "documents_count", "templates_count", "default_for_templates_count"]
    query = ",".join(counts)
    tag = {"id": "t", "in_use": True, "documents_count": 1}
    with recording_client(tag, seen) as client:
        assert client.tags.create({"name": "A"}, expand=counts) == tag
        assert client.tags.update("t", {"color": None}, expand=query) == tag
    with recording_client([tag], seen) as client:
        assert client.tags.list({"expand": counts})["data"] == [tag]
        assert client.documents.list_tags("d", expand=query) == [tag]
        assert client.documents.append_tags("d", ["t"], expand=counts) == [tag]
        assert client.documents.replace_tags("d", ["t"], expand=query) == [tag]
        with pytest.raises(ValidationError, match="expand"):
            client.documents.replace_tags("d", [], expand="unknown")
    assert len(seen) == 6
    assert all(request.url.params["expand"] == query for request in seen)
    assert all(b"expand" not in request.content for request in seen)
