from __future__ import annotations

from typing import Any, cast

from ..types import (
    NOTIFICATION_PREFERENCE_CODES,
    PUSH_PREFERENCE_CODES,
    NotificationPreferenceCode,
    PushPreferenceCode,
)
from ..utils import stats_params, validate_boolean_preferences
from .base import BaseResource


class UserResource(BaseResource):
    """Authenticated-user endpoints under ``/users/self``.

    The documented complete user payload is::

        {"id": "user-id", "name": "Example User", "email": "user@example.com",
         "telephone": null, "government_id": null, "is_email_verified": true,
         "has_accepted_terms": true, "language": "en",
         "is_password_set": true, "is_mfa_enabled": false,
         "created_at": "2026-06-03T03:54:16Z", "to_be_deleted_at": null}
    """

    def me(self) -> dict[str, Any]:
        """``GET /users/self`` — return the authenticated user.

        Returns ``user`` and the user's ``accounts``. The user's ``is_mfa_enabled``
        records their own setting. Each workspace sets its own ``require_mfa``
        login policy. Older direct user objects also pass through unchanged.

        Request body: none. OAuth tokens receive ``403``; use
        :meth:`~assinafy.resources.oauth.OAuthResource.userinfo` for OAuth identity.

        Example response (``data`` envelope unwrapped)::

            {"user": {"id": "user-id", "name": "Example User", "email": "user@example.com",
                      "telephone": null, "government_id": null, "is_email_verified": true,
                      "has_accepted_terms": true, "language": "en",
                      "is_password_set": true, "is_mfa_enabled": false,
                      "created_at": "2026-06-03T03:54:16Z", "to_be_deleted_at": null},
             "accounts": [{"resource": "account", "id": "account-id", "name": "Acme Inc.",
                           "primary_color": "aabbcc", "secondary_color": "112233",
                           "notification_sender_type": "User", "require_mfa": false,
                           "roles": ["owner"], "is_delete_allowed": true,
                           "created_at": "2026-06-03T03:54:16Z"}]}

        ``language`` is ``"pt-BR"``, ``"en"`` or null until the user chooses one.
        """
        return self._call_dict("Failed to fetch current user", lambda: self._http.get("users/self"))

    def stats(
        self,
        granularity: str = "monthly",
        month: str | None = None,
    ) -> list[dict[str, Any]]:
        """``GET /users/self/stats`` — return cross-account KPI rows.

        The response uses the complete KPI-row shape documented by
        :meth:`~assinafy.resources.accounts.AccountResource.stats`.

        Request body: none. OAuth tokens receive ``403``; use
        :meth:`~assinafy.resources.accounts.AccountResource.stats` for the
        connected workspace instead.

        Example response (``data`` envelope unwrapped)::

            [{"period": "2026-06", "documents_uploaded": 42,
              "documents_sent": 37, "signature_requests": 61,
              "signature_requests_notification_email": 55,
              "signature_requests_notification_whatsapp": 18,
              "signature_requests_verification_email": 48,
              "signature_requests_verification_whatsapp": 6,
              "signature_requests_verification_digital_certificate": 4,
              "signature_requests_viewed": 44,
              "signature_requests_completed": 52,
              "documents_certified": 30}]

        Query: ``granularity=monthly`` (default), or
        ``granularity=daily&month=2026-06``; ``month`` uses ``YYYY-MM``.
        """
        params = stats_params(granularity, month)
        return self._call_plain_list(
            "Failed to fetch user stats",
            lambda: self._http.get("users/self/stats", params=params),
        )

    def notification_preferences(self) -> dict[NotificationPreferenceCode, bool]:
        """``GET /users/self/notification-preferences`` — return all preferences.

        Complete unwrapped response::

            {"DocumentCompleted": true, "SignerDeclined": true,
             "DocumentCancelled": true, "DocumentAboutToExpire": true,
             "DocumentExpired": true, "DocumentExpirationReset": true,
             "DocumentProcessingFailed": true,
             "TemplateProcessingFailed": true, "SignerWhatsappFailed": true,
             "SignerEmailFailed": true,
             "ContractRenewalNotice": true, "ContractExpiring": true,
             "ContractExpired": true, "ContractRenewed": true,
             "PlanLimitNear": true, "PlanLimitReached": true}

        SignerEmailFailed reports an undeliverable signature invitation.
        PlanLimitNear and PlanLimitReached control monthly emails to Free
        workspace owners approaching or reaching their document limit.
        Request body: none. Third-party OAuth applications receive ``403``
        regardless of scope; these preferences are personal user settings.
        """
        return cast(
            dict[NotificationPreferenceCode, bool],
            self._call_dict(
                "Failed to fetch notification preferences",
                lambda: self._http.get("users/self/notification-preferences"),
            ),
        )

    def update_notification_preferences(
        self,
        preferences: dict[NotificationPreferenceCode, bool],
    ) -> dict[NotificationPreferenceCode, bool]:
        """``PUT /users/self/notification-preferences`` — merge a partial map.

        Send one or more of the keys documented by
        :meth:`notification_preferences`; values must be booleans. Omitted keys
        keep their values. The request is the supplied partial map; the
        response is the complete map shown by
        :meth:`notification_preferences`.

        Example response (``data`` envelope unwrapped)::

            {"DocumentCompleted": true, "SignerDeclined": true,
             "DocumentCancelled": true, "DocumentAboutToExpire": true,
             "DocumentExpired": true, "DocumentExpirationReset": true,
             "DocumentProcessingFailed": true,
             "TemplateProcessingFailed": true, "SignerWhatsappFailed": true,
             "SignerEmailFailed": true,
             "ContractRenewalNotice": true, "ContractExpiring": false,
             "ContractExpired": true, "ContractRenewed": true,
             "PlanLimitNear": true, "PlanLimitReached": true}

        Example JSON request: ``{"ContractExpiring": false}``.
        Third-party OAuth applications receive ``403`` regardless of scope;
        changes apply to the user across all their workspaces.
        """
        validate_boolean_preferences(preferences, NOTIFICATION_PREFERENCE_CODES)
        return cast(
            dict[NotificationPreferenceCode, bool],
            self._call_dict(
                "Failed to update notification preferences",
                lambda: self._http.put("users/self/notification-preferences", json=preferences),
            ),
        )

    def push_preferences(self) -> dict[PushPreferenceCode, bool]:
        """``GET /users/self/push-preferences`` — read phone push alert settings.

        No request body. Independent of email settings; third-party OAuth
        applications receive 403. All keys default to true; new keys may be
        added. Response::

            {"SignerViewed": true, "SignerSigned": true, "DocumentCompleted": true,
             "SignerDeclined": true, "DocumentAboutToExpire": true,
             "DocumentExpired": true, "SignerIdentityReviewRequired": true,
             "SignerWhatsappFailed": true}
        """
        return cast(
            dict[PushPreferenceCode, bool],
            self._call_dict(
                "Failed to fetch push preferences",
                lambda: self._http.get("users/self/push-preferences"),
            ),
        )

    def update_push_preferences(
        self, preferences: dict[PushPreferenceCode, bool]
    ) -> dict[PushPreferenceCode, bool]:
        """``PUT /users/self/push-preferences`` — merge phone push alert settings.

        Example JSON: ``{"SignerViewed": false}``. Send one or more keys from
        :meth:`push_preferences`, with boolean values. Omitted keys retain their
        values. Returns the complete eight-key map shown there. Changes affect
        this user's push notifications across workspaces; email settings stay
        unchanged. Third-party OAuth applications receive 403.
        """
        validate_boolean_preferences(preferences, PUSH_PREFERENCE_CODES)
        return cast(
            dict[PushPreferenceCode, bool],
            self._call_dict(
                "Failed to update push preferences",
                lambda: self._http.put("users/self/push-preferences", json=preferences),
            ),
        )
