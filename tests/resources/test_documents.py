from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from assinafy.errors import ApiError, AssinafyError, ValidationError
from assinafy.resources.documents import DocumentResource
from tests.conftest import MockResponse, make_envelope, make_response, recording_client


class MockHttp:
    def __init__(self) -> None:
        self.last_url = ""
        self.last_kwargs: dict[str, object] = {}

    def post(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope([] if url.endswith("/tags") else {"id": "doc-1"}))

    def get(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        is_list = (
            url in {"documents/statuses"}
            or url.endswith("/activities")
            or url.endswith("/tags")
            or url.endswith("/documents")
            or url.endswith("/documents/search")
        )
        return make_response(make_envelope([] if is_list else {"id": "doc-1"}))

    def put(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope([] if url.endswith("/tags") else {"ok": True}))

    def delete(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"detached": True}))

    def patch(self, url: str, **kwargs: object) -> object:
        self.last_url = url
        self.last_kwargs = dict(kwargs)
        return make_response(make_envelope({"id": "doc-1", "name": "New name.pdf"}))


class TestDocumentResource:
    def test_upload_from_disk_uses_filename_and_bytes(self, tmp_path: Path) -> None:
        path = tmp_path / "report.pdf"
        path.write_bytes(b"%PDF-1.4")
        http = MockHttp()
        resource = DocumentResource(http, "acc")
        resource.upload({"file_path": path})
        assert http.last_kwargs["files"] == {"file": ("report.pdf", b"%PDF-1.4", "application/pdf")}
        with pytest.raises(ValidationError, match="file_name"):
            resource.upload({"file_path": path, "file_name": 1})

    @pytest.mark.parametrize("tags", ["tag", [" "]])
    def test_document_tags_require_a_list_of_nonblank_strings(self, tags: object) -> None:
        with pytest.raises(ValidationError):
            DocumentResource(MockHttp(), "acc").replace_tags("doc", tags)

    @pytest.mark.parametrize("team_id", [None, ""])
    def test_upload_without_a_team(self, team_id: str | None) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.upload({"buffer": b"%PDF-1.4", "file_name": "contract.pdf"}, team_id=team_id)

        assert http.last_url == "accounts/acc/documents"
        assert "files" in http.last_kwargs
        assert http.last_kwargs.get("data") is None

    def test_upload_files_under_a_team_with_a_form_field(self) -> None:
        http = MockHttp()
        DocumentResource(http, "acc").upload(
            {"buffer": b"%PDF-1.4", "file_name": "contract.pdf"}, team_id="team-1"
        )
        assert http.last_kwargs["data"] == {"team_id": "team-1"}

    @pytest.mark.parametrize("team_id", [" ", 1])
    def test_upload_rejects_invalid_team_id(self, team_id: object) -> None:
        with pytest.raises(ValidationError, match="team_id"):
            DocumentResource(MockHttp(), "acc").upload(
                {"buffer": b"%PDF-1.4", "file_name": "contract.pdf"},
                team_id=team_id,  # type: ignore[arg-type]
            )

    def test_upload_allows_account_id_override(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "default-acc")

        resource.upload({"buffer": b"%PDF-1.4", "file_name": "contract.pdf"}, "other-acc")

        assert http.last_url == "accounts/other-acc/documents"

    def test_upload_rejects_unsupported_extension(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="PDF, DOC, DOCX and ODT"):
            resource.upload({"buffer": b"hello", "file_name": "contract.txt"})

    @pytest.mark.parametrize(
        ("file_name", "media_type"),
        [
            ("contract.PDF", "application/pdf"),
            ("contract.doc", "application/msword"),
            (
                "contract.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            ("contract.odt", "application/vnd.oasis.opendocument.text"),
        ],
    )
    def test_upload_sends_convertible_files_with_their_media_type(
        self, file_name: str, media_type: str
    ) -> None:
        http = MockHttp()
        DocumentResource(http, "acc").upload({"buffer": b"data", "file_name": file_name})
        assert http.last_kwargs["files"] == {"file": (file_name, b"data", media_type)}

    def test_upload_rejects_empty_buffer(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="empty"):
            resource.upload({"buffer": b"", "file_name": "contract.pdf"})

    def test_upload_rejects_oversized_buffer(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="25MB"):
            resource.upload({"buffer": b"x" * (25 * 1024 * 1024 + 1), "file_name": "big.pdf"})

    def test_upload_requires_file_name_for_buffer_source(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="file_name"):
            resource.upload({"buffer": b"%PDF-1.4"})

    def test_upload_requires_file_path_or_buffer(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="file_path"):
            resource.upload({})

    @pytest.mark.parametrize(
        "source",
        [
            [],
            {"file_path": ""},
            {"buffer": "text", "file_name": "contract.pdf"},
            {"buffer": b"%PDF-1.4", "file_name": "contract.pdf", "file_path": "other.pdf"},
            {"buffer": b"%PDF-1.4", "file_name": "contract.pdf", "unexpected": True},
        ],
    )
    def test_upload_rejects_ambiguous_or_unknown_source_fields(
        self, source: dict[str, object]
    ) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError):
            resource.upload(source)  # type: ignore[arg-type]

    def test_upload_raises_when_response_has_no_id(self) -> None:
        class NoIdHttp(MockHttp):
            def post(self, url: str, **kwargs: object) -> object:
                return make_response(make_envelope({}))

        resource = DocumentResource(NoIdHttp(), "acc")
        with pytest.raises(AssinafyError, match="no document ID"):
            resource.upload({"buffer": b"%PDF-1.4", "file_name": "contract.pdf"})

    def test_delete_hits_documented_endpoint(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.delete("doc-1")

        assert http.last_url == "documents/doc-1"

    def test_delete_requires_document_id(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="Document ID"):
            resource.delete("")

    def test_list_maps_per_page_to_documented_query_param(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.list({"page": 1, "per_page": 20})

        assert http.last_url == "accounts/acc/documents"
        assert http.last_kwargs["params"] == {"page": 1, "per-page": 20}

    def test_rename_patches_document_with_name_body(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        result = resource.rename("doc-1", "New name.pdf")

        assert http.last_url == "documents/doc-1"
        assert http.last_kwargs["json"] == {"name": "New name.pdf"}
        assert result["name"] == "New name.pdf"

    def test_rename_requires_non_empty_name(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")

        with pytest.raises(ValidationError, match="Document name is required"):
            resource.rename("doc-1", "")

    def test_rename_rejects_name_over_255_chars(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")

        with pytest.raises(ValidationError, match="255 characters"):
            resource.rename("doc-1", "x" * 256)

    def test_search_hits_lightweight_endpoint_with_aliased_params(self) -> None:
        seen: list[httpx.Request] = []
        row = {"id": "doc", "status": "pending_signature", "awaiting_certification": True}
        with recording_client([row], seen) as client:
            result = client.documents.search(
                {"search": "nda", "per_page": 5, "expand": "awaiting_certification"}
            )
        assert result["data"] == [row]
        assert seen[0].url.path == "/v1/accounts/acc/documents/search"
        assert dict(seen[0].url.params) == {
            "search": "nda",
            "per-page": "5",
            "expand": "awaiting_certification",
        }

    def test_statuses_hits_global_endpoint(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.statuses()

        assert http.last_url == "documents/statuses"

    def test_public_info_and_send_token_use_public_endpoints(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.public_info("doc-1")
        assert http.last_url == "public/documents/doc-1"

        expected = {"channel": "email", "recipient": "signer@example.com"}
        resource.send_token("doc-1", "signer@example.com", "email")
        assert http.last_url == "public/documents/doc-1/send-token"
        assert http.last_kwargs["json"] == expected

        resource.send_token("doc-1", "signer@example.com")
        assert http.last_kwargs["json"] == expected

        resource.send_token("doc-1", email="signer@example.com")
        assert http.last_kwargs["json"] == expected

        with pytest.raises(ValidationError, match="Invalid recipient"):
            resource.send_token("doc-1")
        with pytest.raises(ValidationError, match="not both"):
            resource.send_token("doc-1", "signer@example.com", email="other@example.com")
        for channel in ("whatsapp", "sms"):
            with pytest.raises(ValidationError, match="Channel"):
                resource.send_token("doc-1", "signer@example.com", channel)
        with pytest.raises(ValidationError, match="Invalid recipient"):
            resource.send_token("doc-1", email="not-an-email")
        with pytest.raises(ValidationError, match="Invalid recipient"):
            resource.send_token("doc-1", "+5511999990000", "email")

    def test_document_tag_methods_use_documented_endpoints(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.list_tags("doc-1")
        assert http.last_url == "accounts/acc/documents/doc-1/tags"

        resource.replace_tags("doc-1", [])
        assert http.last_url == "accounts/acc/documents/doc-1/tags"
        assert http.last_kwargs["json"] == {"tags": []}

        resource.append_tags("doc-1", ["tag-1"])
        assert http.last_url == "accounts/acc/documents/doc-1/tags"
        assert http.last_kwargs["json"] == {"tags": ["tag-1"]}

        resource.detach_tag("doc-1", "tag-1")
        assert http.last_url == "accounts/acc/documents/doc-1/tags/tag-1"

    def test_document_tag_append_allows_an_empty_list(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        resource.append_tags("doc-1", [])

        assert http.last_url == "accounts/acc/documents/doc-1/tags"
        assert http.last_kwargs["json"] == {"tags": []}

    def test_document_binary_and_detail_methods_use_documented_endpoints(self) -> None:
        class BinaryHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                self.last_url = url
                self.last_kwargs = dict(kwargs)
                if "/download/" in url or url.endswith("/thumbnail") or "/pages/" in url:
                    return MockResponse(content=b"pdf")
                if url.endswith("/activities"):
                    return make_response(make_envelope([]))
                return make_response(make_envelope({"id": "doc-1"}))

        http = BinaryHttp()
        resource = DocumentResource(http, "acc")

        resource.get("doc-1")
        assert http.last_url == "documents/doc-1"

        assert resource.download("doc-1", "original") == b"pdf"
        assert http.last_url == "documents/doc-1/download/original"

        assert resource.download("doc-1", "pades") == b"pdf"
        assert http.last_url == "documents/doc-1/download/pades"

        with pytest.raises(ValidationError, match="Unknown document artifact"):
            resource.download("doc-1", "unknown")  # type: ignore[arg-type]

        http.last_url = ""
        with pytest.raises(ValidationError, match="only the original"):
            resource.download("doc-1", signer_access_code="code")
        for call in (
            lambda: resource.thumbnail("doc-1", artifact=1),  # type: ignore[arg-type]
            lambda: resource.thumbnail("doc-1", artifact="certificated", signer_access_code="c"),
            lambda: resource.download_page(
                "doc-1", "p", artifact="certificated", signer_access_code="c"
            ),
        ):
            with pytest.raises(ValidationError):
                call()
        assert http.last_url == ""
        resource.thumbnail("doc-1", artifact="original")
        assert http.last_kwargs["params"] == {"artifact": "original"}
        assert resource.download("doc-1", "original", signer_access_code="code") == b"pdf"
        assert http.last_url == "documents/doc-1/download/original"

        assert resource.thumbnail("doc-1") == b"pdf"
        assert http.last_url == "documents/doc-1/thumbnail"

        assert resource.download_page("doc-1", "page-1") == b"pdf"
        assert http.last_url == "documents/doc-1/pages/page-1/download"

        resource.activities("doc-1")
        assert http.last_url == "documents/doc-1/activities"

        resource.verify("hash-1")
        assert http.last_url == "documents/hash-1/verify"

    def test_activities_accepts_pagination_and_sort_without_changing_return_type(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")

        assert resource.activities("doc-1", {"page": 2, "per_page": 50, "sort": "id"}) == []
        assert http.last_url == "documents/doc-1/activities"
        assert http.last_kwargs["params"] == {"page": 2, "per-page": 50, "sort": "id"}
        with pytest.raises(ValidationError, match="mapping"):
            resource.activities("doc-1", [])  # type: ignore[arg-type]


class TestWaitUntilReady:
    def test_identity_review_is_processed_without_being_certificated(self) -> None:
        class ReviewHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                return make_response(
                    make_envelope({"id": "doc-1", "status": "pending_identity_review"})
                )

        result = DocumentResource(ReviewHttp(), "acc").wait_until_ready("doc-1", timeout=0.01)
        assert result["status"] == "pending_identity_review"

    def test_polling_logs_do_not_include_server_error_messages(self) -> None:
        from unittest.mock import Mock

        class ErrorHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                raise ApiError("signer-access-code=private-code", 503)

        logger = Mock()
        resource = DocumentResource(ErrorHttp(), "acc", logger)
        with pytest.raises(AssinafyError, match="Timeout"):
            resource.wait_until_ready("doc-1", timeout=0.01)
        assert logger.warning.called
        assert "private-code" not in repr(logger.mock_calls)

    def test_returns_document_once_ready(self) -> None:
        class ReadyHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                return make_response(make_envelope({"id": "doc-1", "status": "metadata_ready"}))

        resource = DocumentResource(ReadyHttp(), "acc")
        result = resource.wait_until_ready("doc-1", timeout=1.0, poll_interval=0.01)
        assert result["status"] == "metadata_ready"

    def test_raises_on_terminal_failure_status(self) -> None:
        class FailedHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                return make_response(make_envelope({"id": "doc-1", "status": "failed"}))

        resource = DocumentResource(FailedHttp(), "acc")
        with pytest.raises(AssinafyError, match="failed"):
            resource.wait_until_ready("doc-1", timeout=1.0, poll_interval=0.01)

    def test_slow_status_read_exhausts_timeout_without_sleeping(self) -> None:
        from unittest.mock import patch

        with recording_client({"status": "metadata_processing"}, []) as client:
            with patch("assinafy.resources.documents.time") as clock:
                clock.monotonic.side_effect = [0, 0, 2, 2]
                with pytest.raises(AssinafyError, match="Timeout"):
                    client.documents.wait_until_ready("doc", timeout=1)
                clock.sleep.assert_not_called()

    def test_raises_timeout_when_status_never_settles(self) -> None:
        class PendingHttp(MockHttp):
            def get(self, url: str, **kwargs: object) -> object:
                return make_response(
                    make_envelope({"id": "doc-1", "status": "metadata_processing"})
                )

        resource = DocumentResource(PendingHttp(), "acc")
        with pytest.raises(AssinafyError, match="Timeout"):
            resource.wait_until_ready("doc-1", timeout=0.05, poll_interval=0.01)

    def test_retries_through_transient_errors_then_succeeds(self) -> None:
        class FlakyHttp(MockHttp):
            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            def get(self, url: str, **kwargs: object) -> object:
                self.calls += 1
                if self.calls < 2:
                    raise httpx.ConnectError("transient network blip")
                return make_response(make_envelope({"id": "doc-1", "status": "metadata_ready"}))

        http = FlakyHttp()
        resource = DocumentResource(http, "acc")
        result = resource.wait_until_ready("doc-1", timeout=1.0, poll_interval=0.01)
        assert result["status"] == "metadata_ready"
        assert http.calls >= 2

    @pytest.mark.parametrize(("retry", "delay"), [(7, 7), (1, 2), (60, 10)])
    def test_polling_honors_retry_after_within_timeout(self, retry: int, delay: int) -> None:
        from unittest.mock import Mock, patch

        resource = DocumentResource(MockHttp(), "acc")
        error = ApiError("Busy", 429, headers={"Retry-After": str(retry)})
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, 0, delay]
        with (
            patch("assinafy.resources.documents.time", clock),
            patch.object(resource, "get", side_effect=[error, {"status": "metadata_ready"}]) as get,
        ):
            if delay == 10:
                with pytest.raises(AssinafyError, match="Timeout"):
                    resource.wait_until_ready("doc", timeout=10)
                assert get.call_count == 1
            else:
                assert resource.wait_until_ready("doc", timeout=10)["status"] == "metadata_ready"
        clock.sleep.assert_called_once_with(delay)

    def test_rejects_invalid_wait_timing(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="timeout"):
            resource.wait_until_ready("doc-1", timeout=0)
        with pytest.raises(ValidationError, match="poll_interval"):
            resource.wait_until_ready("doc-1", poll_interval=0)
        with pytest.raises(ValidationError, match="timeout"):
            resource.wait_until_ready("doc-1", timeout="1")  # type: ignore[arg-type]
        with pytest.raises(ValidationError, match="poll_interval"):
            resource.wait_until_ready("doc-1", poll_interval=float("nan"))

    def test_upload_file_path_errors_are_typed(self) -> None:
        resource = DocumentResource(MockHttp(), "acc")
        with pytest.raises(ValidationError, match="Unable to read"):
            resource.upload({"file_path": "/definitely/not/a/real/file.pdf"})

    def test_raises_immediately_on_404_instead_of_retrying_until_timeout(self) -> None:
        class NotFoundResponse(MockResponse):
            def raise_for_status(self) -> None:
                raise httpx.HTTPStatusError(
                    "404",
                    request=httpx.Request("GET", "https://x/documents/doc-1"),
                    response=httpx.Response(404, json={"status": 404, "message": "Not found"}),
                )

        class NotFoundHttp(MockHttp):
            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            def get(self, url: str, **kwargs: object) -> object:
                self.calls += 1
                return NotFoundResponse(json_data={"status": 404, "message": "Not found"})

        http = NotFoundHttp()
        resource = DocumentResource(http, "acc")
        with pytest.raises(ApiError) as exc_info:
            resource.wait_until_ready("doc-1", timeout=1.0, poll_interval=0.01)
        assert exc_info.value.status_code == 404
        assert http.calls == 1


class TestTemplateDocuments:
    def test_create_from_template_validates_and_posts_complete_body(self) -> None:
        http = MockHttp()
        resource = DocumentResource(http, "acc")
        signers = [
            {
                "role_id": "role-1",
                "id": "signer-1",
                "verification_method": "Email",
                "notification_methods": ["Email"],
                "step": 1,
            }
        ]
        options = {
            "name": "Contract.pdf",
            "message": "Please sign",
            "expires_at": "2030-12-31T00:00:00Z",
            "editor_fields": [{"field_id": "field-1", "value": "value"}],
            "tags": ["Contracts"],
        }

        resource.create_from_template("template-1", signers, options)

        assert http.last_url == "accounts/acc/templates/template-1/documents"
        assert http.last_kwargs["json"] == {**options, "signers": signers}

    def test_create_from_template_omits_none_options(self) -> None:
        http = MockHttp()
        signers = [{"role_id": "role-1", "id": "signer-1"}]

        DocumentResource(http, "acc").create_from_template(
            "template-1", signers, {"name": None, "message": None}
        )

        assert http.last_kwargs["json"] == {"signers": signers}

    @pytest.mark.parametrize(
        ("signers", "options"),
        [
            (["invalid"], None),
            ([{"role_id": "r1", "id": "s1"}], []),
            ([{"role_id": "r1", "id": "s1"}], {"name": " "}),
            ([{"role_id": "r1", "id": "s1"}], {"message": 1}),
            ([{"role_id": "r1", "id": "s1"}], {"tags": "tag"}),
            (
                [{"role_id": "r1", "id": "s1", "notification_methods": ["Email", "Whatsapp"]}],
                None,
            ),
            ([{"role_id": "r1", "id": "s1"}], {"expires_at": "2030-02-30"}),
            ([{"role_id": "r1", "id": "s1"}], {"tags": [""]}),
            (
                [{"role_id": "r1", "id": "s1"}],
                {"editor_fields": [{"field_id": "field-1"}]},
            ),
            (
                [{"role_id": "r1", "id": "s1"}],
                {"editor_fields": [{"field_id": "field-1", "value": ""}]},
            ),
            ([{"role_id": "r1", "id": "s1"}], {"signers": []}),
        ],
    )
    def test_create_from_template_rejects_invalid_contract_values(
        self,
        signers: list[dict[str, object]],
        options: dict[str, object] | None,
    ) -> None:
        with pytest.raises(ValidationError):
            DocumentResource(object(), "acc").create_from_template(  # type: ignore[arg-type]
                "template-1",
                signers,  # type: ignore[arg-type]
                options,  # type: ignore[arg-type]
            )

    def test_create_from_template_defers_role_aware_step_validation(self) -> None:
        http = MockHttp()
        signers = [
            {
                "role_id": "signer-role",
                "id": "signer-1",
                "verification_method": "DigitalCertificate",
                "step": 1,
            },
            {"role_id": "copy-receiver-role", "id": "signer-2"},
        ]

        DocumentResource(http, "acc").create_from_template("template-1", signers)

        assert http.last_kwargs["json"] == {"signers": signers}

    @pytest.mark.parametrize("existing_id", [None, "signer-1"])
    def test_create_from_template_supports_email_signers(self, existing_id: str | None) -> None:
        http = MockHttp()
        signer = {
            "role_id": "role-1",
            "id": existing_id,
            "email": "signer@example.com",
            "name": "Example Signer",
            "whatsapp_phone_number": "+5548999990000",
        }

        DocumentResource(http, "acc").create_from_template("template-1", [signer])

        assert http.last_url == "accounts/acc/templates/template-1/documents"
        assert http.last_kwargs["json"] == {
            "signers": [{key: value for key, value in signer.items() if value is not None}]
        }
        assert signer["id"] == existing_id

    @pytest.mark.parametrize(
        "signer",
        [
            {"role_id": "role-1", "email": "not-an-email"},
            {"role_id": "role-1", "email": "signer@example.com", "name": ""},
            {"role_id": "role-1", "email": "signer@example.com", "whatsapp_phone_number": 1},
            {"role_id": "role-1", "id": " "},
            {"role_id": " ", "email": "signer@example.com"},
        ],
    )
    def test_template_signer_contact_validation_happens_before_http(
        self, signer: dict[str, object]
    ) -> None:
        with pytest.raises(ValidationError):
            DocumentResource(object(), "acc").create_from_template(  # type: ignore[arg-type]
                "template-1",
                [signer],  # type: ignore[list-item]
            )

    def test_estimate_cost_from_template_posts_documented_body(self) -> None:
        http = MockHttp()
        signers = [
            {
                "role_id": "role-1",
                "verification_method": "Whatsapp",
                "notification_methods": ["Whatsapp"],
            }
        ]

        DocumentResource(http, "acc").estimate_cost_from_template("template-1", signers)

        assert http.last_url == "accounts/acc/templates/template-1/documents/estimate-cost"
        assert http.last_kwargs["json"] == {"signers": signers}


def test_cancel_puts_without_body_and_returns_document() -> None:
    http = MockHttp()
    assert DocumentResource(http, "acc").cancel("doc-1") == {"ok": True}
    assert http.last_url == "documents/doc-1/cancel"
    assert http.last_kwargs == {}
    with pytest.raises(ValidationError):
        DocumentResource(http, "acc").cancel("../x")


def test_template_signer_step_error_names_the_step() -> None:
    from assinafy.resources.documents import _validate_template_signers

    with pytest.raises(ValidationError, match="step must be a positive integer"):
        _validate_template_signers([{"role_id": "r", "id": "s", "step": 0}])
    with pytest.raises(ValidationError, match="role_id is required"):
        _validate_template_signers([{"role_id": " ", "id": "s"}])


@pytest.mark.parametrize(("team_id", "body"), [("team-1", "team-1"), (None, None), ("", "")])
def test_move_to_team_sends_team_id_or_null(team_id: str | None, body: str | None) -> None:
    seen: list[httpx.Request] = []
    with recording_client({"id": "doc-1", "team_id": team_id}, seen) as client:
        client.documents.move_to_team("doc-1", team_id)
    assert (seen[0].method, seen[0].url.path) == ("PUT", "/v1/documents/doc-1/team")
    assert json.loads(seen[0].content) == {"team_id": body}


@pytest.mark.parametrize(("flag", "query"), [(None, ""), (True, "unassigned_only=true")])
def test_delete_sends_unassigned_only_when_given(flag: bool | None, query: str) -> None:
    seen: list[httpx.Request] = []
    with recording_client([], seen) as client:
        client.documents.delete("doc-1", unassigned_only=flag)
    assert (seen[0].method, seen[0].url.path) == ("DELETE", "/v1/documents/doc-1")
    assert seen[0].url.query.decode() == query


def test_delete_rejects_a_non_boolean_unassigned_only() -> None:
    with recording_client([], []) as client, pytest.raises(ValidationError, match="boolean"):
        client.documents.delete("doc-1", unassigned_only="yes")  # type: ignore[arg-type]


def test_create_from_template_files_the_document_under_a_team() -> None:
    seen: list[httpx.Request] = []
    signers = [{"role_id": "role-1", "id": "signer-1"}]
    with recording_client({"id": "doc-1"}, seen) as client:
        client.documents.create_from_template("tpl-1", signers, {"team_id": "team-1"})
        client.documents.create_from_template("tpl-1", signers, {"team_id": ""})
        with pytest.raises(ValidationError, match="team_id"):
            client.documents.create_from_template("tpl-1", signers, {"team_id": " "})
    assert json.loads(seen[0].content)["team_id"] == "team-1"
    assert json.loads(seen[1].content)["team_id"] == ""
    assert len(seen) == 2


def test_template_tags_use_the_same_length_limit_as_tag_creation() -> None:
    seen: list[httpx.Request] = []
    signers = [{"role_id": "r", "id": "s"}]
    tag = "A" * 62 + "   B"
    with recording_client({"id": "doc"}, seen) as client:
        client.documents.create_from_template("tpl", signers, {"tags": [tag]})
        with pytest.raises(ValidationError, match="64"):
            client.documents.create_from_template("tpl", signers, {"tags": [tag + "C"]})
    assert len(seen) == 1
    assert json.loads(seen[0].content)["tags"] == [tag]


def test_tags_are_limited_to_1000_per_request() -> None:
    http = MockHttp()
    resource = DocumentResource(http, "acc")
    signers = [{"role_id": "role", "id": "signer"}]
    tags = ["Contracts"] * 1000

    for send in (
        lambda value: resource.replace_tags("doc", value),
        lambda value: resource.append_tags("doc", value),
        lambda value: resource.create_from_template("template", signers, {"tags": value}),
    ):
        http.last_url = None
        with pytest.raises(ValidationError, match="1000 tags"):
            send([*tags, "Contracts"])
        assert http.last_url is None
        send(tags)
        assert http.last_kwargs["json"]["tags"] == tags

    # The estimate route does not limit the tags.
    resource.estimate_cost_from_template("template", signers, options={"tags": [*tags, "x"]})
    assert len(http.last_kwargs["json"]["tags"]) == 1001
