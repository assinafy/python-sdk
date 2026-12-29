"""Internal utilities: response envelope handling, logger, query aliases, uploads."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from datetime import datetime
from decimal import MAX_EMAX, MIN_ETINY, Decimal, InvalidOperation
from typing import Any

import httpx

from .errors import ApiError, AssinafyError, NetworkError, ValidationError
from .types import (
    NOTIFICATION_METHODS,
    REMINDER_FREQUENCIES,
    SIGNER_CAPACITIES,
    VERIFICATION_METHODS,
    Logger,
)

# Pythonic keyword -> documented hyphenated query/body key mapping.
QUERY_PARAM_ALIASES = {
    "per_page": "per-page",
    "signer_access_code": "signer-access-code",
}
_EXPIRATION_LIMIT = 2**32  # First Unix second beyond the API limit of 2106-02-07T06:28:15Z.
_RFC3339_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def handle_assinafy_response(
    response: Any,
    *,
    http_status: int = 500,
    headers: Mapping[str, str] | None = None,
) -> Any:
    """Unwrap the documented ``{status, data, message}`` envelope.

    Returns ``response["data"]`` for 2xx envelopes, raises :class:`ApiError`
    for non-2xx envelopes, and passes through anything that isn't an envelope.
    A ``status`` of exactly three ASCII digits is read as an integer; any other non-integer
    ``status`` raises with ``http_status`` when that is an error, else 500.
    ``headers`` supply the error's rate-limit and challenge fields.
    """
    if isinstance(response, dict) and "status" in response and "data" in response:
        status = response["status"]
        if isinstance(status, str) and len(status) == 3 and status.isascii() and status.isdigit():
            status = int(status)
        if type(status) is int and 200 <= status < 300:
            return response["data"]
        code = status if type(status) is int else http_status if http_status >= 400 else 500
        raise ApiError.from_response(code, response, headers=headers)
    return response


def to_sdk_error(error: Exception, fallback_message: str) -> AssinafyError:
    """Coerce any exception into the SDK's typed error hierarchy."""
    if isinstance(error, AssinafyError):
        return error

    if isinstance(error, httpx.HTTPStatusError):
        try:
            data: Any = error.response.json()
        except ValueError:
            data = None
        return ApiError.from_response(
            error.response.status_code, data, headers=error.response.headers
        )

    if isinstance(error, httpx.RequestError):
        return NetworkError(f"{fallback_message}: {type(error).__name__}")

    return AssinafyError(f"{fallback_message}: {type(error).__name__}")


class _NoopLogger:
    def debug(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def info(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def warning(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def error(self, message: str, context: dict[str, Any] | None = None) -> None: ...


_NOOP_LOGGER: Logger = _NoopLogger()


def create_noop_logger() -> Logger:
    """Return a shared no-op logger that conforms to :class:`Logger`."""
    return _NOOP_LOGGER


def clean_params(
    params: dict[str, Any],
    aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Drop ``None`` values and apply hyphenated aliases.

    Used to turn Pythonic kwargs like ``per_page=20`` into the documented
    query strings (``per-page=20``) without sending phantom ``key=None``
    pairs.
    """
    if not isinstance(params, dict):
        raise ValidationError("Parameters must be a mapping")
    aliases = aliases or {}
    cleaned: dict[str, Any] = {}
    for key, value in params.items():
        if value is None:
            continue
        wire_key = aliases.get(key, key)
        if wire_key in cleaned:
            raise ValidationError(f"Conflicting parameter aliases for {wire_key}")
        cleaned[wire_key] = value
    return cleaned


def validate_datetime(value: Any, name: str, *, allow_none: bool = False) -> None:
    """Validate an OpenAPI ``date-time`` value without changing it."""
    if value is None and allow_none:
        return
    _parse_datetime(value, name)


def _parse_datetime(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not _RFC3339_RE.fullmatch(value):
        raise ValidationError(f"{name} must be an RFC 3339 timestamp")
    candidate = value[:-1] + "+00:00" if value[-1] in "Zz" else value
    # Python 3.10 parses only 3- or 6-digit fractions; the API ignores the fraction.
    candidate = re.sub(r"\.([0-9]+)", lambda m: "." + m.group(1).ljust(6, "0")[:6], candidate)
    try:
        return datetime.fromisoformat(candidate)
    except ValueError as err:
        raise ValidationError(f"{name} must be an RFC 3339 timestamp") from err


def _finite_decimal(value: int | float | str, message: str) -> Decimal:
    """Apply the same exponent limits with and without the native decimal module."""
    try:
        number = Decimal(str(value) if isinstance(value, float) else value)
    except (InvalidOperation, ValueError):
        raise ValidationError(message) from None
    if not number.is_finite() or not MIN_ETINY <= number.adjusted() <= MAX_EMAX:
        raise ValidationError(message)
    return number


def validate_expiration(value: Any, name: str = "expires_at", *, allow_none: bool = False) -> None:
    """Accept ISO dates, UTC datetimes, and finite Unix seconds without rewriting them.

    The API interprets date-only expirations as 23:59 UTC and checks that the
    expiration is at least one hour in the future. Numeric text is Unix seconds;
    numeric fractions are dropped by the server. Zero and empty text clear expiration.
    The latest allowed second is 2106-02-07T06:28:15Z.
    """
    if value is None and allow_none:
        return
    if value == "":
        return
    if not isinstance(value, bool) and (
        isinstance(value, (int, float))
        or isinstance(value, str)
        and _NUMBER_RE.fullmatch(value.strip())
    ):
        number = _finite_decimal(value, f"{name} must be a finite Unix timestamp")
        if not 0 <= number < _EXPIRATION_LIMIT:
            raise ValidationError(f"{name} must be a Unix time from 0 through 4294967295")
        return
    candidate = value
    if isinstance(value, str):
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            candidate = value + "T23:59:00Z"
        elif re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?",
            value,
        ):
            candidate = value + "Z"
    parsed = _parse_datetime(candidate, name)
    if not 0 <= parsed.replace(microsecond=0).timestamp() < _EXPIRATION_LIMIT:
        raise ValidationError(f"{name} must be between 1970-01-01 and 2106-02-07T06:28:15Z")


def load_file_source(source: dict[str, Any]) -> tuple[bytes, str]:
    """Resolve a ``multipart/form-data`` upload source to ``(bytes, file_name)``.

    Shared by every documented ``file`` upload part — documents and account
    logos. ``source`` carries exactly one of ``file_path`` or ``buffer``;
    ``file_name`` is required alongside a buffer and defaults to the path's
    basename otherwise. Content-specific limits (PDF extension, size caps) are
    the caller's to enforce.
    """
    if not isinstance(source, dict):
        raise ValidationError("source must be a mapping")
    unknown = source.keys() - {"buffer", "file_path", "file_name"}
    if unknown:
        raise ValidationError(f"Unknown source fields: {', '.join(sorted(unknown))}")
    if ("buffer" in source) == ("file_path" in source):
        raise ValidationError("source must contain exactly one of buffer or file_path")
    if "buffer" in source:
        file_name = source.get("file_name")
        if not isinstance(file_name, str) or not file_name:
            raise ValidationError("file_name is required when uploading a buffer")
        buffer = source["buffer"]
        if not isinstance(buffer, (bytes, bytearray, memoryview)):
            raise ValidationError("buffer must contain bytes")
        return bytes(buffer), file_name
    file_path = source.get("file_path")
    if not isinstance(file_path, (str, os.PathLike)) or not file_path:
        raise ValidationError("file_path is required")
    try:
        with open(file_path, "rb") as handle:
            buffer = handle.read()
    except OSError as err:
        raise ValidationError(
            "Unable to read upload file", {"file_path": os.fspath(file_path)}
        ) from err
    file_name = source.get("file_name") or os.path.basename(file_path)
    if not isinstance(file_name, str):
        raise ValidationError("file_name must be a string")
    return buffer, file_name


def validate_email(value: Any, name: str = "Email") -> str:
    """Return a syntactically valid email address."""
    if not isinstance(value, str) or not _EMAIL_RE.fullmatch(value):
        raise ValidationError(f"Invalid {name.lower()}", {name.lower(): value})
    return value


def validate_tag_name(name: Any) -> None:
    """Check a tag name using the API's whitespace normalization."""
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Tag name is required")
    if len(" ".join(name.split())) > 64:
        raise ValidationError("Tag name cannot exceed 64 characters")


def build_team_target(team_id: Any) -> dict[str, Any]:
    """Keep null and empty team IDs distinct. Bulk moves require null for no team."""
    if team_id not in (None, "") and (not isinstance(team_id, str) or not team_id.strip()):
        raise ValidationError("team_id must be a team ID, an empty string or None")
    return {"team_id": team_id}


def stats_params(granularity: str, month: str | None) -> dict[str, str]:
    """Build monthly/daily KPI query parameters; daily queries require YYYY-MM."""
    if not isinstance(granularity, str) or granularity not in {"monthly", "daily"}:
        raise ValidationError('granularity must be "monthly" or "daily"')
    if month is not None and (
        not isinstance(month, str) or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month) is None
    ):
        raise ValidationError("month must use YYYY-MM format")
    if granularity == "daily" and month is None:
        raise ValidationError("month is required for daily granularity")
    return {k: v for k, v in {"granularity": granularity, "month": month}.items() if v}


def validate_wait_options(timeout: float, poll_interval: float) -> None:
    """Require finite positive polling durations; raises ValidationError before I/O."""
    for name, value in (("timeout", timeout), ("poll_interval", poll_interval)):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValidationError(f"{name} must be greater than zero")


def build_signer_payload(payload: dict[str, Any], require_full_name: bool) -> dict[str, Any]:
    """Build signer fields, omitting None; updates accept empty contact fields to clear them."""
    if not isinstance(payload, dict):
        raise ValidationError("Signer payload must be a mapping")
    allowed = {"full_name", "email", "whatsapp_phone_number", "government_id"}
    if not require_full_name:
        allowed.add("cancel_previous_links")
        validate_optional_bool(payload.get("cancel_previous_links"), "cancel_previous_links")
    unknown = payload.keys() - allowed
    if unknown:
        raise ValidationError(f"Unknown signer fields: {', '.join(sorted(unknown))}")
    full_name = payload.get("full_name")
    if require_full_name and (not isinstance(full_name, str) or not full_name.strip()):
        raise ValidationError("full_name is required")
    if full_name is not None and (not isinstance(full_name, str) or not full_name.strip()):
        raise ValidationError("full_name must be a non-empty string")
    email = payload.get("email")
    if email is not None and (require_full_name or email != ""):
        validate_email(email)
    phone = payload.get("whatsapp_phone_number")
    if (
        phone is not None
        and (require_full_name or phone != "")
        and (not isinstance(phone, str) or not phone.strip())
    ):
        raise ValidationError("whatsapp_phone_number must be a non-empty string")
    government_id = payload.get("government_id")
    if (
        government_id is not None
        and (require_full_name or government_id != "")
        and (not isinstance(government_id, str) or not government_id.strip())
    ):
        raise ValidationError("government_id must be a non-empty string")
    return clean_params(payload)


def validate_ids(value: Any, name: str) -> list[str]:
    """Require a nonempty list of distinct IDs, preserving the server's order."""
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() for item in value)
        or len(value) != len(set(value))
    ):
        raise ValidationError(f"{name} must be a nonempty list of unique IDs")
    return value


def build_transfer_payload(document_ids: list[str], reason: str) -> dict[str, Any]:
    """Build the pending document selection and reason for handoff or replacement."""
    validate_ids(document_ids, "document_ids")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 255:
        raise ValidationError("reason must contain 1–255 characters")
    return {"document_ids": document_ids, "reason": reason}


def validate_optional_bool(value: Any, name: str) -> None:
    """Reject non-boolean flags, including integers, while allowing omission."""
    if value is not None and not isinstance(value, bool):
        raise ValidationError(f"{name} must be boolean")


def validate_credit_ceiling(value: Any) -> None:
    """Validate an optional finite, nonnegative credit ceiling without changing its value."""
    if value is None:
        return
    message = "max_total_credits must be a finite nonnegative number"
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValidationError(message)
    if isinstance(value, str) and not _NUMBER_RE.fullmatch(value.strip()):
        raise ValidationError(message)
    if _finite_decimal(value, message) < 0:
        raise ValidationError(message)


def idempotency_headers(key: str | None) -> dict[str, str]:
    """Build an optional idempotency header without allowing header control characters."""
    if key is None:
        return {}
    if not isinstance(key, str) or not key.isascii() or not key.isprintable() or key != key.strip():
        raise ValidationError("idempotency_key must be printable ASCII without surrounding spaces")
    return {"Idempotency-Key": key}


def normalize_expand(expand: str | list[str] | None, allowed: frozenset[str]) -> str | None:
    """Normalize supported expansions to the comma-separated query value."""
    if expand is None:
        return None
    values = expand.split(",") if isinstance(expand, str) else expand
    if not isinstance(values, list) or not values:
        raise ValidationError("expand must name at least one supported expansion")
    if any(not isinstance(value, str) or value.strip() not in allowed for value in values):
        raise ValidationError("expand contains an unsupported expansion")
    return ",".join(value.strip() for value in values)


def validate_signer_methods(verification: Any, notifications: Any, embedded: Any = None) -> None:
    """Validate the coupled verification and single notification channel."""
    if verification is not None and (
        not isinstance(verification, str) or verification not in VERIFICATION_METHODS
    ):
        raise ValidationError("Invalid signer verification_method")
    if notifications is not None:
        # An empty list asks the API to infer the channel from verification_method.
        if (
            not isinstance(notifications, list)
            or len(notifications) > 1
            or any(
                not isinstance(item, str) or item not in NOTIFICATION_METHODS
                for item in notifications
            )
        ):
            raise ValidationError("notification_methods must contain at most one Email or Whatsapp")
        if (
            notifications
            and verification in {"Email", "Whatsapp"}
            and notifications != [verification]
        ):
            raise ValidationError("notification_methods must match the verification_method")
    validate_optional_bool(embedded, "embedded")
    if embedded and verification not in {None, "Email", "Whatsapp"}:
        raise ValidationError("embedded signers require Email or Whatsapp verification")


def validate_signer_capacity(value: Any) -> None:
    """Check a certificate capacity. Omission or null means plain signing."""
    if value is not None and (not isinstance(value, str) or value not in SIGNER_CAPACITIES):
        raise ValidationError("Invalid signer sign_as capacity")


def validate_hidden_signers(payload: dict[str, Any], signers: list[dict[str, Any]]) -> None:
    """Check ``hide_signers``/``hide_signer_count`` against each other and the signers."""
    for flag in ("hide_signers", "hide_signer_count"):
        validate_optional_bool(payload.get(flag), flag)
    if payload.get("hide_signer_count") and not payload.get("hide_signers"):
        raise ValidationError("hide_signer_count requires hide_signers")
    if payload.get("hide_signers") and any(
        signer.get("verification_method") == "DigitalCertificate" for signer in signers
    ):
        raise ValidationError("hide_signers cannot be used with DigitalCertificate signers")


def validate_reminder(value: Any) -> None:
    """Validate the optional automatic e-mail reminder frequency (``None`` means none)."""
    if value is not None and (not isinstance(value, str) or value not in REMINDER_FREQUENCIES):
        raise ValidationError('reminder must be "daily", "weekly" or None')


def validate_decline_reason(value: Any) -> str:
    """Validate the required decline reason shared by single and bulk declines."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("Decline reason is required")
    if len(value) > 2000:
        raise ValidationError("Decline reason must be 2000 characters or fewer")
    return value


def validate_boolean_preferences(preferences: Any, allowed: frozenset[str]) -> None:
    """Validate a partial notification preference map before sending it."""
    if not isinstance(preferences, dict):
        raise ValidationError("Notification preferences must be a mapping")
    if not preferences:
        raise ValidationError("At least one notification preference is required")
    for code, enabled in preferences.items():
        if code not in allowed:
            raise ValidationError("Unknown notification preference")
        if not isinstance(enabled, bool):
            raise ValidationError("Notification preference must be boolean")
