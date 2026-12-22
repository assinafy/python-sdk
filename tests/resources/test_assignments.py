from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from assinafy.errors import ValidationError
from assinafy.resources.assignments import AssignmentResource, build_assignment_payload
from tests.conftest import make_envelope, make_response, recording_client

COLLECT_ENTRIES: list[dict[str, Any]] = [
    {
        "page_id": "page-1",
        "fields": [
            {
                "signer_id": "signer-1",
                "field_id": "f",
                "display_settings": {
                    "left": 1,
                    "top": 1,
                    "width": 10,
                    "height": 10,
                    "fontSize": 12,
                },
            }
        ],
    }
]


class TestBuildAssignmentPayload:
    def test_normalises_string_signer_ids_into_id_objects(self) -> None:
        body = build_assignment_payload({"signers": ["a", "b"]})
        assert body == {"method": "virtual", "signers": [{"id": "a"}, {"id": "b"}]}

    def test_accepts_legacy_signer_ids_payload(self) -> None:
        assert build_assignment_payload({"signer_ids": ["a"]}) == {
            "method": "virtual",
            "signers": [{"id": "a"}],
        }

    def test_accepts_objects_with_id_or_signer_id(self) -> None:
        body = build_assignment_payload({"signers": [{"id": "a"}, {"signer_id": "b"}]})
        assert body["signers"] == [{"id": "a"}, {"id": "b"}]

    def test_forwards_step_for_sequential_signing(self) -> None:
        body = build_assignment_payload(
            {
                "signers": [
                    {"id": "a", "step": 1},
                    {"id": "b", "verification_method": "Email", "step": 2},
                ]
            }
        )
        assert body["signers"] == [
            {"id": "a", "step": 1},
            {"id": "b", "verification_method": "Email", "step": 2},
        ]

    @pytest.mark.parametrize(
        "signers",
        [
            [{"id": "a", "step": 1}, {"id": "b"}],
            [{"id": "a", "step": 1}, {"id": "b", "step": 3}],
            [
                {"id": "a", "step": 1, "verification_method": "DigitalCertificate"},
                {"id": "b", "step": 1},
            ],
        ],
    )
    def test_rejects_invalid_signing_order(self, signers: list[dict[str, object]]) -> None:
        with pytest.raises(ValidationError, match="step"):
            build_assignment_payload({"signers": signers})  # type: ignore[arg-type]

    def test_omits_step_when_not_provided(self) -> None:
        body = build_assignment_payload({"signers": [{"id": "a"}]})
        assert body["signers"] == [{"id": "a"}]
        assert "step" not in body["signers"][0]

    def test_allows_estimation_payloads_without_signer_ids(self) -> None:
        body = build_assignment_payload(
            {"signers": [{"verification_method": "Whatsapp"}, {}]},
            allow_signers_without_id=True,
        )
        assert body == {
            "method": "virtual",
            "signers": [{"verification_method": "Whatsapp"}, {}],
        }

    def test_includes_optional_fields_when_provided(self) -> None:
        body = build_assignment_payload(
            {
                "signers": ["a"],
                "message": "hi",
                "expires_at": "2024-12-31T23:59:59Z",
                "copy_receiver_ids": ["c"],
                "reminder": "weekly",
            }
        )
        assert body["message"] == "hi"
        assert body["expires_at"] == "2024-12-31T23:59:59Z"
        assert body["copy_receiver_ids"] == ["c"]
        assert body["reminder"] == "weekly"

    def test_legacy_copy_receivers_key_is_sent_as_copy_receiver_ids(self) -> None:
        body = build_assignment_payload({"signers": ["a"], "copy_receivers": ["c"]})
        assert body["copy_receiver_ids"] == ["c"]
        assert "copy_receivers" not in body

    def test_rejects_both_copy_receiver_keys(self) -> None:
        with pytest.raises(ValidationError, match="not both"):
            build_assignment_payload(
                {"signers": ["a"], "copy_receivers": ["c"], "copy_receiver_ids": ["c"]}
            )

    @pytest.mark.parametrize("reminder", ["hourly", "", True])
    def test_rejects_unknown_reminder(self, reminder: object) -> None:
        with pytest.raises(ValidationError, match="reminder"):
            build_assignment_payload({"signers": ["a"], "reminder": reminder})

    def test_omits_null_reminder(self) -> None:
        assert "reminder" not in build_assignment_payload({"signers": ["a"], "reminder": None})

    def test_omits_missing_optional_fields(self) -> None:
        body = build_assignment_payload({"signers": ["a"]})
        assert "message" not in body
        assert "expires_at" not in body

    def test_throws_on_empty_signers_array(self) -> None:
        with pytest.raises(ValidationError):
            build_assignment_payload({"signers": []})

    def test_throws_on_invalid_signer_reference(self) -> None:
        with pytest.raises(ValidationError):
            build_assignment_payload({"signers": [{}]})

    @pytest.mark.parametrize(
        "payload",
        [
            {"signers": ["a"], "signer_ids": ["b"]},
            {"signers": [{"id": "a", "signer_id": "b"}]},
        ],
    )
    def test_rejects_ambiguous_signer_aliases(self, payload: dict[str, object]) -> None:
        with pytest.raises(ValidationError, match="not both"):
            build_assignment_payload(payload)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "expires_at",
        ["2030-02-30", "not-a-date", "2030-02-30T00:00:00Z", True],
    )
    def test_rejects_invalid_expiration(self, expires_at: object) -> None:
        with pytest.raises(ValidationError, match="expires_at"):
            build_assignment_payload(  # type: ignore[arg-type]
                {"signers": ["a"], "expires_at": expires_at}
            )

    def test_collect_assignment_may_leave_signers_to_field_owners(self) -> None:
        body = build_assignment_payload({"method": "collect", "entries": COLLECT_ENTRIES})
        assert "signers" not in body
        with pytest.raises(ValidationError, match="entry"):
            build_assignment_payload({"method": "collect", "signers": ["signer-1"]})

    def test_collect_requires_at_least_one_field(self) -> None:
        with pytest.raises(ValidationError, match="at least one field"):
            build_assignment_payload(
                {"method": "collect", "entries": [{"page_id": "page-1", "fields": []}]}
            )

    @pytest.mark.parametrize("signers", [False, {}, ""])
    def test_collect_signers_must_be_a_list_when_given(self, signers: object) -> None:
        with pytest.raises(ValidationError, match="signers must be a list"):
            build_assignment_payload(
                {"method": "collect", "signers": signers, "entries": COLLECT_ENTRIES}
            )

    def test_collect_steps_may_leave_field_owners_to_inference(self) -> None:
        second = {**COLLECT_ENTRIES[0]["fields"][0], "signer_id": "signer-2"}
        entries = [{"page_id": "page-1", "fields": [COLLECT_ENTRIES[0]["fields"][0], second]}]
        body = build_assignment_payload(
            {"method": "collect", "signers": [{"id": "signer-1", "step": 1}], "entries": entries}
        )
        assert body["signers"] == [{"id": "signer-1", "step": 1}]

    def test_collect_membership_compares_exact_ids(self) -> None:
        with pytest.raises(ValidationError, match="must own a field"):
            build_assignment_payload(
                {"method": "collect", "signers": ["SIGNER-1"], "entries": COLLECT_ENTRIES}
            )


class TestAssignmentResource:
    def test_create_posts_to_correct_url_with_normalised_body(self) -> None:
        captured_url: list[str] = []
        captured_body: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                captured_body.append(kwargs.get("json"))
                return make_response(make_envelope({"id": "assignment-1"}))

        resource = AssignmentResource(MockHttp(), "acc")
        result = resource.create("doc-1", {"signers": ["s1", "s2"]})

        assert captured_url[0] == "documents/doc-1/assignments"
        assert captured_body[0] == {
            "method": "virtual",
            "signers": [{"id": "s1"}, {"id": "s2"}],
        }
        assert result["id"] == "assignment-1"

    def test_create_collect_without_signers_omits_the_key(self) -> None:
        sent: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                sent.append(kwargs["json"])
                return make_response(make_envelope({"id": "assignment-1"}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.create("doc-1", {"method": "collect", "entries": COLLECT_ENTRIES})
        assert sent == [{"method": "collect", "entries": COLLECT_ENTRIES}]

    def test_create_virtual_requires_signers(self) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="signer"):
            resource.create("doc-1", {"method": "virtual", "signers": []})

    def test_list_adds_default_account_context(self) -> None:
        captured_url: list[str] = []
        captured_params: list[object] = []

        class MockHttp:
            def get(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                captured_params.append(kwargs.get("params"))
                return make_response(make_envelope([{"id": "assignment-1"}]))

        resource = AssignmentResource(MockHttp(), "acc")
        result = resource.list({"per_page": 5})

        assert captured_url[0] == "assignments"
        assert captured_params[0] == {"per-page": 5, "accountId": "acc"}
        assert result["data"] == [{"id": "assignment-1"}]

    def test_list_allows_account_id_override(self) -> None:
        captured_params: list[object] = []

        class MockHttp:
            def get(self, url: str, **kwargs: object) -> object:
                captured_params.append(kwargs.get("params"))
                return make_response(make_envelope([]))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.list(account_id="other-acc")

        assert captured_params[0] == {"accountId": "other-acc"}

    def test_list_works_without_an_sdk_account_id(self) -> None:
        captured_params: list[object] = []

        class MockHttp:
            def get(self, url: str, **kwargs: object) -> object:
                captured_params.append(kwargs.get("params"))
                return make_response(make_envelope([]))

        AssignmentResource(MockHttp()).list({"per_page": 5})
        assert captured_params[0] == {"per-page": 5}

    def test_list_rejects_non_mapping_params(self) -> None:
        with pytest.raises(ValidationError, match="mapping"):
            AssignmentResource(object()).list("bad")  # type: ignore[arg-type]

    def test_resend_notification_requires_all_three_ids(self) -> None:
        class MockHttp:
            def put(self, url: str, **kwargs: object) -> object:
                return make_response(make_envelope({}))

        resource = AssignmentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError):
            resource.resend_notification("", "a", "s")
        with pytest.raises(ValidationError):
            resource.resend_notification("d", "", "s")
        with pytest.raises(ValidationError):
            resource.resend_notification("d", "a", "")

    def test_resend_notification_uses_documented_endpoint(self) -> None:
        captured_url: list[str] = []

        class MockHttp:
            def put(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                return make_response(make_envelope({}))

        AssignmentResource(MockHttp(), "acc").resend_notification("doc", "assignment", "signer")
        assert captured_url[0] == "documents/doc/assignments/assignment/signers/signer/resend"

    def test_estimate_cost_posts_to_documented_endpoint(self) -> None:
        captured_url: list[str] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                return make_response(make_envelope({"total_credits": 0.45}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.estimate_cost("doc-1", {"signers": [{"verification_method": "Whatsapp"}]})

        assert captured_url[0] == "documents/doc-1/assignments/estimate-cost"

    def test_estimate_cost_accepts_signer_descriptors_without_ids(self) -> None:
        captured_body: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_body.append(kwargs.get("json"))
                return make_response(make_envelope({"total_credits": 0.45}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.estimate_cost("doc-1", {"signers": [{"verification_method": "Whatsapp"}]})

        assert captured_body[0] == {
            "method": "virtual",
            "signers": [{"verification_method": "Whatsapp"}],
        }

    def test_estimate_cost_preserves_ids(self) -> None:
        captured_body: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_body.append(kwargs.get("json"))
                return make_response(make_envelope({}))

        AssignmentResource(MockHttp(), "acc").estimate_cost(
            "doc", {"signers": [{"id": "signer-1"}]}
        )
        assert captured_body[0] == {"method": "virtual", "signers": [{"id": "signer-1"}]}

    @pytest.mark.parametrize("operation", ["create", "estimate_cost"])
    def test_collect_rejects_digital_certificate_with_stable_code(self, operation: str) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        payload = {
            "method": "collect",
            "signers": [{"id": "signer-1", "verification_method": "DigitalCertificate"}],
            "entries": [{"page_id": "page-1", "fields": []}],
        }

        with pytest.raises(ValidationError, match="virtual") as exc_info:
            getattr(resource, operation)("doc", payload)

        assert exc_info.value.errors == {"code": "digital_certificate_requires_virtual_method"}

    @pytest.mark.parametrize("payload", [{}, {"method": "virtual"}, {"method": "collect"}])
    def test_estimate_cost_requires_at_least_one_signer(self, payload: dict[str, object]) -> None:
        # The API refuses a signer-less estimate in either mode; fail locally instead.
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="At least one signer"):
            resource.estimate_cost("doc", payload)  # type: ignore[arg-type]

    def test_estimate_cost_preserves_assignment_signer_keys(self) -> None:
        sent: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                sent.append(kwargs["json"])
                return make_response(make_envelope({"total": 0}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.estimate_cost(
            "doc",
            {"signers": [{"id": "s", "step": 1, "embedded": True, "verification_method": "Email"}]},
        )
        assert sent == [
            {
                "method": "virtual",
                "signers": [
                    {"id": "s", "step": 1, "embedded": True, "verification_method": "Email"}
                ],
            }
        ]

    @pytest.mark.parametrize(
        "payload",
        [
            {"message": "not supported for estimates"},
            {"expires_at": "2030-01-01T00:00:00Z"},
            {"copy_receivers": ["signer-1"]},
            {"reminder": "daily"},
        ],
    )
    def test_estimate_cost_rejects_create_only_fields(self, payload: dict[str, object]) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        body = {"signers": [{"verification_method": "Email"}], **payload}
        with pytest.raises(ValidationError, match=f"estimate fields: {next(iter(payload))}"):
            resource.estimate_cost("doc", body)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "payload",
        [
            {"method": "paper", "signers": ["s"]},
            {"signers": ["s"], "message": 1},
            {"signers": [1]},
            {"signers": [{"id": "s", "step": True}]},
            {"signers": [{"id": "s", "notification_method": "Email"}]},
            {"signers": "s"},
            {"signers": [{"id": "s", "verification_method": "SMS"}]},
            {"signers": [{"id": "s", "notification_methods": ["SMS"]}]},
            {"method": "collect", "entries": "entry"},
        ],
    )
    def test_assignment_payload_rejects_invalid_contract_values(
        self, payload: dict[str, object]
    ) -> None:
        with pytest.raises(ValidationError):
            build_assignment_payload(payload)  # type: ignore[arg-type]

    def test_assignment_inputs_are_unambiguous_before_io(self) -> None:
        with recording_client({}, []) as client:
            for submit in (client.assignments.create, client.assignments.estimate_cost):
                with pytest.raises(ValidationError, match="mapping"):
                    submit("doc", [])
            with pytest.raises(ValidationError, match="account_id"):
                client.assignments.list({"accountId": "other"})

    def test_get_for_signer_maps_signer_access_code_query_param(self) -> None:
        captured_url: list[str] = []
        captured_params: list[object] = []

        class MockHttp:
            def get(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                captured_params.append(kwargs.get("params"))
                return make_response(make_envelope({"id": "doc-1"}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.get_for_signer("code", has_accepted_terms=True)

        assert captured_url[0] == "sign"
        assert captured_params[0] == {
            "signer-access-code": "code",
            "has_accepted_terms": True,
        }

        with pytest.raises(ValidationError, match="boolean"):
            resource.get_for_signer("code", has_accepted_terms=1)  # type: ignore[arg-type]

    def test_sign_and_decline_use_signer_assignment_endpoints(self) -> None:
        captured_calls: list[tuple[str, object, object]] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_calls.append((url, kwargs.get("params"), kwargs.get("json")))
                return make_response(make_envelope({"ok": True}))

            def put(self, url: str, **kwargs: object) -> object:
                captured_calls.append((url, kwargs.get("params"), kwargs.get("json")))
                return make_response(make_envelope([]))

        resource = AssignmentResource(MockHttp(), "acc")
        entry = {
            "itemId": "item-1",
            "fieldId": "field-1",
            "pageId": "page-1",
            "value": "John Doe",
        }
        resource.sign("doc-1", "assignment-1", [entry], "code")
        resource.decline("doc-1", "assignment-1", "No", "code")

        assert captured_calls[0] == (
            "documents/doc-1/assignments/assignment-1",
            {"signer-access-code": "code"},
            [entry],
        )
        assert captured_calls[1] == (
            "documents/doc-1/assignments/assignment-1/reject",
            {"signer-access-code": "code"},
            {"decline_reason": "No"},
        )

    def test_collect_preserves_json_types_and_omitted_values(self) -> None:
        seen: list[httpx.Request] = []
        values = ["", "Annual", False, True, 0, 1.25, None]
        entries = [
            {"itemId": str(i), "fieldId": f"field-{i}", "pageId": "page", "value": value}
            for i, value in enumerate(values)
        ]
        entries.append({"itemId": "optional", "fieldId": "optional", "pageId": "page"})
        with recording_client({"id": "assignment"}, seen) as client:
            client.assignments.sign("doc", "assignment", entries, "code")
        assert json.dumps(json.loads(seen[0].content)) == json.dumps(entries)
        assert "X-Api-Key" not in seen[0].headers
        assert seen[0].url.params["signer-access-code"] == "code"

    @pytest.mark.parametrize(
        "bad",
        [
            {"value": []},
            {"value": {}},
            {"value": float("inf")},
            {"value": float("nan")},
            {"other": True},
            {"itemId": " "},
        ],
    )
    def test_sign_rejects_invalid_item(self, bad: dict[str, Any]) -> None:
        entry = {"itemId": "item", "fieldId": "field", "pageId": "page", **bad}
        with recording_client({}, []) as client, pytest.raises(ValidationError, match="entry"):
            client.assignments.sign("doc", "assignment", [entry], "code")

    def test_sign_sends_empty_array_for_virtual_assignment(self) -> None:
        captured_body: list[object] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_body.append(kwargs.get("json"))
                return make_response(make_envelope({}))

        AssignmentResource(MockHttp(), "acc").sign("doc", "assignment", [], "code")
        assert captured_body == [[]]

    def test_sign_rejects_incomplete_entries(self) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="entry"):
            resource.sign("doc", "assignment", [{"itemId": "item"}], "code")

    def test_whatsapp_notifications_uses_documented_endpoint(self) -> None:
        captured_url: list[str] = []

        class MockHttp:
            def get(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                return make_response(make_envelope([{"sent_at": 1}]))

        resource = AssignmentResource(MockHttp(), "acc")
        assert resource.whatsapp_notifications("doc-1", "assignment-1") == [{"sent_at": 1}]
        assert captured_url[0] == "documents/doc-1/assignments/assignment-1/whatsapp-notifications"

    def test_whatsapp_notifications_rejects_unsafe_ids(self) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            resource.whatsapp_notifications("../doc", "assignment-1")
        with pytest.raises(ValidationError):
            resource.whatsapp_notifications("doc-1", "")

    def test_reset_expiration_sends_iso_timestamp(self) -> None:
        captured: list[object] = []

        class MockHttp:
            def put(self, url: str, **kwargs: object) -> object:
                captured.append(url)
                captured.append(kwargs.get("json"))
                return make_response(make_envelope({"id": "a"}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.reset_expiration("doc-1", "a", "2030-12-31T00:00:00Z")
        assert captured[0] == "documents/doc-1/assignments/a/reset-expiration"
        assert captured[1] == {"expires_at": "2030-12-31T00:00:00Z"}

    def test_reset_expiration_allows_none_to_clear(self) -> None:
        captured_body: list[object] = []

        class MockHttp:
            def put(self, url: str, **kwargs: object) -> object:
                captured_body.append(kwargs.get("json"))
                return make_response(make_envelope({"id": "a", "expires_at": None}))

        resource = AssignmentResource(MockHttp(), "acc")
        resource.reset_expiration("doc-1", "a", None)
        assert captured_body[0] == {"expires_at": None}

    @pytest.mark.parametrize("expires_at", [False, "2030-02-30", float("inf")])
    def test_reset_expiration_rejects_invalid_value(self, expires_at: object) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="expires_at"):
            resource.reset_expiration("doc-1", "a", expires_at)  # type: ignore[arg-type]

    def test_estimate_resend_cost_posts_to_documented_endpoint(self) -> None:
        captured_url: list[str] = []

        class MockHttp:
            def post(self, url: str, **kwargs: object) -> object:
                captured_url.append(url)
                return make_response(make_envelope({"total": 0}))

        resource = AssignmentResource(MockHttp(), "acc")
        result = resource.estimate_resend_cost("doc-1", "a", "s")

        assert captured_url[0] == ("documents/doc-1/assignments/a/signers/s/estimate-resend-cost")
        assert result == {"total": 0}

    def test_estimate_resend_cost_rejects_empty_ids(self) -> None:
        resource = AssignmentResource(object(), "acc")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            resource.estimate_resend_cost("", "a", "s")
        with pytest.raises(ValidationError):
            resource.estimate_resend_cost("doc-1", "", "s")
        with pytest.raises(ValidationError):
            resource.estimate_resend_cost("doc-1", "a", "")


@pytest.mark.parametrize("capacity", ["Witness", "Party", "Sign", None])
@pytest.mark.parametrize("method", ["create", "estimate_cost"])
def test_signer_capacity_is_validated_and_sent(capacity: object, method: str) -> None:
    import json

    from tests.resources.test_envelopes import client_for

    requests: list[httpx.Request] = []
    with client_for({"id": "assignment"}, requests) as http:
        resource = AssignmentResource(http)
        getattr(resource, method)("doc", {"signers": [{"id": "s", "sign_as": capacity}]})
    signer = json.loads(requests[0].content)["signers"][0]
    if capacity is None:
        assert "sign_as" not in signer
    else:
        assert signer["sign_as"] == capacity
    assert signer["id"] == "s"


@pytest.mark.parametrize("capacity", ["witness", "", [], True, 1])
def test_unknown_capacity_fails_before_io(capacity: object) -> None:
    with pytest.raises(ValidationError, match="sign_as"):
        build_assignment_payload({"signers": [{"id": "s", "sign_as": capacity}]})


@pytest.mark.parametrize(
    "signers",
    [
        [{"id": "s"}, {"id": "s", "sign_as": "Witness"}],
        ["s", "s"],
        ["s", "S "],
    ],
)
def test_duplicate_signers_require_two_explicit_capacities(signers: list[object]) -> None:
    with pytest.raises(ValidationError, match="only once"):
        build_assignment_payload({"signers": signers})


@pytest.mark.parametrize("signer", [" ", {"id": " "}, {"id": ""}])
def test_blank_signer_ids_are_rejected(signer: object) -> None:
    with pytest.raises(ValidationError):
        build_assignment_payload({"signers": [signer]})


@pytest.mark.parametrize("entries", [None, []])
def test_collect_estimate_requires_entries(entries: object) -> None:
    resource = AssignmentResource(httpx.Client(base_url="https://example.test/v1/"), "acc")
    payload: dict[str, object] = {"method": "collect", "signers": [{}]}
    if entries is not None:
        payload["entries"] = entries
    with pytest.raises(ValidationError, match="entry"):
        resource.estimate_cost("doc-1", payload)


@pytest.mark.parametrize(
    "signer",
    [
        {"id": "a", "notification_methods": ["Whatsapp"]},
        {"id": "a", "embedded": True, "notification_methods": ["Whatsapp"]},
        {"id": "a", "verification_method": "IdDocumentFaceMatchBasic"},
        {"id": "a", "verification_method": "DigitalCertificate", "notification_methods": ["Email"]},
    ],
)
def test_one_sided_signer_methods_are_sent_unchanged(signer: dict[str, object]) -> None:
    assert build_assignment_payload({"signers": [signer]})["signers"] == [signer]


def test_certificate_signer_without_steps_must_be_alone() -> None:
    signers = [{"id": "a", "verification_method": "DigitalCertificate"}, {"id": "b"}]
    with pytest.raises(ValidationError, match="alone"):
        build_assignment_payload({"signers": signers})


@pytest.mark.parametrize("receivers", ["c", [1], [" "], [""]])
def test_rejects_invalid_copy_receivers(receivers: object) -> None:
    with pytest.raises(ValidationError, match="copy_receiver_ids"):
        build_assignment_payload({"signers": ["a"], "copy_receiver_ids": receivers})


@pytest.mark.parametrize("method", ["virtual", "collect"])
def test_two_capacities_share_one_contact_in_estimate_and_create(method: str) -> None:
    capacities = ["LegalRepresentative", "AttorneyInFact"]
    signers = [{"id": "signer-1", "sign_as": capacity} for capacity in capacities]
    signers[1]["verification_method"] = "Email"
    body: dict[str, Any] = {"method": method, "signers": signers, "entries": []}
    if method == "collect":
        field = COLLECT_ENTRIES[0]["fields"][0]
        body["entries"] = [
            {
                "page_id": "page-1",
                "fields": [{**field, "sign_as": capacity} for capacity in capacities]
                + [{**field, "signer_id": "single-capacity"}],
            }
        ]
    seen: list[httpx.Request] = []
    with recording_client({}, seen) as client:
        client.assignments.estimate_cost("doc", body)
        client.assignments.create("doc", body)
    assert [json.loads(r.content) for r in seen] == [body, body]


@pytest.mark.parametrize(
    "change",
    [
        {"id": "S"},
        {"sign_as": "Buyer"},
        {"step": 2},
        {"embedded": True},
        {"notification_methods": ["Whatsapp"]},
        {"verification_method": "DigitalCertificate"},
    ],
)
def test_dual_capacity_requires_matching_contact_settings(change: dict[str, Any]) -> None:
    signers = [{"id": "s", "sign_as": "Buyer"}, {"id": "s", "sign_as": "Seller", **change}]
    with pytest.raises(ValidationError, match="capacities"):
        build_assignment_payload({"signers": signers})


def test_one_certificate_signer_can_have_two_capacities_but_not_three() -> None:
    signers = [
        {"id": "s", "verification_method": "DigitalCertificate", "sign_as": capacity}
        for capacity in ("Buyer", "Witness", "Party")
    ]
    for estimate in (True, False):
        body = build_assignment_payload({"signers": signers[:2]}, allow_signers_without_id=estimate)
        assert body["signers"] == signers[:2]
    with pytest.raises(ValidationError, match="capacities"):
        build_assignment_payload({"signers": signers})


@pytest.mark.parametrize("capacity", [None, "Witness", "Buyer"])
@pytest.mark.parametrize("estimate", [True, False])
def test_each_capacity_requires_matching_collect_fields(
    capacity: str | None, estimate: bool
) -> None:
    field = COLLECT_ENTRIES[0]["fields"][0]
    body = {
        "method": "collect",
        "signers": [{"id": "signer-1", "sign_as": k} for k in ("Buyer", "Seller")],
        "entries": [
            {
                "page_id": "page-1",
                "fields": [{**field, "sign_as": "Buyer"}, {**field, "sign_as": capacity}],
            }
        ],
    }
    with pytest.raises(ValidationError, match="sign_as|capacity"):
        build_assignment_payload(body, allow_signers_without_id=estimate)


@pytest.mark.parametrize("fields", [None, [None], [{"signer_id": []}], [{"signer_id": False}]])
def test_dual_capacity_pricing_rejects_malformed_fields(fields: Any) -> None:
    body = {
        "method": "collect",
        "signers": [{"id": "s", "sign_as": k} for k in ("Buyer", "Seller")],
        "entries": [{"fields": fields}],
    }
    with pytest.raises(ValidationError, match="fields|field"):
        build_assignment_payload(body, allow_signers_without_id=True)
