"""Public type aliases and the ``Logger`` protocol.

These mirror the documented enums at https://api.assinafy.com.br/v1/docs and
are kept here so consumers can import them directly: ``from assinafy import
DocumentStatus``.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, get_args

DocumentStatus = Literal[
    "uploading",
    "uploaded",
    "metadata_processing",
    "metadata_ready",
    "pending_signature",
    "pending_identity_review",
    "expired",
    "certificating",
    "certificated",
    "rejected_by_signer",
    "rejected_by_user",
    "failed",
]

DocumentRetentionPeriod = Literal["P3M", "P6M", "P12M", "P24M", "P60M"]
DOCUMENT_RETENTION_PERIODS = frozenset(get_args(DocumentRetentionPeriod))

DocumentArtifactName = Literal["original", "certificated", "certificate-page", "pades", "bundle"]
DOCUMENT_ARTIFACT_NAMES = frozenset(get_args(DocumentArtifactName))

AssignmentMethod = Literal["virtual", "collect"]
ASSIGNMENT_METHODS = frozenset(get_args(AssignmentMethod))

ContractStatus = Literal["draft", "active", "expired", "terminated"]
CONTRACT_STATUSES = frozenset(get_args(ContractStatus))

ContractRelationType = Literal["amendment", "renewal", "termination"]
CONTRACT_RELATION_TYPES = frozenset(get_args(ContractRelationType))

ReminderFrequency = Literal["daily", "weekly"]
REMINDER_FREQUENCIES = frozenset(get_args(ReminderFrequency))

TeamVisibility = Literal["team", "sender"]
TEAM_VISIBILITIES = frozenset(get_args(TeamVisibility))

VerificationMethod = Literal["Email", "Whatsapp", "DigitalCertificate", "IdDocumentFaceMatchBasic"]
VERIFICATION_METHODS = frozenset(get_args(VerificationMethod))

NotificationMethod = Literal["Email", "Whatsapp"]
NOTIFICATION_METHODS = frozenset(get_args(NotificationMethod))

OAuthScope = Literal[
    "documents:read",
    "documents:write",
    "templates:read",
    "templates:write",
    "account:read",
    "webhooks:write",
    "teams:read",
    "teams:write",
    "openid",
    "profile",
    "email",
    "offline_access",
]
OAUTH_SCOPES = frozenset(get_args(OAuthScope))

OAuthGrantType = Literal[
    "authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:token-exchange"
]

OAuthTokenTypeHint = Literal["access_token", "refresh_token"]
OAUTH_TOKEN_TYPE_HINTS = frozenset(get_args(OAuthTokenTypeHint))

WebhookEventType = Literal[
    "document_contract_updated",
    "document_contract_renewal_notice",
    "document_contract_expiring",
    "document_contract_expired",
    "document_contract_renewed",
    "document_contract_terminated",
    "document_contract_amended",
    "document_contract_amendment_updated",
    "document_uploaded",
    "document_metadata_ready",
    "document_prepared",
    "assignment_created",
    "document_ready",
    "signature_requested",
    "signature_reminder_sent",
    "signature_request_delivery_failed",
    "signature_request_delivered",
    "signature_request_opened",
    "signer_created",
    "signer_email_verified",
    "signer_whatsapp_verified",
    "signer_identity_verified",
    "signer_identity_verification_failed",
    "signer_identity_review_required",
    "signer_identity_review_approved",
    "signer_identity_review_rejected",
    "signer_data_confirmed",
    "signer_viewed_document",
    "document_approved",
    "approval_rejected",
    "signer_handoff",
    "signer_replaced",
    "signer_signed_document",
    "signer_rejected_document",
    "user_rejected_document",
    "document_expiring",
    "document_expired",
    "document_processing_failed",
    "template_created",
    "template_processed",
    "template_processing_failed",
]

SignerReference = str | dict[str, Any]

SignerCapacity = Literal[
    "Sign",
    "Approve",
    "Acknowledge",
    "Party",
    "Witness",
    "Intervening",
    "Receipt",
    "IssuerEndorserGuarantor",
    "IssuerEndorserGuarantorSurety",
    "Surety",
    "PartySurety",
    "JointDebtor",
    "PartyJointDebtor",
    "ContractingParty",
    "ContractedParty",
    "Landlord",
    "Tenant",
    "Buyer",
    "Seller",
    "AttorneyInFact",
    "LegalRepresentative",
    "Employer",
    "Employee",
]
SIGNER_CAPACITIES = frozenset(get_args(SignerCapacity))

_WorkspaceEmailEvent = Literal[
    "ContractRenewalNotice",
    "ContractExpiring",
    "ContractExpired",
    "ContractRenewed",
    "DocumentCompleted",
    "SignerDeclined",
    "DocumentCancelled",
    "DocumentAboutToExpire",
    "DocumentExpired",
    "DocumentExpirationReset",
    "DocumentProcessingFailed",
    "TemplateProcessingFailed",
    "SignerWhatsappFailed",
    "SignerEmailFailed",
]
NotificationPreferenceCode = Literal[_WorkspaceEmailEvent, "PlanLimitNear", "PlanLimitReached"]
NOTIFICATION_PREFERENCE_CODES = frozenset(get_args(NotificationPreferenceCode))

PushPreferenceCode = Literal[
    "SignerViewed",
    "SignerSigned",
    "DocumentCompleted",
    "SignerDeclined",
    "DocumentAboutToExpire",
    "DocumentExpired",
    "SignerIdentityReviewRequired",
    "SignerWhatsappFailed",
]
PUSH_PREFERENCE_CODES = frozenset(get_args(PushPreferenceCode))

NotificationPolicyCode = Literal[_WorkspaceEmailEvent, PushPreferenceCode]
NOTIFICATION_POLICY_CODES = frozenset(get_args(NotificationPolicyCode))


class Logger(Protocol):
    """Structural type for ``logger`` on :class:`~assinafy.client.AssinafyClient`.

    Any object exposing ``debug``/``info``/``warning``/``error`` methods that
    accept ``(message, context)`` qualifies. The stdlib ``logging.Logger`` is
    *not* a drop-in match because its methods don't take a dict context; wrap
    it with a thin adapter if you want to forward through.
    """

    def debug(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def info(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def warning(self, message: str, context: dict[str, Any] | None = None) -> None: ...
    def error(self, message: str, context: dict[str, Any] | None = None) -> None: ...
