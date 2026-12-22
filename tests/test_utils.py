from __future__ import annotations

from collections.abc import Callable
from decimal import FloatOperation, localcontext
from unittest.mock import MagicMock

import httpx
import pytest

from assinafy.errors import ApiError, AssinafyError, NetworkError, ValidationError
from assinafy.utils import (
    clean_params,
    handle_assinafy_response,
    normalize_expand,
    to_sdk_error,
    validate_credit_ceiling,
    validate_datetime,
    validate_expiration,
    validate_signer_methods,
)


class TestHandleAssinafyResponse:
    def test_returns_data_on_2xx_envelope(self) -> None:
        result = handle_assinafy_response({"status": 200, "data": {"id": "123"}})
        assert result == {"id": "123"}

    def test_throws_api_error_on_non_2xx_envelope(self) -> None:
        with pytest.raises(ApiError):
            handle_assinafy_response({"status": 400, "message": "Bad", "data": {}})

    def test_passes_through_when_no_envelope_present(self) -> None:
        result = handle_assinafy_response({"foo": "bar"})
        assert result == {"foo": "bar"}

    def test_passes_through_list_response(self) -> None:
        result = handle_assinafy_response([{"id": "1"}, {"id": "2"}])
        assert result == [{"id": "1"}, {"id": "2"}]

    def test_raises_api_error_with_message_from_response(self) -> None:
        with pytest.raises(ApiError) as exc_info:
            handle_assinafy_response({"status": 422, "message": "Unprocessable", "data": {}})
        assert "Unprocessable" in str(exc_info.value)


class TestToSdkError:
    def test_passes_assinafy_error_through_unchanged(self) -> None:
        original = ValidationError("bad", {"field": "x"})
        assert to_sdk_error(original, "ignored") is original

    def test_wraps_plain_errors_in_assinafy_error(self) -> None:
        result = to_sdk_error(Exception("boom"), "failed")
        assert isinstance(result, AssinafyError)
        assert "failed" in str(result)
        assert str(result) == "failed: Exception"
        assert "boom" not in str(result)

    def test_returns_network_error_for_httpx_request_errors(self) -> None:
        fake = httpx.ConnectError("connect ECONNREFUSED")
        result = to_sdk_error(fake, "upload")
        assert isinstance(result, NetworkError)

    def test_converts_http_status_error_to_api_error(self) -> None:
        mock_request = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_response.json.return_value = {"message": "Not found"}
        error = httpx.HTTPStatusError("404", request=mock_request, response=mock_response)
        result = to_sdk_error(error, "fetch")
        assert isinstance(result, ApiError)
        assert result.status_code == 404

    def test_http_status_error_exposes_refusal_code_and_field_errors(self) -> None:
        request = httpx.Request("PUT", "https://example.test")
        body = {
            "status": 400,
            "message": "Full Name cannot be blank.",
            "data": None,
            "code": "SignerDataUnconfirmed",
            "errors": [
                {"field": "full_name", "code": "Required", "message": "Full Name cannot be blank."},
                "ignored",
            ],
        }
        response = httpx.Response(400, request=request, json=body)
        result = to_sdk_error(
            httpx.HTTPStatusError("400", request=request, response=response), "confirm"
        )
        assert isinstance(result, ApiError)
        assert result.code == "SignerDataUnconfirmed"
        assert result.errors == [
            {"field": "full_name", "code": "Required", "message": "Full Name cannot be blank."}
        ]

    @pytest.mark.parametrize(
        "body", [None, [], {"message": "x"}, {"code": "", "errors": {}}, {"code": 7}]
    )
    def test_api_error_code_and_errors_default_when_absent(self, body: object) -> None:
        error = ApiError.from_response(400, body)
        assert error.code is None
        assert error.errors == []

    def test_http_status_error_uses_error_or_fallback_message(self) -> None:
        request = httpx.Request("GET", "https://example.test")
        for body, expected in [({"error": "Denied"}, "Denied"), ([], "API request failed")]:
            response = httpx.Response(403, request=request, json=body)
            result = to_sdk_error(
                httpx.HTTPStatusError("403", request=request, response=response), "fetch"
            )
            assert isinstance(result, ApiError)
            assert str(result) == expected


class TestCleanParams:
    def test_drops_none_values(self) -> None:
        result = clean_params({"a": 1, "b": None, "c": None, "d": "x"})
        assert result == {"a": 1, "d": "x"}

    def test_keeps_falsy_non_none_values(self) -> None:
        result = clean_params({"a": 0, "b": False, "c": "", "d": None})
        assert result == {"a": 0, "b": False, "c": ""}

    def test_returns_empty_dict_for_all_none(self) -> None:
        assert clean_params({"a": None, "b": None}) == {}

    def test_applies_aliases_after_dropping_none_values(self) -> None:
        result = clean_params(
            {"per_page": 20, "signer_access_code": "abc", "empty": None},
            {"per_page": "per-page", "signer_access_code": "signer-access-code"},
        )
        assert result == {"per-page": 20, "signer-access-code": "abc"}

    def test_rejects_conflicting_aliases(self) -> None:
        with pytest.raises(ValidationError, match="Conflicting"):
            clean_params({"per_page": 20, "per-page": 50}, {"per_page": "per-page"})


@pytest.mark.parametrize("value", [None, 0, 1, 0.45, "0", " 1.50 ", ".5", "1e2", "-0"])
def test_credit_ceiling_accepts_nonnegative_numbers_and_numeric_text(value: object) -> None:
    validate_credit_ceiling(value)


@pytest.mark.parametrize(
    "value",
    [True, False, -1, "-0.01", float("inf"), float("nan"), "NaN", "1_0", "", [], {}, "one"],
)
def test_credit_ceiling_rejects_invalid_values(value: object) -> None:
    with pytest.raises(ValidationError, match="max_total_credits"):
        validate_credit_ceiling(value)


@pytest.mark.parametrize("value", ["pages,assignment", ["pages", "assignment"]])
def test_normalize_expand_accepts_supported_lists_and_comma_strings(value: str | list[str]) -> None:
    assert normalize_expand(value, frozenset({"pages", "assignment"})) == "pages,assignment"
    assert normalize_expand(None, frozenset({"pages"})) is None


@pytest.mark.parametrize("value", ["", [], "unknown", [1], "pages,,assignment", True])
def test_normalize_expand_rejects_invalid_expansions(value: object) -> None:
    with pytest.raises(ValidationError, match="expand"):
        normalize_expand(value, frozenset({"pages", "assignment"}))  # type: ignore[arg-type]


@pytest.mark.parametrize("verification", [None, "Email", "Whatsapp"])
def test_embedded_signers_accept_code_verification(verification: str | None) -> None:
    validate_signer_methods(verification, None, True)


@pytest.mark.parametrize("verification", ["DigitalCertificate", "IdDocumentFaceMatchBasic"])
def test_embedded_signers_reject_other_verification(verification: str) -> None:
    with pytest.raises(ValidationError, match="embedded"):
        validate_signer_methods(verification, None, True)
    validate_signer_methods(verification, None, False)


def test_embedded_flag_requires_a_boolean() -> None:
    with pytest.raises(ValidationError, match="embedded"):
        validate_signer_methods("Email", None, "true")


@pytest.mark.parametrize("value", [0, "", 1924991940, 1924991940.5, "1924991940", "1.92499194e9"])
def test_expiration_accepts_documented_unix_and_clear_forms(value: object) -> None:
    validate_expiration(value)


@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), "NaN", "1_0", [], {}])
def test_expiration_rejects_malformed_unix_values(value: object) -> None:
    with pytest.raises(ValidationError, match="expires_at"):
        validate_expiration(value)


@pytest.mark.parametrize("validate", [validate_expiration, validate_credit_ceiling])
@pytest.mark.parametrize("value", ["1e999999999999999999999", "1e-999999999999999999999"])
def test_oversized_decimal_exponent_raises_sdk_error(
    validate: Callable[[str], None], value: str
) -> None:
    with pytest.raises(ValidationError):
        validate(value)


def test_numeric_validation_does_not_depend_on_decimal_float_traps() -> None:
    with localcontext() as context:
        context.traps[FloatOperation] = True
        validate_credit_ceiling(0.45)
        validate_expiration(1924991940.5)


def test_validation_error_is_also_a_value_error() -> None:
    assert issubclass(ValidationError, ValueError)
    assert issubclass(ValidationError, AssinafyError)


@pytest.mark.parametrize(
    "value",
    ["2026-01-01T12:00:00.5Z", "2026-01-01T12:00:00.1234567+03:00", "2026-01-01t12:00:00.12z"],
)
def test_datetime_accepts_any_fraction_length_on_every_python(value: str) -> None:
    validate_datetime(value, "updated_at")


def test_null_timestamp_requires_explicit_opt_in() -> None:
    validate_datetime(None, "updated_at", allow_none=True)
    with pytest.raises(ValidationError):
        validate_datetime(None, "updated_at")


def test_api_error_exposes_the_www_authenticate_challenge() -> None:
    err = ApiError.from_response(
        403,
        {"status": 403, "code": "InsufficientScope", "data": None},
        headers={"WWW-Authenticate": 'Bearer error="insufficient_scope", scope="teams:read"'},
    )
    assert err.code == "InsufficientScope"
    assert err.www_authenticate is not None and "teams:read" in err.www_authenticate
    assert ApiError("x", 400).www_authenticate is None


@pytest.mark.parametrize(
    ("status", "http_status", "expected"),
    [("400", 200, 400), (True, 409, 409), (None, 200, 500), ("ok", 200, 500)],
)
def test_a_malformed_envelope_status_still_raises_with_an_integer_code(
    status: object, http_status: int, expected: int
) -> None:
    with pytest.raises(ApiError) as excinfo:
        handle_assinafy_response({"status": status, "data": None}, http_status=http_status)
    assert excinfo.value.status_code == expected


def test_an_error_envelope_on_http_200_raises_through_the_client() -> None:
    from tests.conftest import recording_client

    def handler(request: httpx.Request) -> httpx.Response:
        body = {"status": "400", "code": "DocumentAssigned", "message": "refused", "data": []}
        return httpx.Response(200, json=body, headers={"X-Rate-Limit-Remaining": "7"})

    with recording_client({}, []) as client:
        client._http._transport = httpx.MockTransport(handler)
        with pytest.raises(ApiError) as excinfo:
            client.documents.delete("doc-1")
    assert (excinfo.value.status_code, excinfo.value.code) == (400, "DocumentAssigned")
    assert excinfo.value.rate_limit_remaining == 7


def test_a_digit_string_success_status_returns_the_data() -> None:
    assert handle_assinafy_response({"status": "200", "data": {"id": "1"}}) == {"id": "1"}
    with pytest.raises(ApiError) as excinfo:
        handle_assinafy_response({"status": "9" * 5000, "data": None}, http_status=200)
    assert excinfo.value.status_code == 500


@pytest.mark.parametrize("value", [4294967295, "4294967295.9", "2106-02-07T07:28:15+01:00"])
def test_expiration_accepts_last_valid_second(value: object) -> None:
    validate_expiration(value)


@pytest.mark.parametrize(
    "value",
    [
        -1,
        4294967296,
        "4.294967296e9",
        "2106-02-07",
        "2106-02-07T03:28:16-03:00",
        "2106-02-07T06:28:16",
    ],
)
def test_expiration_rejects_out_of_range_dates_and_unix_seconds(value: object) -> None:
    with pytest.raises(ValidationError, match="expires_at"):
        validate_expiration(value)
