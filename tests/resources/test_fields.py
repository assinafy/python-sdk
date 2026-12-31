from __future__ import annotations

import pytest

from assinafy.errors import ValidationError
from assinafy.resources.fields import FieldResource
from tests.conftest import make_envelope, make_response


class MockHttp:
    def __init__(self) -> None:
        self.last_url = ""
        self.last_kwargs: dict[str, object] = {}

    def post(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"id": "field-1"}))

    def get(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        data: object = [] if url == "field-types" or url.endswith("/fields") else {"id": "field-1"}
        return make_response(make_envelope(data))

    def put(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"id": "field-1"}))

    def delete(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope([]))


class TestFieldResource:
    def test_create_requires_type_and_name(self) -> None:
        resource = FieldResource(MockHttp(), "acc")

        with pytest.raises(ValidationError):
            resource.create({"type": "text"})

    def test_crud_methods_use_documented_field_endpoints(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        resource.create({"type": "text", "name": "CPF"})
        assert http.last_url == "accounts/acc/fields"

        resource.get("field-1")
        assert http.last_url == "accounts/acc/fields/field-1"

        resource.update("field-1", {"name": "CPF updated"})
        assert http.last_url == "accounts/acc/fields/field-1"

        resource.delete("field-1")
        assert http.last_url == "accounts/acc/fields/field-1"

        resource.list({"include_standard": True})
        assert http.last_url == "accounts/acc/fields"
        assert http.last_kwargs["params"] == {"include_standard": True}

    def test_create_and_update_reject_undocumented_or_invalid_attributes(self) -> None:
        resource = FieldResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="mapping"):
            resource.create([])  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="Unknown field attributes"):
            resource.create({"type": "text", "name": "CPF", "is_visible": False})
        with pytest.raises(ValidationError, match="is_required must be boolean"):
            resource.create({"type": "text", "name": "CPF", "is_required": 1})
        with pytest.raises(ValidationError, match="Unknown field attributes"):
            resource.update("field-1", {"is_read_only": True})
        with pytest.raises(ValidationError, match="is_active must be boolean"):
            resource.update("field-1", {"is_active": 1})
        with pytest.raises(ValidationError, match="regex"):
            resource.update("field-1", {"regex": 1})

    def test_choice_create_and_partial_updates(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")
        payload = {
            "type": "choice",
            "name": "Billing",
            "choices": ["Mês", "Ano"],
            "display": "radio",
            "is_active": False,
            "is_required": False,
        }
        resource.create(payload)
        assert http.last_kwargs["json"] == payload
        for changes in (
            {"display": None},
            {"type": "choice", "display": "menu"},
            {"choices": ["A", "B"]},
            {"type": "checkbox", "is_required": True},
        ):
            resource.update("field-1", changes)
            assert http.last_kwargs["json"] == changes

    @pytest.mark.parametrize(
        "choices",
        [
            "AB",
            [],
            ["A"],
            ["A", "A"],
            ["A", []],
            ["A", "&#65;"],
            ["A", ""],
            ["A", "B "],
            ["A", "B\nC"],
            ["A", "B\x7fC"],
            ["A", "B<C"],
            ["A", "B>C"],
            ["A", "&amp;"],
            ["A", "&#x41;"],
            ["A", "東京"],
            ["A", "B" * 101],
            [str(i) for i in range(21)],
        ],
    )
    def test_invalid_choices_fail_before_io(self, choices: object) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")
        with pytest.raises(ValidationError, match="choices"):
            resource.create({"name": "Plan", "type": "choice", "choices": choices})
        with pytest.raises(ValidationError, match="choices"):
            resource.update("field-1", {"choices": choices})
        assert http.last_url == ""

    def test_choice_limits_and_defaults(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")
        choices = ["€" * 100, "A & B", "R&copycat", "&unknown;", *(str(i) for i in range(16))]
        resource.create({"name": "Plan", "type": "choice", "choices": choices})
        assert http.last_kwargs["json"] == {"name": "Plan", "type": "choice", "choices": choices}
        with pytest.raises(ValidationError, match="choices"):
            resource.create({"name": "Plan", "type": "choice"})
        with pytest.raises(ValidationError, match="display"):
            resource.update("field-1", {"display": "buttons"})
        with pytest.raises(ValidationError, match="is_active"):
            resource.create({"name": "Plan", "type": "text", "is_active": 1})

    @pytest.mark.parametrize("changes", [{"display": "list"}, {"type": " "}, {"is_required": 0}])
    def test_invalid_field_edits(self, changes: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            FieldResource(MockHttp(), "acc").update("f", changes)

    def test_update_preserves_explicit_none_to_clear_regex(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        resource.update("field-1", {"name": "CPF", "regex": None})

        assert http.last_kwargs["json"] == {"name": "CPF", "regex": None}

    def test_update_requires_at_least_one_field(self) -> None:
        resource = FieldResource(MockHttp(), "acc")

        with pytest.raises(ValidationError):
            resource.update("field-1", {})

    def test_validate_uses_hyphenated_signer_access_code_param(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        resource.validate("field-1", "123", signer_access_code="code")

        assert http.last_url == "accounts/acc/fields/field-1/validate"
        assert http.last_kwargs["params"] == {"signer-access-code": "code"}
        assert http.last_kwargs["json"] == {"value": "123"}

    @pytest.mark.parametrize("workspace", [False, True])
    def test_validate_preserves_explicit_null(self, workspace: bool) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")
        if workspace:
            resource.validate_as_workspace("field-1", None)
        else:
            resource.validate("field-1", None, "code")
        assert http.last_kwargs["json"] == {"value": None}
        assert http.last_kwargs["params"] == ({} if workspace else {"signer-access-code": "code"})

    def test_validate_multiple_posts_documented_endpoint(self) -> None:
        class ListHttp(MockHttp):
            def post(self, url: str, **kwargs: object) -> object:
                self.last_url = url
                self.last_kwargs = dict(kwargs)
                return make_response(make_envelope([{"field_id": "field-1", "success": True}]))

        http = ListHttp()
        resource = FieldResource(http, "acc")

        result = resource.validate_multiple([{"field_id": "field-1", "value": "hi"}], "code")

        assert http.last_url == "accounts/acc/fields/validate-multiple"
        assert http.last_kwargs["params"] == {"signer-access-code": "code"}
        assert http.last_kwargs["json"] == [{"field_id": "field-1", "value": "hi"}]
        assert result == [{"field_id": "field-1", "success": True}]

        resource.validate_multiple_as_workspace([{"field_id": "field-1", "value": "hi"}])
        assert http.last_kwargs["params"] == {}

    def test_validate_as_workspace_sends_no_access_code(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        resource.validate_as_workspace("field-1", "123", account_id="other")

        assert http.last_url == "accounts/other/fields/field-1/validate"
        assert http.last_kwargs["params"] == {}
        assert http.last_kwargs["json"] == {"value": "123"}

    @pytest.mark.parametrize("code", [None, "", "   "])
    def test_signer_validation_rejects_a_missing_or_blank_code(self, code: str | None) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        with pytest.raises(ValidationError, match="Signer access code"):
            resource.validate("field-1", "123", code)
        with pytest.raises(ValidationError, match="Signer access code"):
            resource.validate_multiple([{"field_id": "field-1", "value": "x"}], code)
        assert http.last_url == ""

    def test_validate_multiple_checks_each_item(self) -> None:
        resource = FieldResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="must be a list"):
            resource.validate_multiple("field-1", "code")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="field_id and value"):
            resource.validate_multiple_as_workspace([{"field_id": "field-1"}])

    def test_validate_multiple_forwards_an_empty_list(self) -> None:
        class ListHttp(MockHttp):
            def post(self, url: str, **kwargs: object) -> object:
                super().post(url, **kwargs)
                return make_response(make_envelope([]))

        http = ListHttp()
        assert FieldResource(http, "acc").validate_multiple_as_workspace([]) == []
        assert http.last_kwargs["json"] == []

    @pytest.mark.parametrize("field_type", ["signature", "initial", "signatureDate"])
    def test_create_refuses_built_in_types(self, field_type: str) -> None:
        with pytest.raises(ValidationError, match="cannot be created"):
            FieldResource(MockHttp(), "acc").create({"type": field_type, "name": "x"})

    def test_list_types_hits_global_endpoint(self) -> None:
        http = MockHttp()
        resource = FieldResource(http, "acc")

        resource.list_types()

        assert http.last_url == "field-types"


def test_create_and_update_omit_none_except_update_regex() -> None:
    http = MockHttp()
    resource = FieldResource(http, "acc")
    resource.create({"type": "text", "name": "CPF", "regex": None, "is_required": None})
    assert http.last_kwargs["json"] == {"type": "text", "name": "CPF"}
    resource.update("field-1", {"name": None, "is_active": False, "regex": None})
    assert http.last_kwargs["json"] == {"is_active": False, "regex": None}
    with pytest.raises(ValidationError, match="Unknown field attributes"):
        resource.create({"type": "text", "name": "x", "nmae": None})
    with pytest.raises(ValidationError, match="Unknown field attributes"):
        resource.update("field-1", {"is_active": True, "nmae": None})


@pytest.mark.parametrize("key", ["name", "regex"])
def test_name_and_regex_are_limited_to_255_characters(key: str) -> None:
    http = MockHttp()
    resource = FieldResource(http, "acc")
    base = {"type": "text", "name": "CPF"}

    with pytest.raises(ValidationError, match=f"{key} must be 255 characters or fewer"):
        resource.create({**base, key: "x" * 256})
    with pytest.raises(ValidationError, match=f"{key} must be 255 characters or fewer"):
        resource.update("field-1", {key: "x" * 256})
    assert http.last_url == ""

    resource.update("field-1", {key: "x" * 255})
    assert http.last_kwargs["json"] == {key: "x" * 255}
