# Assinafy Python SDK

*[Leia em português](README.md) · English*

Python SDK for the [Assinafy API](https://api.assinafy.com.br/v1/docs) — the
Brazilian electronic-signature platform.

The SDK is synchronous, built on `httpx`, and provides the Assinafy API resources: accounts, users, OAuth,
documents, signers, signer documents, assignments, field definitions,
templates, tags, teams, contracts, envelopes, scheduled sends, embedded signing, and webhooks. Every public method names the verb and path it
calls and documents its request body and unwrapped response; shared resource
shapes are documented once and referenced by the methods that return them.

- [Requirements](#requirements)
- [Installation](#installation)
- [Authentication](#authentication)
  - [Client configuration](#client-configuration)
- [Quick start](#quick-start)
- [Signer verification methods](#signer-verification-methods)
  - [ICP-Brasil digital certificate (A1/A3)](#icp-brasil-digital-certificate-a1a3)
- [The signing lifecycle](#the-signing-lifecycle)
  - [1. Prepare the signers](#1-prepare-the-signers)
  - [2. Upload the document](#2-upload-the-document)
  - [3. Estimate the cost](#3-estimate-the-cost)
  - [4. Request the signatures](#4-request-the-signatures)
  - [Approval, handoff and replacement](#approval-handoff-and-replacement)
  - [5. The signer's side](#5-the-signers-side)
  - [6. Track progress](#6-track-progress)
  - [7. Download the signed document](#7-download-the-signed-document)
  - [Starting from a template instead](#starting-from-a-template-instead)
- [Document retention](#document-retention)
- [Envelopes and embedded signing](#envelopes-and-embedded-signing)
- [Scheduled sends and document follow-up](#scheduled-sends-and-document-follow-up)
- [Contract lifecycle management (CLM)](#contract-lifecycle-management-clm)
- [OAuth for marketplace applications](#oauth-for-marketplace-applications)
  - [1. Register the application](#1-register-the-application)
  - [2. Send the user to Assinafy](#2-send-the-user-to-assinafy)
  - [3. Handle the callback and exchange the code](#3-handle-the-callback-and-exchange-the-code)
  - [4. Call the API](#4-call-the-api)
  - [5. Refresh and disconnect](#5-refresh-and-disconnect)
  - [Discovery and OpenID Connect](#discovery-and-openid-connect)
  - [OAuth checklist](#oauth-checklist)
- [Resource reference](#resource-reference)
  - [Accounts](#accounts)
  - [Current user](#current-user)
  - [Documents](#documents)
  - [Templates](#templates)
  - [Tags](#tags)
  - [Teams](#teams)
  - [Signers](#signers)
  - [Assignments](#assignments)
  - [OAuth](#oauth)
  - [Signer documents](#signer-documents)
  - [Field definitions](#field-definitions)
  - [Webhooks](#webhooks)
- [Query parameters](#query-parameters)
- [Response payloads](#response-payloads)
- [Errors](#errors)
- [Environments](#environments)
- [Development](#development)
- [License](#license)

## Requirements

- Python 3.10+; prefer actively maintained Python 3.15 for production.
  Python has no LTS edition; 3.10 remains accepted for compatibility.
- `httpx` (installed automatically)
- TLS 1.2 or newer: the client refuses TLS 1.0 and 1.1

## Installation

```bash
pip install assinafy
```

## Authentication

Integrations authenticate with credentials created beforehand: a workspace API
key (created in the Assinafy app under *My Account → API*) or an OAuth 2.1 access
token obtained through [`client.oauth()`](#oauth-for-marketplace-applications).
`api_key` is sent as the documented `X-Api-Key` header; `token` sends
`Authorization: Bearer <token>`. If both are provided, the API key takes precedence.

```python
client = AssinafyClient(api_key="k_xxx", account_id="acc_xxx")
client = AssinafyClient(token=oauth_tokens["access_token"], account_id="acc_xxx")
```

The SDK withholds both credentials on routes whose published security is
public or signer-access-code-only, so an API key is never sent to an endpoint
that does not expect one. Every outbound request uses
`User-Agent: Assinafy-Python-SDK/v<package-version>`.

Unauthenticated clients are allowed, for public and signer-access-code
endpoints:

```python
public_client = AssinafyClient()
```

There are three ways to authenticate, and which one you want depends on whose
workspace you are acting on:

| Mode | Sent as | Use it when |
| --- | --- | --- |
| API key | `X-Api-Key` | you automate **your own** workspace — recommended for back ends |
| Signer access code | `signer-access-code` query parameter | you drive the signer-facing endpoints |
| OAuth 2.1 + PKCE | `Authorization: Bearer` | you build an app that **other people** connect to their own workspace — see [OAuth for marketplace applications](#oauth-for-marketplace-applications) |

### Client configuration

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `api_key` | str | None | Sent as `X-Api-Key`. |
| `token` | str | None | Sent as `Authorization: Bearer <token>`. |
| `account_id` | str | None | Default workspace/account ID for account-scoped methods. |
| `base_url` | str | `https://api.assinafy.com.br/v1` | API base URL. |
| `webhook_secret` | str | None | Webhook endpoint signing secret (`whsec_...`) used by `client.webhook_verifier`. |
| `timeout` | float | `30.0` | Request timeout in seconds. |
| `logger` | object | no-op | Object with `debug/info/warning/error` methods. |

`base_url` must carry only scheme, host, port, and path — the
constructor rejects a URL that embeds credentials (`https://user:pass@host/v1`,
which would silently replace your API key or token with HTTP Basic auth) or
that carries a query string or fragment (which would glue the request path into
the wrong URL component). Plaintext `http://` is rejected for every non-loopback
host, because API keys, bearer tokens, signer access codes and OAuth client
secrets would otherwise travel unencrypted; the loopback interface is the only
place plaintext is safe. Point local and mock servers at `localhost`/`127.0.0.1`.

The client is a context manager and holds an HTTP connection pool; use `with`
or call `close()` when you are finished.

For English API messages set `client.get_http_client().headers["Accept-Language"] = "en"`.
Use `"pt-BR"` for Brazilian Portuguese. Field names, values and error codes
stay the same. Email and push use the recipient's language preference.
WhatsApp messages are in Brazilian Portuguese.

## Quick start

`upload_and_request_signatures` runs the common case end to end:

```python
import os
from assinafy import AssinafyClient

with AssinafyClient(
    api_key=os.environ["ASSINAFY_API_KEY"],
    account_id=os.environ["ASSINAFY_ACCOUNT_ID"],
    webhook_secret=os.environ.get("ASSINAFY_WEBHOOK_SECRET"),
) as client:
    result = client.upload_and_request_signatures(
        source={"file_path": "./contract.pdf"},
        signers=[
            {"full_name": "John Doe", "email": "john@example.com"},
            {"full_name": "Jane Smith", "email": "jane@example.com"},
        ],
        message="Please sign this contract",
    )

    print(result["document"]["id"])
```

It chains three calls — upload, create each signer, create the assignment — and
is **not transactional**: a failure partway through does not roll back what
already succeeded. It also accepts `wait_timeout` / `wait_poll_interval` to
override the default document-readiness poll. Phone-only signers use WhatsApp
verification and notification, which requires account availability and consumes
credits; use `assignments.estimate_cost()` when the cost must be known before
sending.

When you need explicit IDs, cost control, or cleanup, drive the same lifecycle
through the individual resources instead — that is what the next section walks
through.

## Signer verification methods

Set per signer through `verification_method` when you create the assignment.
Verification and notification are **coupled**: send one, both, or neither — the
missing side is inferred, and sending neither defaults both to `Email`.

| Method | How it works | Cost per signer |
| --- | --- | --- |
| `Email` *(default)* | A one-time code (OTP) by email, required before signing | Free |
| `Whatsapp` | A one-time code (OTP) over WhatsApp | Verification free; notification pricing and availability depend on the plan: use an estimate |
| `DigitalCertificate` | The signer signs with their **own ICP-Brasil certificate (A1/A3)** through the Web PKI browser extension, producing a qualified **PAdES** signature | 0.45 credits per signer (in an envelope, per document signed) plus its notification: use an estimate |
| `IdDocumentFaceMatchBasic` | Government ID photo, face match and liveness through a hosted verification session; requires the account feature and a valid CPF in `government_id` | Per-signer fee, plus its notification; use the cost estimate |

Allowed pairings: `Email` → notify by `Email`; `Whatsapp` → notify by
`Whatsapp`; `DigitalCertificate` and `IdDocumentFaceMatchBasic` → notify by `Email` **or** `Whatsapp`. Only one
notification method per signer, and an invalid pairing raises `ValidationError` before sending a request.

Email recipients with a confirmed Assinafy account can also sign email-verified
requests from their account. That path skips the emailed code and the
`signer_email_verified` event. Track completion with `signer_signed_document`.

### ICP-Brasil digital certificate (A1/A3)

Requires the **Digital Certificate** feature on the account (Standard and Pro
plans), a CPF or CNPJ in the signer's `government_id`, and exactly **one
certificate signer per signing step**. A CPF requires that person's own
certificate (an e-CPF, or an e-CNPJ naming them as legal representative); a CNPJ
requires the company's e-CNPJ.

```python
signer = client.signers.update(signer["id"], {"government_id": "<signer-cpf-or-cnpj>"})

estimate = client.assignments.estimate_cost(document["id"], {
    "method": "virtual",
    "signers": [{"verification_method": "DigitalCertificate",
                 "notification_methods": ["Email"]}],
})

client.assignments.create(document["id"], {
    "method": "virtual",
    "signers": [{
        "id": signer["id"],
        "step": 1,
        "verification_method": "DigitalCertificate",
        "notification_methods": ["Email"],
    }],
})
```

Before the signer can open the assignment they must confirm their identity data
**and** accept the terms — `confirm_data(..., {"has_accepted_terms": True})`
covers both in one call, and confirms the required data before `accept_terms()` is called. Sending
`has_accepted_terms` to `get_for_signer()` is too late to open that gate.

The ordinary signing endpoint **rejects** certificate signers: their signature
is produced by a two-step handshake with the Web PKI browser extension.

Therefore, `DigitalCertificate` requires `method: "virtual"`. A `collect`
assignment contains placed fields, but the certificate flow completes only the
signer's virtual item, so that document could never complete.
`assignments.create()` and `assignments.estimate_cost()` reject the combination
before sending a request with
`ValidationError.errors["code"] == "digital_certificate_requires_virtual_method"`.
A template with placed fields also produces a `collect` assignment, so its
roles cannot use `DigitalCertificate`.

The browser completes the Web PKI operation using the signer's selected certificate.

Both routes are deployed on production, but they are **not**
published as operations in the OpenAPI document, so their request and response
contract is unspecified and this SDK does not call them — drive that step
through the Assinafy-hosted signing flow. Everything around it is covered:
creating the assignment, `confirm_data`, cost estimation, and downloading the
resulting `pades` artifact once the flow completes.

### Biometric identity verification

Use `IdDocumentFaceMatchBasic` in assignment creation or template role assignments;
both cost-estimate methods accept it too. The account must have the ID Document +
Face Match feature, and the signer must have a valid CPF in `government_id`.

```python
estimate = client.assignments.estimate_cost(document_id, {
    "signers": [{"verification_method": "IdDocumentFaceMatchBasic",
                 "notification_methods": ["Email"]}],
})
assignment = client.assignments.create(document_id, {
    "signers": [{"id": signer_id,
                 "verification_method": "IdDocumentFaceMatchBasic",
                 "notification_methods": ["Email"]}],
})

# In the signer session, after obtaining explicit biometric-processing consent:
state = client.signers.identity_verification(signer_access_code)
if state["can_start"] and biometric_consent:
    session = client.signers.start_identity_verification(
        signer_access_code, consent=True,
    )
    capture_url = session["url"]  # Redirect unchanged, including its fragment.
```

`identity_verification()` returns `{"can_start": false, "status": "Pending",
"url": "https://verify.assinafy.com.br/c/session-id#t=example-token",
"expires_at": "2026-10-17T12:00:00Z", "completed_at": null}`.
Starting returns `{"id": "verification-id", "url": "https://verify.assinafy.com.br/c/session-id#t=example-token",
"expires_at": "2026-10-17T12:00:00Z"}`. The URL is a bearer credential: never log it
or store it in the browser. A Pending session's URL can be reopened; only an
Expired session can be replaced. Pending, InReview, Approved, Declined and
Abandoned sessions cannot be restarted. Declined/Abandoned require a new document
and assignment; restarting an expired capture session does not bill again.

The signer continues to confirm data and sign while a verification is InReview.
After all signatures, `pending_identity_review` holds certification until the
account approves every open review. Handle `signer_identity_review_required`
through your webhook receiver, then let an authorized workspace reviewer inspect
the summary and images:

```python
review = client.assignments.identity_verification(document_id, assignment_id, signer_id)
if review["status"] == "InReview" and "face" in review["images"]:
    image_bytes = client.assignments.download_identity_verification_image(
        document_id, assignment_id, signer_id, "face",
    )
# After the workspace reviewer makes a decision:
review = client.assignments.review_identity_verification(
    document_id, assignment_id, signer_id, "Approved", note="Identity confirmed",
)
```

The review summary includes `id`, `status`, `provider`, `verification_method`,
`reason_codes`, `evidence_available`, `expected`, `document`, `matches`, `checks`,
`images`, `ruleset_version`, `evidence_sha256`, `reviewed_by`, `reviewed_at`,
`review_note` and `completed_at`. Evidence can be absent or nullable. A direct
provider approval has its evidence on the `signer_identity_verified` activity.
Images are `document_front`, `document_back`, `document_pdf` and `face`, available
only during InReview; they return raw JPEG/PNG/PDF bytes with no caching and HTTP
404 once decided. Keep evidence out of caches and logs. OAuth apps may read the
summary with `documents:read`; image downloads and review decisions require
workspace API-key credentials and return 403 to OAuth apps.

Decisions are `Approved` or `Rejected`; `note` is optional, at most 2000 characters,
recorded in activity and sent to the provider, never shown to the signer.
Rejection cancels the document as `rejected_by_user` and sends cancellation
notices to signers and copy receivers. Subscribe to `signer_identity_verified`,
`signer_identity_verification_failed`, `signer_identity_review_required`,
`signer_identity_review_approved` and `signer_identity_review_rejected` as needed.

## The signing lifecycle

A document goes from upload to a certified PDF in seven stages. Each stage
below is a real call you can run in order.

```python
import os
from assinafy import AssinafyClient

client = AssinafyClient(
    api_key=os.environ["ASSINAFY_API_KEY"],
    account_id=os.environ["ASSINAFY_ACCOUNT_ID"],
)
```

### 1. Prepare the signers

Signers are workspace-level records, reused across documents. Look one up
before creating a duplicate:

```python
signer = client.signers.find_by_email("signer@example.com")
if signer is None:
    signer = client.signers.create({
        "full_name": "Example Signer",
        "email": "signer@example.com",
    })
```

Creating a signer requires `full_name`. To request a signature, supply the selected
contact channel: `email`, or
`whatsapp_phone_number` in E.164 form (`+5548999990000`). The channel you give
determines how that signer can be verified and notified in stage 4.

### 2. Upload the document

Uploads use the documented multipart shape and are limited locally to PDF, Word
(`.doc`, `.docx`) and OpenDocument text (`.odt`) files up to 25 MB; the API
converts Word and ODT files to PDF and caps documents at 2000 pages:

```python
document = client.documents.upload({"file_path": "./contract.pdf"})
# or, from memory: client.documents.upload({"buffer": pdf_bytes, "file_name": "contract.pdf"})
```

The document lands in `uploaded` status while Assinafy renders page images and
extracts metadata. Wait for that to finish before placing fields or requesting
signatures:

```python
document = client.documents.wait_until_ready(document["id"])
```

`wait_until_ready` polls `documents.get` until the status reaches
`metadata_ready`, `pending_signature`, `pending_identity_review`, or `certificated`;
identity review can still hold certification. After a network error, HTTP 408,
429 or 5xx, the next poll waits at least the requested interval and any longer
`Retry-After` delay, bounded by the remaining timeout. It raises on a
terminal failure status and does not retry a `404`, which waiting can never
resolve. Rename the document here if you need to — the API locks the name once
an assignment exists:

```python
document = client.documents.rename(document["id"], "Service agreement.pdf")
```

### 3. Estimate the cost

Creating an assignment sends real notifications and consumes credits. Price it
first when the cost matters:

```python
estimate = client.assignments.estimate_cost(document["id"], {
    "method": "virtual",
    "signers": [{
        "verification_method": "Email",
        "notification_methods": ["Email"],
    }],
})

if not estimate["has_sufficient_resources"]:
    raise SystemExit(estimate["blocking_reason"])
```

An expiration must be at least one hour ahead and no later than
`2106-02-07T06:28:15Z`. The API reads dates alone as 23:59 UTC and timestamps
without an offset as UTC. Unix seconds are also accepted.

To enforce the price at send time, pass `max_total_credits=estimate["total_credits"]`
as a payload field to assignment creation or template options. The API rejects a
higher current total with 409 `CreditCeilingExceeded` without sending or charging.

Pass the same `signers` list to pricing and creation. Pricing accepts descriptors
without IDs and preserves supplied IDs, steps, embedding and capacities.
Include the exact ID and both capacities to price one contact only once.
Certificate signers must be alone in their step even for estimates.

### 4. Request the signatures

A `virtual` assignment asks each signer for a signature with no field
placement. `step` controls signing order: signers sharing a step sign in
parallel, and the next step is notified once the previous one completes.

```python
from uuid import uuid4

key = str(uuid4())  # Persist this with the document ID before submitting.
assignment = client.assignments.create(document["id"], {
    "method": "virtual",
    "require_signature_image": True,
    "signers": [{
        "id": signer["id"],
        "verification_method": "Email",
        "notification_methods": ["Email"],
        "step": 1,
    }],
    "message": "Please review and sign.",
    "expires_at": "2030-12-31T23:59:59Z",
}, idempotency_key=key)
```

Use printable ASCII without leading or trailing spaces for assignment,
template and envelope keys. The optional `Idempotency-Key` header belongs
to the document for assignment creation and never expires.
After a lost response, repeat the call with the same case-sensitive key to recover
the current assignment. A changed body cannot update it or trigger another
invitation or charge. HTTP 409 `IdempotencyKeyInUse` means the first call is
still running. The SDK makes one attempt per call. An empty key or an OAuth
token without `documents:read` disables replay. Without replay, read the
document before deciding whether to retry. Each document takes one assignment.
HTTP 429 `FreePlanEmailLimit` means the workspace cannot send these invitations
now. Respect `ApiError.retry_after`. `FreePlanEmailLimitExceeded` means they are
more than the whole daily limit: send to fewer signers instead of retrying.

`accounts.create()`, `documents.upload()`, `fields.create()`, `signers.create()`,
`tags.create()` and `teams.create()` take the same keyword. Repeating a key there
returns what the first call created, as it is now. HTTP 404 means it was deleted.
These keys belong to the user, workspace and route.

For a `collect` assignment, start with a processed, unassigned document.
Place reusable fields on specific pages using `entries`.

```python
page = document["pages"][0]
field = client.fields.list()["data"][0]

assignment = client.assignments.create(document["id"], {
    "method": "collect",
    "signers": [{
        "id": signer["id"],
        "verification_method": "Email",
        "notification_methods": ["Email"],
        "step": 1,
    }],
    "entries": [{
        "page_id": page["id"],
        "fields": [{
            "signer_id": signer["id"],
            "field_id": field["id"],
            "display_settings": {
                "left": 69,
                "top": 282,
                "width": 421,
                "height": 45.86,
                "fontSize": 18,
                "fontFamily": "Arial",
                "backgroundColor": "#D5EBFF",
            },
        }],
    }],
})
```

`left`, `top`, `width`, `height`, and `fontSize` are required 150-DPI
page-image pixel values measured from the upper-left corner; width, height, and
font size must be positive and coordinates non-negative. The API does not clamp
out-of-bounds rectangles, so keep the placement inside the page's reported
`width`/`height`. `fontFamily` and `backgroundColor` are optional presentation
metadata.

A placed field can also carry `"field_name": "Job title"` (up to 255 characters)
and `"field_required": False` to replace the definition's name and required flag
on this document only.

`DigitalCertificate` is also accepted as a `verification_method`; see
[ICP-Brasil digital certificate (A1/A3)](#icp-brasil-digital-certificate-a1a3)
for its requirements, its cost, and why the SDK stops short of the signature
handshake itself.

Once the assignment exists you can adjust or re-drive its notifications:

```python
client.assignments.reset_expiration(document["id"], assignment["id"], "2031-01-31T00:00:00Z")
client.assignments.reset_expiration(document["id"], assignment["id"], None)  # clear expiration
client.assignments.estimate_resend_cost(document["id"], assignment["id"], signer["id"])
client.assignments.resend_notification(document["id"], assignment["id"], signer["id"])
client.assignments.whatsapp_notifications(document["id"], assignment["id"])
```

`resend_notification()` sends a real message and charges the notification
channel again; call `estimate_resend_cost()` first when the cost must be known.

`copy_receiver_ids` lists existing signers who receive the signed document
without signing; the legacy `copy_receivers` key is still accepted and sent as
`copy_receiver_ids`. `reminder` (`"daily"`, `"weekly"` or `None`) schedules
automatic reminders and needs that plan feature (403 `PlanRestricted`
otherwise). The `notification_methods` list may
be empty to let the API infer it, and a `collect` assignment may omit `signers`
when every placed field names its owner.

For one contact signing in two capacities, supply two entries in `signers`.

```python
signers = [
    {"id": signer_id, "sign_as": "LegalRepresentative"},
    {"id": signer_id, "sign_as": "AttorneyInFact"},
]
```

Both entries need the exact same ID, verification and notification methods,
step and embed setting. The signer receives one invitation, incurs one charge
and signs once. Each collect field for this person needs its own matching
`sign_as`, with at least one field for each capacity. The certificate and
`documents.signer_capacities()` show both capacities.

### Hide the signers from each other

On paid plans, `"hide_signers": True` keeps each signer from learning about the
others: their messages, signing page and certified copy name no other signer,
approver or copy receiver. The sender is still named and the text of the document
does not change. Approvers and copy receivers still get the whole document, and
people who follow the document are told who declined, even if they also sign it.
Add `"hide_signer_count": True` to hide how many there are as well; the public
verification then answers null counts. `DigitalCertificate` signers cannot take
part. Set both at creation, on assignments, envelopes (every document, including
later additions), scheduled sends and template options. Pricing accepts them and
reports the same refusals without extra cost.

```python
assignment = client.assignments.create(document["id"], {
    "signers": [{"id": buyer_id}, {"id": seller_id}],
    "hide_signers": True,
    "hide_signer_count": True,
})
```

### Approval, handoff and replacement

On a paid plan, use an approval step when a reviewer must clear the document
before anyone signs. Each approver is a distinct workspace contact. Verification
defaults to `Email` and also accepts `Whatsapp`. All reviewers must approve.
Keep at least one signer. The `Approve` signing capacity still requires a
signature, while a reviewer records a decision without signing.

For a new, unassigned document, use the same options for pricing and sending.
Both options are independent. Omit `approvers` to skip review, or omit
`allow_handoff` to disable transfers.

```python
proposal = {
    "method": "virtual",
    "signers": [{"id": signer_id}],
    "approvers": [{"id": reviewer_id, "verification_method": "Email"}],
    "allow_handoff": True,
}
price = client.assignments.estimate_cost(document_id, proposal)
if not price["has_sufficient_resources"]:
    raise RuntimeError(price["blocking_reason"])
assignment = client.assignments.create(
    document_id, {**proposal, "max_total_credits": price["total_credits"]}
)
```

After verification, read the participant's role with the signer access code.
For example, `{"role": "approver", "handoff": null}` identifies a reviewer
who cannot transfer the documents. Let the reviewer choose an action after
viewing the document. Set `reached_end` from the actual scroll position.

```python
workflow = client.signers.workflow(signer_access_code)
if workflow["role"] == "approver":
    if decision == "approve":
        client.signers.approve(signer_access_code, scrolled_to_end=reached_end)
    elif decision == "reject":
        client.assignments.decline(document_id, assignment_id, reason, signer_access_code)
```

Approval sends `scrolled_to_end` in the JSON body. Rejection stops the
document. A 409 on approval means the review is no longer pending.

A verified Email or Whatsapp signer can transfer once when `handoff` is
available. Show the current pending documents and required channels. On
confirmation, send their IDs in order as `pending_ids`. Use
`whatsapp_phone_number` for a WhatsApp recipient.

```python
if workflow["role"] == "signer" and workflow["handoff"] is not None and confirmed:
    client.signers.handoff(
        signer_access_code, document_ids=pending_ids, full_name="Example Recipient",
        email="recipient@example.com", reason="Change of representative",
    )
```

The old pending links expire. Original invitation rates apply. Envelopes take
`allow_handoff` at the top level and transfer all remaining eligible documents
in one invitation. Scheduled sends take the same options as their immediate
counterparts plus `send_at`.

The sender can also choose a replacement from workspace contacts. Preview the
pending documents, channels and credit cost first. Confirm the ordered IDs,
new contact and spending limit before submitting.

```python
preview = client.assignments.preview_replacement(document_id, outgoing_id)
# Show the preview and obtain the sender's confirmation.
if confirmed:
    client.assignments.replace_signer(
        document_id, outgoing_id, document_ids=pending_ids,
        replacement_signer_id=new_contact_id, reason="Change of representative",
        max_total_credits=approved_limit,
    )
```

The outgoing ID goes in the path and the new ID in the JSON `signer_id`.
Both transfer methods require a reason of 1–255 characters. Replacement
preserves existing fields and signatures. A 404 on preview means no pending
participant. On 409, fetch the current workflow or preview and get a new
decision. A closed signer code returns 410. A plan restriction returns 403.

The SDK returns workflow and preview objects unchanged after unwrapping.
The API leaves the detailed transfer scope and preview fields unspecified.
Approval, handoff and replacement return the unwrapped object or `{}` for
an empty array. Track changes through `document_approved`, `approval_rejected`,
`signer_handoff` and `signer_replaced`.

### 5. The signer's side

Signers act with a **signer access code**, not with your API key. The
SDK sends it as the documented `signer-access-code` query parameter and never
attaches your workspace credentials to these routes.

```python
# The signer opens their link and verifies the emailed/WhatsApp code.
client.signers.verify_code(signer_access_code, "123456")
me = client.signers.get_self(signer_access_code)

# Confirm the required data before opening the assignment.
client.signers.confirm_data(
    document["id"],
    signer_access_code,
    {"email": "signer@example.com", "has_accepted_terms": True},
)
view = client.assignments.get_for_signer(signer_access_code)
```

Set `"require_scroll_to_end": True` on an immediate or scheduled assignment to
require the signer to scroll to the end. Read the flag on an open session with
`client.assignments.get_for_signer(signer_access_code, expand="require_scroll_to_end")`.
When required, enable signing only after scrolling to the end, then pass
`scrolled_to_end=True` to `assignments.sign()`. On `signer_documents.sign_multiple()`
this declares that the signer reached the end of every listed document. A missing
declaration returns HTTP 400 with `ScrollToEndRequired`. The certificate records
the declaration. The page cannot establish whether the signer read the text.

Virtual signing submits an empty item list. When `require_signature_image` is
true, a stored signature image is required for both single and bulk signing.
An existing signature counts. HTTP 400 `SignatureMissing` means the signer
needs to supply one before continuing. Upload only an image they provide,
using PNG by default or `content_type="image/jpeg"` for JPEG. For collect,
both `signature` and `initial` are required even without a placed initials field.
Missing initials produce `InitialsMissing`. Certificate signers draw neither.

Set this boolean at creation, after assignment pricing. Omission, `None` or
`False` keeps the default. Set it on the envelope itself to cover every document,
including later additions. Scheduled assignments and envelopes use the same
setting. For templates pass it in the creation options and optionally as
`require_signature_image=True` to `estimate_cost_from_template()`. It adds
no charge.

```python
client.signers.upload_signature(signer_access_code, signature_png, "signature")
# Collect also needs initials.
client.signers.upload_signature(signer_access_code, initials_png, "initial")
```

A collect assignment submits one entry per required field. Signature/initial
items use the stored images; signatureDate uses server time in UTC-3. Omitted
read-only and optional items are filled automatically. A completed signature keeps
its images even if the signer uploads new ones before certification.

Use the empty list for virtual signing. For collect, send the item, field and page
IDs from `view["assignment"]["items"]`. The two examples below are alternatives.

```python
client.assignments.sign(document["id"], assignment["id"], [], signer_access_code)

client.assignments.sign(
    document["id"],
    assignment["id"],
    [
        {"itemId": "item-1", "fieldId": "plan", "pageId": "page-1", "value": "Annual"},
        {"itemId": "item-2", "fieldId": "confirmed", "pageId": "page-1", "value": True},
        {"itemId": "item-3", "fieldId": "quantity", "pageId": "page-1", "value": 2},
    ],
    signer_access_code,
)
```

Declining is the mutually exclusive alternative to signing. Reasons must contain
1–2000 characters and cannot consist only of whitespace:

```python
client.assignments.decline(
    document["id"], assignment["id"], "I do not agree with the terms.", signer_access_code
)
```

A signer with several pending documents can act on all of them at once — see
[Signer documents](#signer-documents).

### 6. Track progress

Webhooks are the reliable channel. An account can register 1 webhook
endpoint, or up to 3 on paid plans; every active endpoint subscribed to an
event receives it. Create a signed endpoint and keep its secret with the rest
of your application secrets:

```python
endpoint = client.webhooks.create_endpoint({
    "url": "https://example.com/webhooks/assinafy",
    "email": "ops@example.com",
    "events": ["document_ready", "signer_signed_document", "signer_rejected_document"],
    "name": "ERP",
    "signing_enabled": True,
})
secret = endpoint["secret"]  # "whsec_..."
```

Signed deliveries follow the [Standard Webhooks](https://www.standardwebhooks.com)
specification. In the receiver, verify the **raw** body and headers before
trusting the event, then deduplicate on the `webhook-id` header:

```python
from assinafy import WebhookVerifier

verifier = WebhookVerifier(os.environ["ASSINAFY_WEBHOOK_SECRET"])

def receive_webhook(request, enqueue_once):
    raw_body = request.get_data()
    if not verifier.verify_delivery(raw_body, request.headers):
        return "Invalid signature", 401

    event = verifier.extract_event(raw_body)
    if event is None:
        return "Invalid event", 400
    if verifier.get_event_type(event) == "document_ready":
        target = verifier.get_event_object(event)
        enqueue_once(request.headers["webhook-id"], target["id"])
    return "", 204
```

Here `enqueue_once` is your application's durable queue operation. Use the
delivery ID as a unique key, then download the document in the worker.
Acknowledge the delivery only after the queue accepts the job.

Polling and the activity log work too:

```python
document = client.documents.get(document["id"])
print(document["status"])
client.documents.activities(document["id"])
```

### 7. Download the signed document

Once every signer has completed, the document reaches `certificated` and its
artifacts become downloadable:

```python
document = client.documents.get(document["id"])
if document["status"] == "certificated":
    signed_pdf = client.documents.download(document["id"], "certificated")
    certificate_page = client.documents.download(document["id"], "certificate-page")
    everything = client.documents.download(document["id"], "bundle")
```

Valid artifacts are `original`, `certificated`, `certificate-page`, `pades`,
and `bundle`. `pades` exists only for documents signed with an ICP-Brasil
certificate. Anyone holding the signature hash can verify a document with no
credentials at all:

```python
AssinafyClient().documents.verify(signature_hash)
```

Keep the returned document, signer, and assignment IDs. Delete only disposable
resources you created, and do so in reverse dependency order.

### Starting from a template instead

When the document layout is fixed, create it from a template and skip stages 2
and 4 — field placement and roles already live on the template. This example
uses a template without placed Editor fields:

```python
templates = client.templates.list({"search": "NDA"})
template = client.templates.get(templates["data"][0]["id"])
roles = [role for role in template["roles"] if role["assignment_type"] != "Editor"]

client.documents.estimate_cost_from_template(
    template["id"],
    [{"role_id": role["id"], "verification_method": "Email"} for role in roles],
)

role_signers = []
for index, role in enumerate(roles, start=1):
    role_signer = client.signers.create({
        "full_name": f"Example Signer {index}",
        "email": f"signer{index}@example.com",
    })
    role_signers.append({
        "role_id": role["id"], "id": role_signer["id"],
        "verification_method": "Email", "notification_methods": ["Email"],
    })

document = client.documents.create_from_template(
    template["id"],
    role_signers,
    {"name": "NDA - John Doe", "message": "Please sign."},
)
```

Template signers take one entry per signing role; copy-receiver entries are optional.
Editor roles use `editor_fields` and are excluded from `signers`. Each entry accepts
an existing `id`, or `email` with optional `name` and `whatsapp_phone_number`;
`id` takes precedence. At most one notification method is allowed. The API checks
steps using template role context; copy-receiver roles ignore `step`.
Creation returns `uploaded` with `assignment: null`; generation and assignment
creation run asynchronously. Wait for `assignment_created` (or
`document_processing_failed`), then call `documents.get(document["id"])`.
`wait_until_ready()` guarantees rendering readiness, not assignment creation. `create_from_template(..., idempotency_key="example-order-001")` safely identifies
one creation per template. Reuse returns the original document even if it failed;
a deleted document returns 404, and an in-progress key returns 409
`IdempotencyKeyInUse`. No retry is automatic. `options` may also carry
`expires_at`, `editor_fields` (`{"field_id": ..., "value": ...}` pairs baked
into the generated document, where the value is text, a number or `True`), and `tags` — tag names that do not exist are
auto-created and merged with the template's default document tags. For a template
with Editor fields, collect an application value for every placed Editor field
from `template["pages"][i]["fields"]`, and send its `field_id` in `editor_fields`.
For example, add `"editor_fields": [{"field_id": editor_field_id, "value": "Agreed terms"}]`
to options once the application has collected that field's value.

## Document retention

Workspace owners can list and restore hidden documents on any plan. Reading
or changing the period, inspecting a document and keeping it require Pro,
Enterprise or an eligible enterprise contract. OAuth applications receive 403.

```python
setting = client.accounts.document_retention()  # {"period": "P12M"} or {"period": None}
state = client.documents.retention(document_id)  # {"deletes_on": "2027-01-08", "kept": False}
page = client.documents.list_hidden({"page": 1, "per_page": 20})
```

`deletes_on` is the announced hiding date or `None`. Call
`client.documents.keep(document_id)` to cancel the notice and exempt the
document permanently. It returns `{"deletes_on": None, "kept": True}`.

Hidden documents appear only in `list_hidden()`, newest first. The default
page size is 20 and the maximum is 100. Use `meta.last_page` to continue.

```json
{
  "data": [
    {"id": "doc", "name": "Agreement.pdf", "hidden_on": "2027-01-08", "erases_on": "2027-02-07"}
  ],
  "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}
}
```

After choosing a row, call `client.documents.restore_hidden(row["id"])`.
Restoration returns the file to its team and keeps it permanently. The response
has the same shape as `keep()`. A visible document stays unchanged. A manual
deletion returns 404. Once erasure starts, restoration returns 410.

**Changing the period affects existing finished documents.** The default is
off. `client.accounts.update_document_retention("P12M")` sends and returns
`{"period": "P12M"}`. Use `P3M`, `P6M`, `P12M`, `P24M` or `P60M` for the number
of calendar months after signing, rejection, cancellation or expiry.
Passing `None` sends `{"period": null}`. Changing or disabling the period
withdraws pending notices. Already hidden documents still need restoration.

- Active owners receive seven days' notice before hiding. Drafts, unfinished
  signatures, identity reviews, pending or failed certification, open envelopes,
  tracked contracts and related instruments are excluded.
- When a fully signed file is hidden, email invitees receive a link to save
  their copy. Erasure follows 30 days later. If plan eligibility lapses,
  erasure pauses and overdue files can be erased as soon as eligibility returns.
- After erasure, `documents.verify(signature_hash)` can still confirm authenticity
  and reports `erased_at`. The signer summary has an empty name and no certified
  copy. Store any required signed artifacts before erasure.

## Envelopes and embedded signing

An envelope groups up to 20 processed, unassigned documents for up to 20 existing
signers. Each document keeps its own assignment, status and signed artifacts.
An envelope uses one document allowance; notifications and biometric checks are
charged once per signer, certificate signatures once per document signed.

```python
payload = {
    "name": "Agreement and annexes",
    "signers": [{"id": signer_id, "verification_method": "Email"}],
    "documents": [
        {"id": document_id, "signer_ids": [signer_id]},
        {"id": annex_id, "signer_ids": [signer_id]},
    ],
}
estimate = client.envelopes.estimate_cost(payload)
if not estimate["has_sufficient_resources"]:
    raise RuntimeError("Insufficient balance to send the envelope")
payload["max_total_credits"] = estimate["total_credits"]
envelope = client.envelopes.create(payload, idempotency_key="example-order-001")
client.envelopes.get(envelope["id"])
client.envelopes.list({"status": "open", "per_page": 20})
client.envelopes.activities(envelope["id"], {"sort": "-id"})
```

Use a new idempotency key for each intended envelope. Reusing a key recovers the
first result regardless of body; an in-progress request returns 409
`IdempotencyKeyInUse`. Spending over the ceiling returns 409
`CreditCeilingExceeded`. No SDK request is automatically retried.

The request supports `message`, `reminder` (`"daily"`/`"weekly"`, a plan
feature), signer settings (`notification_methods`, `embedded`, `sign_as`) and
per-document `method`, `entries`, `expires_at` and `copy_receiver_ids`. Collect
entries use the same page/field geometry as assignments. All signers must appear
on a document; certificate signers are alone on each virtual document. Envelopes
have no signing steps. Limits are 2000 fields and 100 copy receivers in total.
The server checks membership, state and contact availability. Creation, estimation
and adding documents need the Envelopes plan feature. A successful creation does
not guarantee invitation delivery. Inspect assignment `notification_history`.
Even after a successful estimate, creation can return 429 `FreePlanEmailLimit`.
Wait for `ApiError.retry_after` seconds before sending more invitations.

`envelopes.move_to_team(id, team_id)` files the envelope and its documents under a team
(`None` for no team).
`update(id, {"message": None, "document_ids": [...]})` clears the message and
reorders all current documents without sending notices. `add_document(id, entry)`
adds a processed document for existing signers and notifies those signers.
`remove_document(id, document_id)` cancels and removes an open document.
`resend_notification(id, signer_id)` sends one envelope reminder and charges paid
channels. `cancel(id)` returns `[{id, status, cancelled}]`, preserving documents
already signed or closed. `delete(id)` requires all documents closed and leaves
their artifacts intact. `download(id, "bundle")` returns ZIP bytes; original,
certificated, certificate-page and pades are also supported.

Envelope objects return `id`, `name`, nullable `message`, ordered `documents`
(each with id/position/name/status/artifacts/signers), nullable `counts` by
status, `signing_urls`, `created_at`, and `resource` on single-object responses.
Lists return data/meta; `activities()` adds document_id/document_name to each
activity. The full nested request/response shapes are in `EnvelopeResource`.

To embed Email/WhatsApp signing, enable the Embed feature and register exact
parent origins. OAuth applications cannot manage those origins or mint sessions.

```python
client.accounts.add_embed_origin("https://app.example.com")
assignment = client.assignments.create(document_id, {
    "signers": [{"id": signer_id, "verification_method": "Email", "embedded": True}],
})
session = client.assignments.create_embed_session(document_id, assignment["id"], signer_id)
iframe_url = session["url"]
```

Load that URL in an iframe within five minutes; each opening requires a new
session. Session URLs and signer access codes are credentials. The Assinafy page
uses `embed.exchange(token, parent_origin)` once, returning signer_access_code,
signer_id, document_id, verification_method and embed_origins. Calling exchange
before loading the iframe spends its token. A 409 consumes it too; expired or
reused tokens return 410. `parent_origin` takes at most 255 characters and is
recorded, not checked. Minting needs an owner or organizer and allows 30 sessions
per hour for each signer of an assignment. Check the parent message origin against the registered
origin. Embedded and WhatsApp-only signers have a null `signing_urls[].url`. Email links open an invitation-request page, not the document itself. Embedded biometric and
certificate verification are unsupported. For an envelope, a session on one
pending document exposes that signer's remaining documents.

`accounts.list_embed_origins()`, `update_embed_origin(id, origin)` and
`delete_embed_origin(id)` manage the allowlist (at most ten). Origins require
HTTPS without paths, credentials, query or fragment; HTTP is allowed for
localhost/127.0.0.1. Removing the last origin prevents new embed sessions.

## Scheduled sends and document follow-up

Schedule an assignment with its normal creation body plus `send_at`, or an
envelope with its normal envelope body plus `send_at`:

```python
from datetime import datetime, timedelta, timezone

send_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
scheduled = client.scheduled_sends.create_assignment(unassigned_document_id, {
    "send_at": send_at,
    "method": "virtual",
    "signers": [{"id": signer_id, "verification_method": "Email", "sign_as": "Witness"}],
    "message": "Please sign", "max_total_credits": 0,
})
queue = client.scheduled_sends.list({"document_id": unassigned_document_id, "per_page": 20})
# Choose one action: cancel, send now, or leave pending for its scheduled time.
cancelled = client.scheduled_sends.cancel(scheduled["id"])
# sent = client.scheduled_sends.send(scheduled["id"])

scheduled_envelope = client.scheduled_sends.create_envelope({
    "send_at": send_at, "name": "Agreement and appendix",
    "signers": [{"id": signer_id}],
    "documents": [{"id": unassigned_document_id, "signer_ids": [signer_id]}],
})
client.scheduled_sends.cancel(scheduled_envelope["id"])
```

Scheduling returns an unwrapped object:

```json
{"resource": "scheduled_send", "id": "send-id", "type": "assignment",
 "document_ids": ["document-id"], "status": "pending",
 "send_at": "2026-12-01T12:00:00Z", "next_attempt_at": null, "assignment_id": null,
 "envelope_id": null, "failure_reason": null, "created_at": "2026-11-24T12:00:00Z",
 "processed_at": null}
```

`type` is `assignment` or `envelope`; status is `pending`, `processing`, `sent`,
`cancelled` or `failed`. Sent records contain their assignment/envelope ID;
failed records contain a Portuguese `failure_reason`. `processed_at` is nullable.
On a free plan whose daily signer email limit is full, a due send stays `pending`
with `next_attempt_at` set (for up to 7 days after `send_at`), and `send()` answers
429 `FreePlanEmailLimit` with `retry_after`.
Listing returns `{data, meta}` with the same records, newest first, all statuses.
All five methods require `documents:write` for OAuth, including listing.

`send_at` accepts integer Unix seconds or an ISO datetime (missing offset means
UTC), from one hour to 90 days ahead. Each document's expiration must be at least
two hours later. The API checks timing, membership and state; its worker checks
every five minutes. Scheduling reserves no documents or credits and sends nothing.
Creation rules, permissions, balance and prices apply when the request executes.
Only one pending/processing send can contain a document. A failed background send
emails its scheduling member, or active owners if the member left. A refused
manual `send()` stays pending; cancel it to prevent execution later. Only pending
sends can be cancelled or sent now. Scheduling has no idempotency header and the
SDK never retries it automatically; list after an ambiguous network failure.

Assignment creation and estimates accept `sign_as` from the exported
`SignerCapacity` literal: Sign, Approve, Acknowledge, Party, Witness, Intervening,
Receipt, IssuerEndorserGuarantor, IssuerEndorserGuarantorSurety, Surety, PartySurety,
JointDebtor, PartyJointDebtor, ContractingParty, ContractedParty, Landlord, Tenant,
Buyer, Seller, AttorneyInFact, LegalRepresentative, Employer or Employee.
Omitted/null means Sign. A capacity is fixed at creation, printed as the sender's
statement on the certificate, and absent from invitations, signing pages and
webhooks. Template creation and pricing take a capacity per signer role.
Copy receivers ignore it. Envelopes take one capacity per signer, including
on documents added later. Scheduled sends follow the corresponding creation rules.

```python
capacities = client.documents.signer_capacities(document_id)
# [{"signer_id": "signer-id", "sign_as": "Witness"}]
history = client.documents.notification_history(document_id)
# [{"signer_id": "signer-id", "notification_history": [{"event": "signature_request",
#   "status": "sent", "error_code": None, "error_message": None,
#   "sent_at": "2026-11-24T12:00:00Z", "failed_at": None,
#   "delivered_at": None, "opened_at": None}]}]
watchers = client.documents.set_watchers(document_id, [watcher_signer_id])
watchers = client.documents.watchers(document_id)
client.documents.set_watchers(document_id, [])  # Clear all watchers before closure.
estimate = client.envelopes.estimate_resend_cost(envelope_id, signer_id)
# {"total": 0, "breakdown": [], "credit_balance": None, "has_sufficient_credits": True}
```

Capacities/history require `documents:read` for OAuth and return `[]` before
assignment. History status is sent/delivered/opened/failed, with nullable ISO
timestamps; opens/clicks and WhatsApp read receipts are hints, not proof of reading.
Watchers require workspace credentials; OAuth applications receive 403. Up to ten
workspace contacts with email receive a queued completion, decline or expiration
email, with no link or file. Repeated IDs count once. Reads/writes return signer
objects (`id`, `full_name`, `email`, `whatsapp_phone_number`, `government_id`,
`has_accepted_terms`, and optional `resource`). Membership, email and whether the
document has ended are checked by the API. Removed contacts disappear from reads.
Envelope reminder estimates require `documents:write`, send/charge nothing, and
cover all documents with one reminder. They do not check resend eligibility or
rate limits. `breakdown` entries contain `code`, `name`, `cost`.

## Contract lifecycle management (CLM)

`client.contracts` tracks terms on an existing workspace document. Upload the PDF
first, then set its terms; tracking never changes the upload or signing flow.
All standard plans, including Free, support contract tracking. Writes require
this feature. OAuth apps use `documents:read`
for reads and `documents:write` for writes.

```python
document = client.documents.upload({"file_path": "./contract.pdf"})
contract = client.contracts.update(document["id"], {
    "status": "active", "counterparty_name": "Example Company",
    "value": 1200.50, "currency": "BRL",
    "start_date": "2030-01-01", "end_date": "2030-12-31",
    "auto_renew": False, "renewal_term_months": 12, "notice_period_days": 30,
    "metadata": {"department": "sales"},
    "external_references": [{"system": "crm", "id": "contract-1"}],
})
contract = client.contracts.get(document["id"])
contract = client.contracts.update(document["id"], {
    "notice_period_days": 60, "updated_at": contract["updated_at"],
})
page = client.contracts.list({
    "status": "active,expired", "ending_within_days": 45,
    "sort": "end_date", "expand": "document", "page": 1, "per_page": 20,
})
```

The unwrapped contract contains `resource`, `document_id`, `status`,
`counterparty_name`, `counterparty_taxpayer_id`, `value`, `currency`, `start_date`,
`end_date`, `auto_renew`, `renewal_term_months`, `notice_period_days`, `term`,
`owner_id`, `metadata`, `external_references`, `created_at` and `updated_at`.
Single reads include `amendments`; `expand=document` embeds the document in lists.
Dates use `YYYY-MM-DD`; monetary values have at most two decimal places.
Docstrings include full request/response examples and every field's limits.

Only supplied attributes change. In contract payloads, **`None` sends JSON null**:
it clears a term, resets `auto_renew` to false, and resets currency to BRL while a
value exists. External references replace the whole list; `[]` or `None` clears
it. A supplied `updated_at` rejects a stale write with HTTP 409. Re-read and let
the application resolve the conflict. `ApiError.errors` carries the server's
field entries (`field`, `code`, `message`) and `ApiError.code` its refusal code
(`ContractChanged`, `NoContractTerms`...). Missing terms raise 404.

To record a signed amendment, upload a separate document and link it before
requesting its signatures through the normal signing flow:

```python
amendment = client.documents.upload({"file_path": "./amendment.pdf"})
link = client.contracts.update(amendment["id"], {
    "parent_document_id": document["id"], "relation_type": "amendment", "value": 1300,
})
family = client.contracts.related(amendment["id"])
```

Links return `resource: document_contract_amendment`, document and parent IDs,
`document_name`, `relation_type`, `number`, `status`, `document_status`,
`apply_error`, `currency`, `terms`, `changes`, `applied_at`, `created_at`,
`updated_at`. The delta applies only when the instrument is certificated, in
signing order. `renewal` links change only `end_date`/`value`; `termination` links
only `end_date`. Pending links can be edited; `None` drops a delta key and
`parent_document_id: None` unlinks the instrument. Applied links are read-only.

For direct lifecycle changes, use the current term or an explicit later end date
as the renewal guard. The SDK never retries automatically:

```python
contract = client.contracts.get(document["id"])
contract = client.contracts.renew(document["id"], {
    "term": contract["term"], "updated_at": contract["updated_at"],
})
contract = client.contracts.terminate(document["id"], {
    "reason": "Replaced by a new agreement", "updated_at": contract["updated_at"],
})
```

Renewal reopens expired contracts, but refuses terminated ones. An hourly job
uses Brasília calendar days to send renewal notices and 45/30-day expiry
warnings, expire contracts, or advance automatic renewals the day after their
end date. It pauses while the plan lacks tracking and catches up when it returns.
Subscribe to `document_contract_updated`, `document_contract_renewal_notice`,
`document_contract_expiring`, `document_contract_expired`,
`document_contract_renewed`, `document_contract_terminated`,
`document_contract_amended`, `document_contract_amendment_updated`.
Recover missed events by paging `contracts.list({"sort": "-updated_at"})` back to
the last sync. Read history with `documents.activities(document_id,
{"page": 2, "per_page": 20})`; the existing list return type is preserved.
User notification preferences include `ContractRenewalNotice`, `ContractExpiring`,
`ContractExpired`, and `ContractRenewed`.

## OAuth for marketplace applications

Everything above assumes you automate **your own** workspace with an API key. If
you are building a product that **other people connect to their own Assinafy
workspace**, do not ask them for their API key: run the OAuth 2.1
authorization-code flow with PKCE and receive a token limited to what they
approved, for the one workspace they picked, that they can switch off at any
time.

| | API key | OAuth |
| --- | --- | --- |
| Acts on | **your own** workspace | **someone else's** workspace, with their permission |
| Can do | everything your account can do | only what the user approved |
| The user can switch it off | no | yes, at any time |

Application registration and consent use production; configure the client
with the base URL of the environment receiving the token.

The resource is a factory rather than an attribute, because an OAuth application
has credentials of its own:

```python
import os
from assinafy import AssinafyClient

# A credential-free client is enough for the whole flow up to the exchange.
oauth = AssinafyClient().oauth(
    os.environ["ASSINAFY_OAUTH_CLIENT_ID"],
    os.environ.get("ASSINAFY_OAUTH_CLIENT_SECRET"),  # confidential apps only
)
```

The SDK stores no tokens, holds no refresh locks, and renews nothing on its own.
Those are your application's decisions, and the sections below say exactly where
they land.

### 1. Register the application

In the Assinafy app (<https://app.assinafy.com.br>) open **Settings → OAuth applications → New application**. You must own the workspace that will own the
application, and its plan must include OAuth applications.

| Field | What to put |
| --- | --- |
| Name, Description, Logo URL | what users read on the approval screen |
| Redirect URIs | where users return, e.g. `https://myapp.example/oauth/callback`. Must be `https://`, carry no `#`, and is matched **exactly** — `…/callback` and `…/callback/` are different. Register one per environment; for local development use an HTTPS tunnel, because `http://localhost` is not accepted |
| Permissions | the **most** your app will ever request; you can ask for less at connect time, never more |
| Type | **Confidential** if your code runs on a server you control, **Public** if it runs on the user's device. This cannot be changed later |

You receive a `client_id` and, for confidential applications, a `client_secret`
shown once. Store the secret in your server's secret storage; never ship it in
browser code, a mobile app, or a repository.

The scopes:

| Scope | Lets your app |
| --- | --- |
| `documents:read` | read documents, their signers, assignments, activity and webhook history |
| `documents:write` | create documents and send them for signature |
| `templates:read` / `templates:write` | read / change templates |
| `account:read` | read the workspace's profile, theme, logo and webhook endpoints |
| `webhooks:write` | create, change, deactivate and delete the workspace's webhook endpoints |
| `teams:read` / `teams:write` | read / manage the workspace's teams and their members |
| `openid`, `profile`, `email` | identify the user, and read their name and email |
| `offline_access` | receive a refresh token, to keep working while the user is away |

Request the minimum: every permission is another line the user reads before
deciding, and they approve everything or nothing. Billing, workspace membership,
credential management and administration are **never** reachable with an OAuth
token, whatever its scopes.

### 2. Send the user to Assinafy

`start_authorization()` mints a fresh PKCE verifier and `state` (and a `nonce`
when you request `openid`), and returns the URL plus the transaction those later
steps need. It makes no HTTP request.

```python
def connect_workspace(session, redirect):
    start = oauth.start_authorization(
        "https://myapp.example/oauth/callback",
        ["documents:read", "documents:write", "offline_access"],
    )
    session["assinafy_oauth"] = start  # Authenticated server-side session
    return redirect(start["authorization_url"])
```

```python
{
  "authorization_url": "https://auth.assinafy.com.br/oauth/authorize?response_type=code&...",
  "state": "<random per attempt>",
  "code_verifier": "<random per attempt>",
  "code_challenge": "<base64url sha256 of the verifier>",
  "redirect_uri": "https://myapp.example/oauth/callback",
  "issuer": "https://auth.assinafy.com.br",
  "resource": "https://api.assinafy.com.br",
}
```

Call it **once per connection attempt**: a fresh verifier and `state` every time
is the whole protection against one attempt's material being replayed against
another. Keep the return value in the user's authenticated session, not in a
cookie or a URL.

If the `client_id` or `redirect_uri` is wrong the user is not sent back to you at
all — the authorization server shows an error on its own page, because
redirecting to an unverified address would be unsafe. Users stuck on an Assinafy
error page usually means one of those two values is wrong.

### 3. Handle the callback and exchange the code

`handle_callback()` is the security-critical step. It compares `state` and `iss`
in constant time **before** the code is used anywhere, and raises the RFC error
code when the user declined.

```python
from assinafy import ApiError, ValidationError

def oauth_callback(request, session, save_tokens):
    transaction = session.pop("assinafy_oauth", None)
    if transaction is None:
        return "Connection attempt expired", 400
    try:
        code = oauth.handle_callback(request.args, transaction)
    except ValidationError:
        return "Invalid authorization response", 400
    except ApiError as err:
        if str(err) == "access_denied":
            return "You declined the connection", 200
        raise

    tokens = oauth.exchange_code(code, transaction)
    save_tokens(tokens)
    return "Connected", 200
```

Implement `save_tokens` in your application to store the response securely
for the current connection. Keep the tokens on the server. A successful
exchange returns a mapping like this one.

```python
{
  "access_token": "<access-token>",
  "token_type": "Bearer",
  "expires_in": 3600,
  "scope": "documents:read documents:write",
  "refresh_token": "<refresh-token>",   # only with offline_access
  "id_token": "<signed-id-token>",      # only with openid
}
```

The code is single-use and expires **60 seconds** after approval, so exchange it
server-side and immediately. Read the returned `scope` instead of assuming every
requested permission was granted; `offline_access` is a request-time signal and
never appears there.

OAuth responses are flat JSON — they are the only calls in this API that are not
wrapped in the `{status, message, data}` envelope. On failure, `str(err)` is the
RFC error code (`invalid_grant`, `invalid_client`, `invalid_target`,
`unsupported_grant_type`) and `err.response_data` carries `error_description`, so
branch on the message.

### 4. Call the API

A token belongs to the **one** workspace the user picked. With an OAuth token the
workspace list returns exactly that workspace, so store its ID next to the
tokens:

```python
api = AssinafyClient(token=tokens["access_token"])
workspace_id = api.accounts.list()[0]["id"]

documents = api.documents.list({"per_page": 20}, account_id=workspace_id)
```

Always send the token in `Authorization: Bearer`; as `X-Api-Key` or in the query
string it is refused. Calling any other workspace returns `403`, even one the
same user belongs to — this is the integration mistake we see most often. If your
customer uses several workspaces, connect each one separately and keep tokens per
workspace.

A missing permission answers `403` with a challenge naming it:

```
WWW-Authenticate: Bearer error="insufficient_scope", scope="documents:write", ...
```

Treat that as a prompt to reconnect with that scope added, not as something to
retry. A `403` without that header has another cause: a different workspace, the
user's own role, or an area OAuth tokens can never reach.

### 5. Refresh and disconnect

By default `oauth.refresh(stored_refresh_token)` omits the resource indicator.
To repeat it, pass `resource=transaction["resource"]` from the original grant.
Changing the origin returns `invalid_target`.

Access tokens last **1 hour**. With `offline_access` you renew them without the
user. A refresh token is valid for **30 days**, and every refresh returns a new
one valid for another 30 days: the connection only expires if your app goes 30
days without refreshing, and after that the user has to reconnect.

```python
tokens = oauth.refresh(stored_refresh_token)
save(tokens["refresh_token"])    # before doing anything else with the response
```

> **Every refresh retires the token it used.** A replayed refresh token cannot be
> told apart from a stolen one, so the server ends the whole connection when it
> sees one: every token stops working and the user must connect again. Persist the
> new refresh token before you use the access token, hold one refresh at a time
> per connection, and treat a timeout as "maybe it worked" — re-read what you
> stored instead of retrying with the old token.

When a user disconnects in your product, revoke instead of only deleting your
copy. Revoking the refresh token ends the whole connection:

```python
oauth.revoke(load_saved_refresh_token(), "refresh_token")  # the latest saved token, never a stale copy
delete_saved_tokens()
```

The endpoint answers `200` for every token outcome — revoked, already revoked,
unknown, malformed — so it can never be used to probe whether a token exists, and
success is not evidence the token was real. Only failed client authentication
answers `401`. Users can also revoke your app themselves under **Connected apps**;
handle the resulting `401` by asking them to connect again.

### Discovery and OpenID Connect

Rather than hardcoding endpoints, read them. `protected_resource_metadata()`
(RFC 9728) describes this API and names its authorization server;
`authorization_server_metadata()` (RFC 8414) describes that server. Both live at
their host's origin root, above `/v1`, and are fetched without your workspace
credentials.

```python
resource = oauth.protected_resource_metadata()
server = oauth.authorization_server_metadata(resource["authorization_servers"][0])

start = oauth.start_authorization(
    "https://myapp.example/oauth/callback",
    ["documents:read", "openid", "email"],
    issuer=server["issuer"],
    authorization_endpoint=server["authorization_endpoint"],
)
```

Request `openid` (plus `profile` and/or `email`) to sign users in. Validate the
`id_token` with a maintained OpenID Connect library — RS256, keys at the
server's `jwks_uri`, `iss` equal to the issuer, `aud` equal to your `client_id`,
`exp` in the future, and `nonce` matching the one in your transaction. For the
user's name and email, read the claims rather than the token:

```python
claims = oauth.userinfo(tokens["access_token"])
# {"sub": "...", "name": "Example User", "email": "person@example.com",
#  "email_verified": True}
```

`sub` is the user's stable identifier. `userinfo()` authenticates like any other
API route, so unlike the token endpoints its `401`/`403` arrive in the ordinary
envelope; the SDK drops the client's `X-Api-Key` for this call so a workspace key
can never answer for the wrong identity.

If your framework owns the session material, the PKCE primitives are available
directly:

```python
verifier = OAuthResource.create_code_verifier()   # 43 chars, RFC 7636 grammar
challenge = OAuthResource.code_challenge(verifier)
state = OAuthResource.create_state()
```

### Token exchange for internal services

`exchange_token()` implements RFC 8693 for confidential applications registered
by Assinafy as internal services. Ordinary public and confidential applications
receive `invalid_client`; this grant does not replace marketplace consent.

```python
service = client.oauth(
    os.environ["ASSINAFY_SERVICE_CLIENT_ID"],
    os.environ["ASSINAFY_SERVICE_CLIENT_SECRET"],
)
derived = service.exchange_token(
    subject_access_token,
    resource="https://api.assinafy.com.br",
    scopes=["documents:read"],
)
```

The server issues only access tokens, so the SDK omits `requested_token_type`.
The form body contains `grant_type`, `client_id`, `client_secret`, `subject_token`,
`subject_token_type`, `resource` and optional `scope`. The resource is the API's
HTTPS origin without `/v1`; requested scopes must be a subset of the subject's
scopes. The flat response contains `access_token`, `issued_token_type`,
`token_type`, `expires_in` and `scope`, with no refresh token. Its lifetime cannot
exceed the subject token's lifetime. The derived token belongs to the original
application: revocation using the service's credentials succeeds without
revoking that token.

### OAuth checklist

- A new PKCE verifier and `state` for every connection attempt
- `state` and `iss` checked on your redirect URI — `handle_callback()` does both
- `client_secret` on your server only, never in browser code, a mobile app, or a repository
- The new refresh token saved before use, and one refresh at a time per connection
- `401` handled: refresh, and if that fails, ask the user to reconnect
- The workspace ID stored per connection, and the returned `scope` read
- Every production redirect URI registered, `https://`, and exact
- Only the permissions you need
- Tokens revoked when a user disconnects

New applications are unverified: the approval screen says Assinafy has not
reviewed the app, and it can hold at most **25 active connections**, each one user
in one workspace. The authorize
and token endpoints accept **50 requests per minute per IP** — hitting that
normally means a refresh loop.

## Resource reference

Every method below is covered above in context; this section is the flat index.

### Accounts

```python
accounts = client.accounts.list()
created_account = client.accounts.create("SDK Example Workspace")
created_id = created_account["id"]
created_account = client.accounts.update(
    {"notification_sender_type": "Account"}, created_id
)
created_account = client.accounts.get(created_id)
created_account = client.accounts.update({"name": "SDK Example Updated"}, created_id)
client.accounts.update({"primary_color": "0055ff", "secondary_color": None}, created_id)
theme = client.accounts.theme(created_id)
stats = client.accounts.stats("monthly", account_id=created_id)
daily_stats = client.accounts.stats("daily", "2026-08", account_id=created_id)
logo = client.accounts.upload_logo_details({"file_path": "./logo.png"}, created_id)
logo_bytes = client.accounts.download_logo(created_id)
client.accounts.delete_logo(created_id)

# Delete only the disposable workspace created above.
client.accounts.delete(created_id)
```

`delete()` targets the supplied account ID (or the client's default) and makes
`force` keyword-only so a positional ID can never be mistaken for the force
flag. Use `force=True` only when you intentionally want to cancel that
account's active paid subscription as part of deletion. Creating the account
first and setting `notification_sender_type` with `update()` is supported
across deployed API versions.

`accounts.get(expand="signing_features")` adds plan capability booleans for
DigitalCertificate, VerificationIdDocumentFaceMatchBasic, WhatsappNotification,
Embed and Teams. Other keys may appear. `true` does not bypass contact, balance or
assignment rules. `accounts.usage()` returns plan, documents_renewal_date and
balances.documents/balances.credits (each balance/limit/spent).

`customer()` reads the workspace's billing identity (name, company, email,
taxpayer and registration numbers, phone and `address`), and
`update_customer({"name": "Example Clinic", "address": {"city": "Florianópolis"}})`
changes only the supplied fields.

`notification_policy()` returns editable, owners_receive_all and events;
`update_notification_policy({"events": {"SignerViewed": True}})` merges a partial
policy. Owners may update it; identity-review email remains mandatory even when
its event is disabled. Usage and policy operations refuse third-party OAuth.

`accounts.upload_logo_details()` returns the stored logo's integer `version`,
nullable `mime_type` and nullable `updated_at`. Use `accounts.upload_logo()` for
the same multipart upload with a `None` return.

`accounts.update({"require_mfa": True})` requires two-factor authentication for
workspace members using the dashboard and first-party applications. The owner
must enable it on their own account first (409 `OwnerMfaRequired`). Pass
`False` to disable the policy. API keys and third-party OAuth grants are unaffected.

### Current user

`users.me()` returns `user` and `accounts`. Check the user's `is_mfa_enabled`
separately from each workspace's `require_mfa`. Older deployments may return
the user directly.

```python
user = client.users.me()
stats = client.users.stats("monthly")
preferences = client.users.notification_preferences()
preferences = client.users.update_notification_preferences({
    "DocumentCompleted": True,
    "SignerDeclined": True,
    "SignerEmailFailed": True,
})
```

`update_notification_preferences` merges a partial map; omitted keys keep their
values. The response includes all 16 email preferences. `SignerEmailFailed`
controls alerts about an undeliverable invitation. Owners can enable or
suppress it workspace-wide with
`accounts.update_notification_policy({"events": {"SignerEmailFailed": True}})`.
It is email-only. On the Free plan,
`PlanLimitNear` and `PlanLimitReached` control the owner's monthly emails
when the workspace approaches or reaches its document allowance. Each owner
sets these individually. Push preferences and workspace policies exclude both.
`push_preferences()` and `update_push_preferences({"SignerSigned": True})` use
a separate eight-key map: SignerViewed, SignerSigned, DocumentCompleted,
SignerDeclined, DocumentAboutToExpire, DocumentExpired,
SignerIdentityReviewRequired and SignerWhatsappFailed. The workspace notification policy can suppress an
otherwise enabled preference. These preferences do not register a push device.
Third-party OAuth apps receive 403 on these user endpoints; use `oauth.userinfo()`
for identity and `accounts.stats()` for workspace KPIs.

### Documents

```python
doc = client.documents.upload({"file_path": "./contract.pdf"})
doc = client.documents.upload({"buffer": pdf_bytes, "file_name": "contract.pdf"})
doc = client.documents.upload({"file_path": "./contract.pdf"}, team_id=team_id)

client.documents.statuses()
client.documents.list({"page": 1, "per_page": 20, "tags": "tag-id", "sort": "updated_at"})
client.documents.search({"search": "nda", "status": "metadata_ready"})  # lightweight, compact
client.documents.get(doc["id"])
client.documents.rename(doc["id"], "Service agreement.pdf")  # before signing starts
client.documents.activities(doc["id"])
client.documents.wait_until_ready(doc["id"])
client.documents.download(doc["id"], "certificated")
client.documents.download(doc["id"], "pades")  # ICP-Brasil certificate artifact
client.documents.thumbnail(doc["id"])
client.documents.download_page(doc["id"], page_id)
client.documents.verify(signature_hash)
client.documents.public_info(doc["id"])
# Sends a real token by email; "email" is the only supported channel.
client.documents.send_token(doc["id"], "signer@example.com")
client.documents.list_tags(doc["id"])
client.documents.replace_tags(doc["id"], ["Contracts", "Annual"])
client.documents.append_tags(doc["id"], ["Renewals"])
client.documents.detach_tag(doc["id"], tag_id)
client.documents.cancel(doc["id"])  # stop signing, keep the document and history
client.documents.move_to_team(doc["id"], team_id)  # None files it under no team
client.documents.delete(doc["id"], unassigned_only=True)  # 409 once it was sent
# Unguarded alternative, which also cancels an open document:
# client.documents.delete(doc["id"])
```

`list()` filters on `status`, `method`, `search`, `tags` (comma-separated IDs,
matching documents that carry all of them), and `sort` (`name` or
`updated_at`). `search()` is the compact counterpart, returning documents
without the expanded `assignment`/`pages` fields. `cancel()` moves a document
out for signature or awaiting identity review to `rejected_by_user`, notifying its
signers, and keeps it; `409` `DocumentClosed` once everyone signed and `409`
`EnvelopeOpen` for a document of an open envelope. Deletion is only permitted
while the document is in a deletable status, and cancels an open one first.

`client.documents.search({"expand": "awaiting_certification"})` adds a boolean
to each result. When true, everyone has signed and the document is still
`pending_signature` until certification begins. Wait for `document_ready`
before downloading the certified copy.

Document reads accept `expand="envelope"` or `expand="envelope_id"` (or a list
of both); rename accepts `expand="assignment"`, `expand="pages"`, or both.
`get`, `download`, `thumbnail` and
`download_page` accept keyword `signer_access_code` for signer-authorized reads.
`thumbnail(..., artifact="certificated")` and `download_page(...,
artifact="certificated")` request signed renders with workspace credentials;
a pending render can return 503 with Retry-After.

### Templates

```python
templates = client.templates.list({"search": "NDA", "status": "Ready", "sort": "-updated_at"})
template = client.templates.move_to_team(template_id, team_id)

client.documents.create_from_template(
    template_id,
    [{"role_id": "role-id", "id": signer_id, "verification_method": "Email"}],
    {"name": "NDA - John Doe", "message": "Please sign."},
)

client.documents.estimate_cost_from_template(
    template_id,
    [{"role_id": "role-id", "verification_method": "Email"}],
)
```

The estimate takes the same `signers` and `options=` as the creation, so one set
of arguments can be priced and then sent.

`templates.list()` accepts comma-separated statuses and tag IDs. Valid statuses
are New, Uploading, Uploaded, Processing, Ready and Failed. Every listed tag
must match. Sort by name or updated_at, with a leading minus for descending order.
Add `"expand": "default_document_tags"` to include those tags in each row.

`templates.move_to_team()` requires `templates:write` for OAuth. A creator may
select a team they belong to. Owners may select any team or use `None` or
`""` for no team. The returned template includes its nullable `team_id`.
Every team member sees its templates even under sender visibility. New documents
inherit the template's team. Omit `team_id` or supply that team on creation.
Existing documents stay where they are.

`get` remains for compatibility with deployments that serve the legacy
single-template route and may return 404.

### Tags

`documents.append_tags()` and `documents.replace_tags()` take tag names, ignoring
case, accents and repeated whitespace, and create the missing ones. An ID sent
here becomes a tag named after that ID. Use
`documents.list_tags()` to read the attached tags and pass the returned ID
to `documents.detach_tag()`. Replacing with an empty list clears all tags. One
request takes at most 1000 names, on template creation too.

Use `expand` to request `in_use`, `documents_count`, `templates_count` or
`default_for_templates_count`. The first two require access to every team.
Pass a list or comma-separated names in the list query or as `expand=` on
`tags.create`, `tags.update`, `documents.list_tags`, `documents.replace_tags`
and `documents.append_tags`. Template tag names use the same 64-character
limit after trimming and collapsing whitespace.

```python
tags = client.tags.list({"search": "contract", "expand": ["in_use", "documents_count"]})
client.tags.list({"sort": "-created_at", "page": 1, "per_page": 50})
tag = client.tags.create({"name": "Contracts", "color": "ff8800"})
client.tags.update(tag["id"], {"name": "Sales Contracts"})
client.tags.update(tag["id"], {"color": None})  # clears color
client.tags.delete(tag["id"])
# If the tag is attached, use this instead of the prior line:
# client.tags.delete(tag["id"], force=True)
```

### Teams

On upload or creation from a teamless template, an empty `team_id` means no team, visible
throughout the workspace. Owners can move individual documents and envelopes
out of a team with `None` or `""`. For `teams.move_contents`, use `None` only.

Team writes are owner-only; OAuth applications need `teams:read` /
`teams:write`. Creating teams and moving files into one need the Teams plan
feature (403 `PlanRestricted` otherwise); listing and moving files out do not.

```python
team = client.teams.create({"name": "Legal", "visibility": "team"})  # or "sender"
client.teams.list()
client.teams.update(team["id"], {"name": "Legal and Compliance"})
client.teams.add_members(team["id"], [user_id])
client.teams.remove_member(team["id"], user_id)
client.teams.move_contents(team["id"], other_team_id)  # None: no team
client.teams.delete(team["id"], move_to_team_id="")  # moves its files to no team
client.teams.member_credentials(user_id)
client.teams.set_member_credentials(user_id, {"api_key": False})
```

`visibility="team"` shows a team's documents to all its members; `"sender"`
shows each member only what they sent. `set_member_credentials` decides whether
a member's API key (`api_key`) and each OAuth grant (`oauth_grants`) reach every
team (`True`) or only what the member sees (`False`); widening needs the Teams
feature, narrowing never does, and OAuth applications are refused (403). Deleting
a team that still holds documents, envelopes or templates answers 409 unless `move_to_team_id` is given.

### Signers

On update, an empty string clears email, WhatsApp phone or government ID.
`None` retains the SDK convention of omitting that field.

```python
signer = client.signers.create({
    "full_name": "John Doe",
    "email": "john@example.com",
})

client.signers.create({
    "full_name": "Jane Doe",
    "whatsapp_phone_number": "+5548999990000",
})

client.signers.get(signer["id"])
client.signers.list({"search": "john", "sort": "-updated_at", "per_page": 50})
client.signers.update(signer["id"], {"full_name": "Johnny Doe"})
# Replace a wrong address and stop certificate or biometric links already sent to it.
client.signers.update(signer["id"], {
    "email": "new-address@example.com", "cancel_previous_links": True,
})
client.signers.find_by_email("john@example.com")
client.signers.delete(signer["id"])
```

`create()` takes `full_name`, `email`, `whatsapp_phone_number` and
`government_id` (the CPF or CNPJ the digital certificate requires), so the
signer's record can be complete from the start.

Signer-access-code endpoints:

```python
client.signers.get_self(signer_access_code)
client.signers.verify_code(signer_access_code, "123456")
# verify_email(...) remains as a backward-compatible alias.
client.signers.confirm_data(
    document_id,
    signer_access_code,
    {"email": "signer@example.com", "has_accepted_terms": True},
)
client.signers.stop_reminders(signer_access_code)  # optional and idempotent
client.signers.set_language(signer_access_code, "en")  # language of later messages
client.signers.upload_signature(signer_access_code, png_bytes, "signature")
# Alternative: client.signers.upload_signature(signer_access_code, png_bytes, reuse=True)
client.signers.download_signature(signer_access_code, "signature")
```

`update()` cannot change a channel that has already been verified for an
in-flight document; the API enforces that server-side.

### Assignments

```python
client.assignments.list({"page": 1, "per_page": 20})
client.assignments.estimate_cost(document_id, {"signers": [{"verification_method": "Email"}]})
client.assignments.create(document_id, {"method": "virtual", "signers": [...]})
client.assignments.reset_expiration(document_id, assignment_id, "2031-01-31T00:00:00Z")
client.assignments.estimate_resend_cost(document_id, assignment_id, signer_id)
client.assignments.resend_notification(document_id, assignment_id, signer_id)
client.assignments.whatsapp_notifications(document_id, assignment_id)

# Signer-facing:
client.assignments.get_for_signer(signer_access_code)
client.assignments.sign(document_id, assignment_id, [], signer_access_code)
client.assignments.decline(document_id, assignment_id, "I do not agree.", signer_access_code)
```

`list()` is scoped by the API to the authenticated credential's current
account. The SDK forwards an `accountId` context parameter, but passing a
different `account_id` does not re-scope this endpoint — use a credential
belonging to that workspace instead.

### OAuth

```python
oauth = client.oauth("client-id", "client-secret")

start = oauth.start_authorization(
    "https://myapp.example/oauth/callback",
    ["documents:read", "documents:write", "offline_access"],
)
code = oauth.handle_callback(callback_query, start)
tokens = oauth.exchange_code(code, start)
tokens = oauth.refresh(tokens["refresh_token"])
claims = oauth.userinfo(tokens["access_token"])
oauth.revoke(tokens["refresh_token"], "refresh_token")

oauth.protected_resource_metadata()
oauth.authorization_server_metadata()

# Static PKCE primitives, for frameworks that own the session material.
OAuthResource.create_code_verifier()
OAuthResource.create_state()
OAuthResource.code_challenge(verifier)
```

`start_authorization()` and `handle_callback()` make no HTTP request. See
[OAuth for marketplace applications](#oauth-for-marketplace-applications) for
the whole flow.

### Signer documents

```python
client.signer_documents.current(signer_id, signer_access_code)
client.signer_documents.list(signer_id, signer_access_code, {"page": 1, "per_page": 20})
client.signer_documents.search(signer_id, signer_access_code, "contract")  # lightweight
# With the workspace API key or token (the signer must belong to the workspace):
client.signer_documents.list_as_workspace(signer_id, {"page": 1, "per_page": 20})
page = client.signer_documents.search_as_workspace(
    signer_id, "contract",
    params={"status": "pending_signature,certificated", "method": "virtual",
            "sort": "-updated_at", "page": 1, "per_page": 20},
)
client.signer_documents.sign_multiple(["doc-1", "doc-2"], signer_access_code)
# Mutually exclusive alternative:
# client.signer_documents.decline_multiple(["doc-1"], "Unfavorable terms.", signer_access_code)
client.signer_documents.download(signer_id, document_id, signer_access_code, "original")
```

Methods that take `signer_access_code` reject a missing or blank code and send
only the code, never the API key or token. Original downloads now require the
code; the optional argument and legacy artifact defaults remain for compatibility,
but a no-code legacy link redirects and other artifacts are refused. Redirects
surface as ApiError without being followed.

The four list and search methods accept `params`. Use comma-separated statuses
for any match, `method` for virtual or collect, and `sort` by name or updated_at
with a leading minus for descending order. The default is `-updated_at`.
Workspace requests can filter by comma-separated tag IDs in `tags` (all must
match). The API ignores tags with a signer code. Supply `search` and
`envelope_id` once each, either directly to search or inside `params`.
Compact search omits `assignment` and `pages`. Both routes return
`{"data": [...], "meta": {"current_page": 1, "per_page": 20, "total": 1, "last_page": 1}}`
when the API sends pagination headers. The page size is capped at 50.

Only the signer-code list includes `is_readable`. When false, direct the signer
to the document's own invitation before requesting its data, pages or files.
A pending identity review can already allow reading. Check approval separately.

`current(..., expand="envelope")` and `assignments.get_for_signer(code,
expand="envelope", document_id=other_document_id)` expose envelope navigation.
After the signer finishes, full access lasts thirty minutes; later reads may
return a closed summary and protected operations return 410. `theme(code)` and
`logo(code)` return branding without workspace credentials.

`request_certified_copy(code, document_id=optional_envelope_document)` sends a
fresh thirty-minute link to the original signing contact. It returns available,
notification_method, resends_left and masked sent_to. `download_certified_copy(token)`
returns PDF bytes; `pades=True` retrieves the certificate artifact.
`resend_certified_copy(token)` renews a known expired link. Completion links last
seven days; resends last thirty minutes. Email limits are one send per two minutes
and ten per day; WhatsApp permits one resend per signature request. These methods
can send notifications; they never retry automatically.

`signers.verify_code()` and `confirm_data()` return `{}` for empty success payloads,
while retaining object results from earlier deployments. Confirmation sends email,
whatsapp_phone_number and/or has_accepted_terms; set name/government_id through
workspace signer updates before requesting a certificate or biometric signature.

### Field definitions

```python
field = client.fields.create({"type": "text", "name": "CPF"})
client.fields.list({"include_standard": True})
client.fields.get(field["id"])
client.fields.update(field["id"], {"name": "CPF updated"})
client.fields.update(field["id"], {"regex": None})  # clears the regex
client.fields.validate(field["id"], "000.000.000-00", signer_access_code=signer_access_code)
client.fields.validate_multiple(
    [{"field_id": field["id"], "value": "000.000.000-00"}],  # synthetic CPF placeholder
    signer_access_code=signer_access_code,
)
client.fields.validate_as_workspace(field["id"], "000.000.000-00")  # API key or token
client.fields.validate_multiple_as_workspace([{"field_id": field["id"], "value": "000.000.000-00"}])
client.fields.list_types()
client.fields.delete(field["id"])
```

`validate()` and `validate_as_workspace()` preserve `None` as JSON null, as bulk
validation does; inspect `success` to learn whether the field accepts the value.

`create()` takes `type` (one of the values from `list_types()`) and `name`,
plus optional `regex`, `is_required` and `is_active`. Both flags default to true.
`name` and `regex` take at most 255 characters. A pattern applies only to `text`,
`personName` and `companyName` values, up to 10,000 characters each.
Only the server sets `is_read_only` and `is_visible`.

```python
plan = client.fields.create({
    "name": "Plan", "type": "choice", "choices": ["Monthly", "Annual"],
    "display": "radio", "is_required": True,
})
confirmed = client.fields.create({"name": "Confirmed", "type": "checkbox"})
client.fields.update(plan["id"], {"display": None})  # reset to menu
```

A choice needs 2–20 distinct options of 1–100 Windows-1252 characters without
surrounding whitespace, control characters, angle brackets or HTML entities.
Use `menu` (default) or `radio`. Updating options affects future assignments.
The signer picks an exact label from the options saved on the item. A checkbox
takes a boolean and must be true when required. Number items can take JSON
numbers. Omit `value` or pass `None` to leave an optional item empty.
Updates can change `type` and `is_required`. A placed field cannot switch into
or out of choice or checkbox. Only `is_active` can change on a nonstandard
predefined field. Standard fields cannot be edited.

### Webhooks

```python
client.webhooks.list_event_types()
client.webhooks.list_endpoints()
client.webhooks.list_endpoints(url="https://example.com/webhooks/assinafy")
client.webhooks.get_endpoint(endpoint_id)
client.webhooks.list_dispatches({"delivered": False, "page": 1, "per_page": 20})

# Mutating calls change live delivery. Snapshot and restore around test changes.
# endpoint = client.webhooks.create_endpoint({
#     "url": "https://example.com/webhooks/assinafy",
#     "email": "ops@example.com",
#     "events": ["document_ready", "signer_signed_document"],
#     "signing_enabled": True,
# })
# client.webhooks.update_endpoint(endpoint["id"], {"is_active": False})
# client.webhooks.get_endpoint_secret(endpoint["id"])
# client.webhooks.rotate_endpoint_secret(endpoint["id"])
# client.webhooks.delete_endpoint(endpoint["id"])
# client.webhooks.delete_endpoint_by_url("https://example.com/webhooks/assinafy")
# client.webhooks.retry_dispatch(dispatch_id)

# Oldest-endpoint calls, for integrations written before multiple endpoints.
client.webhooks.get()
# client.webhooks.register({"url": "https://example.com/webhooks/assinafy",
#                           "email": "ops@example.com"})
# client.webhooks.inactivate()
```

**Endpoints.** An account can register 1 endpoint, or up to 3 on paid plans;
creating one past the limit raises `ApiError` with status `403`, and each
endpoint needs a different `url`. New or changed URLs require HTTPS; existing
legacy HTTP URLs remain readable and removable unchanged. `create_endpoint()` requires `url`, `email`
and `events`, and accepts `name`, `is_active` (default `True`) and
`signing_enabled` (default `False`). `update_endpoint()` changes only the fields
sent. Turning `signing_enabled` on generates a secret when the endpoint has
none; turning it off discards the secret. `delete_endpoint()` stops delivery and
frees the slot. `delete_endpoint_by_url(url)` does the same using the exact
registered URL as a query parameter, with no request body; it returns `None`
on success and raises HTTP `404` if the workspace has no matching endpoint.
OAuth applications need `webhooks:write` for either deletion method.

**Oldest endpoint.** `get()`, `register()` and `inactivate()` act on the
account's oldest endpoint (`register()` creates one when none exists).
`register()` fills an omitted `events` or `is_active` from that endpoint, so a
partial call cannot silently reactivate it or collapse its event list; pass
`events=[]` to clear all events.

**Signing secrets.** `get_endpoint_secret()` returns the endpoint's `whsec_...`
secret and `rotate_endpoint_secret()` replaces it. Rotation takes effect
immediately by default. `keep_previous=True` keeps the previous key signing for
24 hours, with both signatures in each delivery; existing receivers can keep
accepting the old one while the new secret is deployed. A further rotation
replaces the retained key. `rotate_endpoint_secret_details()` returns
`{secret, previous_secret_expires_at}` when the overlap is requested, while the
original method continues returning a string. Both answer `400` while signing
is disabled. OAuth apps cannot read an existing secret, but can rotate it with
`webhooks:write`. Create/update responses include `secret` when one is generated;
store it securely at onboarding without a separate read-secret call.

`test_endpoint(endpoint_id)` sends one `webhook_test` delivery using the endpoint's
signing settings, even to a
held/inactive endpoint, returning the delivery record including duration_ms,
http_status and delivered. It does not affect holds, is not subscribable, and is
limited to ten calls per user per ten minutes. It can call a real receiver.

**Verifying deliveries.** A signed delivery carries `webhook-id`,
`webhook-timestamp` and `webhook-signature` headers. `verify_delivery()`
computes the Standard Webhooks HMAC-SHA256 over
`{webhook-id}.{webhook-timestamp}.{raw body}`, compares it in constant time with
every `v1` entry of `webhook-signature`, and rejects timestamps more than 300
seconds from the local clock (`tolerance=` changes the window). Pass the body
exactly as received; re-serialized JSON does not verify. Each endpoint has its
own secret, so use one `WebhookVerifier` per endpoint.

```python
from assinafy import WebhookVerifier

verifier = WebhookVerifier("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
verifier.verify_delivery(raw_body, request.headers)            # True / False
verifier.verify_delivery(raw_body, request.headers, tolerance=600)
```

`verify(raw_body, signature)` remains for receivers written against earlier
releases; it compares a hex HMAC-SHA256 of the body alone and does not verify
Standard Webhooks deliveries.

**Parsing payloads.** Every webhook body shares the documented envelope: `id`,
`event`, `message`, `payload` (event-specific params), `origin`, `created_at`,
`subject` (the entity that acted), `object` (the entity acted on), and
`account_id`. Each endpoint receives each event independently, with up to six
attempts about ten minutes apart. Connection failures, timeouts, HTTP 408/429 and
5xx are retried; other statuses are final. `webhook-id` stays the same across
attempts and manual retries, so persist it after signature verification, skip one
already processed and answer it with a `2xx`. `origin` can carry the actor's `ip`,
`user-agent` and `location`; it is personal data, so store only what you need. Ten failed
deliveries hold an endpoint (`is_held`, `held_since`); probes run after 3, 15, 60
minutes, then every six hours. A successful probe/manual retry, URL edit, or
`is_active: True` releases the hold.

```python
event = verifier.extract_event(raw_body)
event_type = verifier.get_event_type(event)      # e.g. "document_ready"
params = verifier.get_event_payload(event)       # event-specific params
subject = verifier.get_event_subject(event)      # actor (+ "type")
target = verifier.get_event_object(event)        # target (+ "type")
# get_event_data(event) is a backward-compatible alias of get_event_object(event)
```

## Query parameters

The SDK accepts Pythonic aliases for documented hyphenated query parameters.
For example, `per_page` is sent as `per-page`, and `signer_access_code` is sent
as `signer-access-code`. `None` values are dropped rather than sent as empty
parameters.

## Response payloads

JSON endpoints normally return `{"status": 200, "message": "", "data": ...}`;
the SDK returns `data`. OAuth endpoints are the documented exception: RFC
6749, RFC 8414 and OpenID Connect all mandate a flat body, so `exchange_code`,
`refresh`, `userinfo` and the two discovery methods return top-level JSON, and
`revoke` returns `None`. No-data operations return `None` or preserve their
small `{"status", "message"}` envelope for backward compatibility, as stated
in each method's docstring. Binary methods return `bytes`; paginated methods
return `{"data": [...], "meta": {"current_page", "per_page", "total",
"last_page"}}` using the API's pagination headers.

Representative top-level resource payloads are shown below; public method and
resource docstrings include their request fields, expansions and response variants:

```json
{
  "Account": {
    "resource": "account", "id": "account-id", "name": "Acme Inc.",
    "primary_color": "aabbcc", "secondary_color": "112233",
    "notification_sender_type": "User", "require_mfa": false,
    "roles": ["owner"], "limits": {"webhook_endpoints": 1},
    "is_delete_allowed": true, "created_at": "2026-06-03T03:54:16Z"
  },
  "User": {
    "id": "user-id", "name": "Example User", "email": "user@example.com",
    "telephone": null, "government_id": null, "is_email_verified": true,
    "has_accepted_terms": true, "language": "en",
    "is_password_set": true, "is_mfa_enabled": false,
    "created_at": "2026-06-03T03:54:16Z", "to_be_deleted_at": null
  },
  "Signer": {
    "resource": "signer", "id": "signer-id", "full_name": "Example Signer",
    "email": "signer@example.com", "whatsapp_phone_number": null,
    "government_id": null, "has_accepted_terms": false
  },
  "Document": {
    "resource": "document", "id": "document-id", "account_id": "account-id",
    "template_id": null, "name": "contract.pdf", "status": "metadata_ready",
    "artifacts": {"original": "https://api.example/document/original"},
    "is_closed": false, "signing_url": "https://app.example/sign/document-id",
    "verification_code": null, "verification_url": null, "has_contract": false,
    "decline_reason": null, "declined_by": null, "tags": [],
    "assignment": null, "pages": [], "created_at": "2026-06-03T03:54:16Z",
    "updated_at": "2026-06-03T03:54:17Z"
  },
  "Assignment": {
    "resource": "assignment", "id": "assignment-id", "document_id": "document-id",
    "created_at": "2026-06-03T03:54:16Z",
    "sender_email": "sender@example.com", "method": "virtual",
    "expires_at": null, "message": null,
    "signers": [{
      "resource": "signer", "id": "signer-id", "full_name": "Example Signer",
      "email": "signer@example.com", "whatsapp_phone_number": null,
      "government_id": null, "has_accepted_terms": false, "verification_method": "Email",
      "notification_methods": ["Email"], "step": 1, "notified": true,
      "identity_verification_status": null,
      "completed": false, "notification_history": [{
        "event": "signature_request", "status": "sent", "error_code": null,
        "error_message": null, "sent_at": "2026-08-26T12:00:00Z",
        "failed_at": null
      }]
    }],
    "copy_receivers": [],
    "items": [{
      "id": "item-id",
      "page": {"id": "page-id", "number": 1, "height": 2100,
               "width": 1275, "download_url": "https://api.example/page"},
      "signer": {"id": "signer-id", "full_name": "Example Signer",
                 "email": "signer@example.com"},
      "field": {"id": "field-id", "name": "Signature", "type": "signature"},
      "field_name": null,
      "display_settings": {"left": 69, "top": 282, "width": 421,
                           "height": 45.86, "fontFamily": "Arial",
                           "fontSize": 18, "backgroundColor": "#D5EBFF"},
      "value": null, "completed": false
    }],
    "summary": {"signer_count": 1, "completed_count": 0,
                "signers": [{"id": "signer-id", "full_name": "Example Signer",
                             "email": "signer@example.com", "completed": false}]},
    "signing_urls": [{"signer_id": "signer-id",
                      "url": "https://api.example/sign/document-id"}]
  },
  "CostEstimate": {
    "documents": 1, "credits": 0.45, "needs_extra_document": false,
    "extra_document_cost": 0, "total_credits": 0.45,
    "breakdown": [{"code": "NotificationWhatsapp",
                   "name": "Whatsapp Notification", "cost": 0.45,
                   "quantity": 1, "unit_cost": 0.45}],
    "document_balance": 10, "credit_balance": 0,
    "has_sufficient_resources": true, "blocking_reason": null, "message": null
  },
  "Field": {
    "resource": "field_definition", "id": "field-id", "name": "CPF", "type": "text",
    "regex": null, "is_pre_defined": false, "is_active": true,
    "is_required": true, "is_standard": false, "is_read_only": false,
    "is_visible": true
  },
  "Tag": {
    "resource": "tag", "id": "tag-id", "name": "Contracts", "color": null,
    "created_at": "2026-06-03T03:54:16Z",
    "updated_at": "2026-06-03T03:54:17Z"
  },
  "WebhookSubscription": {
    "events": ["document_ready"], "is_active": true, "is_held": false, "held_since": null,
    "url": "https://example.com/webhooks/assinafy", "email": "ops@example.com",
    "updated_at": "2026-06-03T03:54:17Z"
  },
  "WebhookEndpoint": {
    "resource": "activity_event_subscription", "id": "endpoint-id", "name": "ERP",
    "url": "https://example.com/webhooks/assinafy", "email": "ops@example.com",
    "events": ["document_ready"], "is_active": true, "is_held": false, "held_since": null, "signing_enabled": true,
    "created_at": "2026-10-01T12:00:00Z", "updated_at": "2026-10-01T12:00:00Z"
  }
}
```

`has_contract` is optional on workspace document reads; absence means unknown.
Account `limits` is returned by the single-account read.

Single field responses include `"resource": "field_definition"`. List items omit it.

Template, notification-preference, KPI, verification, webhook-dispatch, and
operation-specific contracts are documented beside their public methods;
methods returning shared resources reference the canonical shapes above.
The SDK preserves extra server fields so additive API changes remain usable.

## Errors

SDK validation, transport, HTTP, and response-shape failures raise a subclass
of `AssinafyError`, so a single `except AssinafyError` catches every documented
failure mode.

```python
from assinafy import ApiError, AssinafyError, NetworkError, ValidationError

try:
    client.documents.upload({"file_path": "./contract.pdf"})
except ValidationError as err:      # rejected before the request was sent
    print("Validation failed")
except ApiError as err:             # the API returned a non-2xx response
    print(f"API error {err.status_code}")
    if err.code == "PlanRestricted":  # refusal code a client can act on
        print("Offer the plan upgrade; do not retry")
    for entry in err.errors:          # field errors on a 400
        print(entry["field"], entry["code"])
    if err.code == "InsufficientScope":  # the challenge names the missing scope
        print(err.www_authenticate)
    if err.status_code == 429:      # rate limited: wait Retry-After seconds
        print(err.retry_after, err.rate_limit_limit, err.rate_limit_remaining, err.rate_limit_reset)
except NetworkError as err:         # no response arrived (DNS, TLS, timeout)
    print("Network error:", err)
except AssinafyError as err:        # unexpected response shape, etc.
    print("SDK error")
```

## Environments

| Environment | Base URL |
| --- | --- |
| Production | `https://api.assinafy.com.br/v1` |

OAuth registration and consent use the production authorization server.
A1/A3 signing requires a real ICP-Brasil certificate on the signer's device
and Assinafy's hosted signing flow.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest --cov=assinafy --cov-branch --cov-fail-under=90 --cov-report=term-missing
python -m mypy src scripts/live_smoke.py
python -m ruff check src tests scripts
python -m ruff format --check src tests scripts
```

### Release checklist

1. Bump `src/assinafy/_version.py` and add user-facing release notes to
   `CHANGELOG.md`.
2. Run the development gates above, install release tooling with
   `python -m pip install build twine`, then run `python -m build` and
   `python -m twine check dist/*`.
3. Push the branch and verify that the CI result is green.
4. Create and push an annotated `v<version>` tag matching `__version__`.
5. Approve the protected `pypi` environment and verify Trusted Publishing
   provenance after release.

## License

MIT
