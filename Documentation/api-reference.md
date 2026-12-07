# Link management portal — tenant API — reference

Version 1.0.0. Records, labels and statistics of one organisation of a GS1 Digital Link resolver, for its own systems.

This page is generated from `portal/openapi.json` by `portal/tools/gen_api_reference.py` (do not edit it by hand); every installation serves the same description at `/portal/api/v1/openapi.json`. How to create keys and use them is in the operator's guide (`Documentation/extensions/README.md`, *Tenant API*) and the user guide (*API keys*).

## How it works

Authenticate every call (except this description) with an API key created by an administrator in the portal (API keys): `Authorization: Bearer rk_<id>.<secret>`. A key belongs to an organisation (or to the operator) and reaches only its records, within the key's GS1 Company Prefixes when it has some; it has scopes, an expiry, a limit of requests per minute and, when its administrator named some, the addresses it may be used from (403 `api.addressNotAllowed` from any other; ADR 0076 §3). Answers are JSON; errors carry a message `code` and its `params` (the portal's message codes). Records are addressed by primary key and value (`/records/01/09506000134352`) and, for a qualified record, its key qualifiers as a path in `qualifiers` (`?qualifiers=/10/L1`). The API follows the portal's rules: the GS1 rules of keys, qualifiers and formats, the registration model of GS1-Conformant Resolver 2.5.9, the default link type shared by every record of a key (`default.sharedMismatch`). It is meant for servers: it sends no CORS headers.

## Operations

| Method | Path | What it does |
|---|---|---|
| `GET` | [`/`](#operation-whoami) | The key itself, its organisation and its request limit |
| `GET` | [`/stats`](#operation-getstats) | Usage, resolution quality and record quality of the key's reach |
| `GET` | [`/openapi.json`](#operation-openapi) | This description |
| `GET` | [`/records`](#operation-listrecords) | The records within the key's reach, a page at a time |
| `GET` | [`/records/{key}/{value}`](#operation-getrecord) | One record |
| `PUT` | [`/records/{key}/{value}`](#operation-putrecord) | Creates or replaces one record |
| `DELETE` | [`/records/{key}/{value}`](#operation-deleterecord) | Deletes one record, keeping the key's others |
| `GET` | [`/pending/{pending_id}`](#operation-getpending) | A change held for a second person's approval |
| `GET` | [`/labels/{key}/{value}`](#operation-getlabel) | The record's label: a QR code, a Data Matrix or a GS1 DataMatrix |

### Operation: whoami

`GET /portal/api/v1/` — The key itself, its organisation and its request limit

| Status | Answer |
|---|---|
| 200 | The key — [WhoAmI](#schema-whoami) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

### Operation: getStats

`GET /portal/api/v1/stats` — Usage, resolution quality and record quality of the key's reach

Scope `stats:read`. The figures of the portal's overview for the last 7, 30 or 90 days in the installation's time zone (today included), each compared with the period just before: scans by people and automated requests, per day, the most scanned codes, shares by device class, form, language and link type; the requests answered, scanned codes nobody registered (404 unknown) and codes without a link of the type asked (404 noLink); the records, their quality and the keys nobody scanned. Nothing in it identifies the people who scan.

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `days` | query | no | integer (one of `7`, `30`, `90`; default 30) | The period |

| Status | Answer |
|---|---|
| 200 | The statistics — [Stats](#schema-stats) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

### Operation: openapi

`GET /portal/api/v1/openapi.json` — This description

| Status | Answer |
|---|---|
| 200 | OpenAPI 3.1 document |

### Operation: listRecords

`GET /portal/api/v1/records` — The records within the key's reach, a page at a time

Scope `records:read`. Sorted by `id`; pass the `next` of an answer as `after` to get the next page. The listing reaches at most the export limit the organisation set for its API keys (`exportLimit`): the first that many records; 403 `export.notAllowed` when that limit is 0.

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `key` | query | no | string (pattern `^[0-9]{2,4}$`) | Only the records of this primary key (an Application Identifier, e.g. 01) |
| `limit` | query | no | integer (1 to 1000; default 100) | Records per page |
| `after` | query | no | string | The `next` of the previous page |

| Status | Answer |
|---|---|
| 200 | A page of records — [RecordList](#schema-recordlist) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

### Operation: getRecord

`GET /portal/api/v1/records/{key}/{value}` — One record

Scope `records:read`. The `ETag` header is the record's revision: send it back as `If-Match` with a `PUT` or `DELETE` to make the change conditional on the record as read (ADR 0058).

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `key` | path | yes | string (pattern `^[0-9]{2,4}$`) | The primary key's Application Identifier (01, 00, 414, 8004…) |
| `value` | path | yes | string | The key's value (a GTIN of 8, 12, 13 or 14 digits is stored as GTIN-14); percent-encode / and other reserved characters |
| `qualifiers` | query | no | string | The record's key qualifiers as a path (/22/V1/10/L1/21/S1); absent: the key's own record |

| Status | Answer |
|---|---|
| 200 | The record — [Record](#schema-record) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 404 | No record with those qualifiers (record.notFound) — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

### Operation: putRecord

`PUT /portal/api/v1/records/{key}/{value}` — Creates or replaces one record

Scope `records:write`. The first link is the record's default link unless `defaultLinkType` names another of its types. Links are matched on link type, languages and context: links the record had and the body lacks are removed. The answer lists `warnings` about safety-critical link types and near-duplicate batch or serial values (ADR 0022, section 2.5); they never refuse the save. With `If-Match` (the `ETag` of a read, or `*`) or `If-None-Match: *` (create only), the save is made only while the record is as read (ADR 0058), else 412 `record.changed` with nothing written; without them the last save wins. When the organisation requires a second person's approval (ADR 0073 §4) and the change adds, removes or changes a safety-critical link (recall status, safety information, patient leaflet, summary of product characteristics, instructions for use), the answer is 202 `approval.pending` with the pending change's id and nothing is written until another editor or administrator approves it in the portal; while it waits, another change of the record's safety-critical links is refused (409 `approval.pendingExists`). When the organisation requires a reason for change (ADR 0075 §2) and the save changes a safety-critical link, the body's `reason` is required (422 `change.reasonRequired`, nothing written); a reason given otherwise is kept all the same. When the organisation requires an electronic signature (ADR 0075 §3) and the change adds, removes or changes a safety-critical link, an API key cannot sign: 403 `signature.required`, nothing written, unless the organisation also requires approval, when the change is held (202) and the person who approves it signs in the portal; the signature implies the reason.

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `key` | path | yes | string (pattern `^[0-9]{2,4}$`) | The primary key's Application Identifier (01, 00, 414, 8004…) |
| `value` | path | yes | string | The key's value (a GTIN of 8, 12, 13 or 14 digits is stored as GTIN-14); percent-encode / and other reserved characters |
| `qualifiers` | query | no | string | The record's key qualifiers as a path (/22/V1/10/L1/21/S1); absent: the key's own record |
| `If-Match` | header | no | string | The record's revision as read (its ETag, quoted), or * for any existing record: the change is made only while the record still has it (ADR 0058) |
| `If-None-Match` | header | no | string (one of `*`) | * to create the record only: refused when it already exists (ADR 0058) |

Request body (required): [RecordInput](#schema-recordinput).

| Status | Answer |
|---|---|
| 200 | Replaced — [Saved](#schema-saved) |
| 201 | Created — [Saved](#schema-saved) |
| 202 | Held for approval: the organisation requires a second person's approval of changes to safety-critical links (ADR 0073 §4); nothing is written until another editor or administrator approves it in the portal. — [Held](#schema-held) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 400 | The body is not one JSON object: not JSON at all, nested past what the parser follows, or an array, a text, a number or null (request.jsonInvalid) — [Error](#schema-error) |
| 409 | The key's records were being changed by other writers at the same moment, and the data entry API wrote nothing of this change (upstream.conflict; ADR 0027). Read the record again and repeat the change. Also 409 `approval.pendingExists` (`author`, `at`): a change of the record's safety-critical links already waits for a second person's approval (ADR 0073 §4.3). — [Error](#schema-error) |
| 412 | An If-Match or If-None-Match did not hold: someone else saved or deleted the record after it was read, and nothing was written (record.changed; ADR 0058). Read the record again and repeat the change. — [Error](#schema-error) |
| 415 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |
| 502 | The resolver's data entry API failed or refused the change (upstream.*) — [Error](#schema-error) |

### Operation: deleteRecord

`DELETE /portal/api/v1/records/{key}/{value}` — Deletes one record, keeping the key's others

Scope `records:write`. With `If-Match` (the `ETag` of a read), the record is deleted only while it is as read (ADR 0058), else 412 `record.changed`. When the organisation requires a second person's approval (ADR 0073 §4) and the change adds, removes or changes a safety-critical link (recall status, safety information, patient leaflet, summary of product characteristics, instructions for use), the answer is 202 `approval.pending` with the pending change's id and nothing is written until another editor or administrator approves it in the portal; while it waits, another change of the record's safety-critical links is refused (409 `approval.pendingExists`). When the organisation requires a reason for change (ADR 0075 §2) and the record holds safety-critical links, `reason` is required (422 `change.reasonRequired`, nothing deleted). When the organisation requires an electronic signature (ADR 0075 §3) and the change adds, removes or changes a safety-critical link, an API key cannot sign: 403 `signature.required`, nothing written, unless the organisation also requires approval, when the change is held (202) and the person who approves it signs in the portal; the signature implies the reason.

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `key` | path | yes | string (pattern `^[0-9]{2,4}$`) | The primary key's Application Identifier (01, 00, 414, 8004…) |
| `value` | path | yes | string | The key's value (a GTIN of 8, 12, 13 or 14 digits is stored as GTIN-14); percent-encode / and other reserved characters |
| `qualifiers` | query | no | string | The record's key qualifiers as a path (/22/V1/10/L1/21/S1); absent: the key's own record |
| `If-Match` | header | no | string | The record's revision as read (its ETag, quoted), or * for any existing record: the change is made only while the record still has it (ADR 0058) |
| `reason` | query | no | string | The reason for change, kept in the audit trail (at most 500 characters) |

| Status | Answer |
|---|---|
| 200 | Deleted — [Message](#schema-message) |
| 202 | Held for approval: the organisation requires a second person's approval of changes to safety-critical links (ADR 0073 §4); nothing is written until another editor or administrator approves it in the portal. — [Held](#schema-held) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 404 | No record with those qualifiers (record.notFound) — [Error](#schema-error) |
| 409 | The key's records were being changed by other writers at the same moment, and the data entry API wrote nothing of this change (upstream.conflict; ADR 0027). Read the record again and repeat the change. Also 409 `approval.pendingExists` (`author`, `at`): a change of the record's safety-critical links already waits for a second person's approval (ADR 0073 §4.3). — [Error](#schema-error) |
| 412 | An If-Match or If-None-Match did not hold: someone else saved or deleted the record after it was read, and nothing was written (record.changed; ADR 0058). Read the record again and repeat the change. — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |
| 502 | The resolver's data entry API failed or refused the change (upstream.*) — [Error](#schema-error) |

### Operation: getPending

`GET /portal/api/v1/pending/{pending_id}` — A change held for a second person's approval

Scope `records:read`. The state of a change a `PUT` or `DELETE` answered with 202 (ADR 0073 §4.8): `pending` until another editor or administrator of the organisation approves or rejects it in the portal, it is withdrawn or it expires after 7 days; `conflict` when the record had changed before it was approved (nothing written: make the change again). Kept 30 days after it was closed; another organisation's is not found.

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `pending_id` | path | yes | string | The `pending` of the 202 answer |

| Status | Answer |
|---|---|
| 200 | The pending change — [Pending](#schema-pending) |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 404 | No record with those qualifiers (record.notFound) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

### Operation: getLabel

`GET /portal/api/v1/labels/{key}/{value}` — The record's label: a QR code, a Data Matrix or a GS1 DataMatrix

Scope `labels:read`. X-Symbol names the 2D symbol and X-Dimension its X-dimension in mm; for a QR code X-QR-Version, X-QR-Level and X-QR-Modules, for a Data Matrix X-DM-Modules (rows x columns).

| Parameter | In | Required | Type | Meaning |
|---|---|---|---|---|
| `key` | path | yes | string (pattern `^[0-9]{2,4}$`) | The primary key's Application Identifier (01, 00, 414, 8004…) |
| `value` | path | yes | string | The key's value (a GTIN of 8, 12, 13 or 14 digits is stored as GTIN-14); percent-encode / and other reserved characters |
| `qualifiers` | query | no | string | The record's key qualifiers as a path (/22/V1/10/L1/21/S1); absent: the key's own record |
| `format` | query | no | string (one of `svg`, `png`, `pdf`, `zip`) | svg (default), png or pdf, as a download; zip: the three and a README.txt |
| `symbol` | query | no | string (one of `qr`, `dm`, `gs1dm`; default qr) | The 2D symbol: qr (GS1 Digital Link QR code), dm (Data Matrix with the GS1 Digital Link URI) or gs1dm (GS1 DataMatrix with the element string: the key, its qualifiers and the data attributes) |
| `env` | query | no | string (one of `retail`, `retail-gd`, `distribution`, `pharmacy`, `pharmacy-gd`, `healthcare`, `other`, `logistics`, `assets`, `gsrn`, `dpm`) | The scanning environment: a symbol specification table of the GS1 General Specifications (release 26.0, section 5.12.3), which sets the X-dimension ranges and the symbols it takes. For trade items: retail (table 1: every symbol, 2D 0.396-0.990 mm, EAN/UPC 0.264-0.660 mm), retail-gd (table 3: retail and general distribution, 2D 0.743-0.990, EAN/UPC 0.495-0.660), distribution (table 2: general distribution only, 2D 0.743-1.50), pharmacy (table 10: regulated healthcare at retail, Data Matrix 0.396-0.990), pharmacy-gd (table 8: healthcare and general distribution, Data Matrix 0.750-1.520), healthcare (table 6: non-retail healthcare, Data Matrix 0.254-0.990, EAN/UPC 0.170-0.660), other (table 4: 2D 0.375-0.990); for other keys: logistics (table 5, SSCC: 2D 0.743-1.50), assets (table 9, GDTI, GRAI, GIAI, GLN: 2D 0.375-0.743), gsrn (table 11: 2D 0.254-0.495); dpm (table 7, direct part marking, any key: 2D 0.254-0.615, no EAN/UPC). By default the key's first: retail, logistics, assets or gsrn; an environment of other keys is refused (label.environmentNotForKey) |
| `hritext` | query | no | string (one of `outline`, `text`; default outline) | The SVG's human readable text: outline (glyph outlines, no font needed) or text (editable text, needing the fonts where it is printed: OCR-B for EAN/UPC digits) |
| `size` | query | no | integer (one of `80`, `90`, `100`, `120`, `150`, `200`; default 100) | Percentage of the scanning environment's target X-dimensions (retail: the 2D symbol's 0.495 mm, an EAN/UPC's 0.330 mm; each table's target otherwise); refused (label.sizeOutOfRange) outside its ranges: the 2D symbol's, and the EAN/UPC's too when linearsize is not given |
| `linear` | query | no | string (one of `none`, `auto`, `upce`; default none) | An EAN/UPC symbol beside the QR code, for GTINs of consumer units: auto (EAN-13, UPC-A or EAN-8 as the GTIN takes) or upce |
| `linearsize` | query | no | integer (one of `80`, `90`, `100`, `120`, `150`, `200`) | The EAN/UPC's own size, a percentage of the scanning environment's EAN/UPC target; refused (label.linearSizeOutOfRange) outside its EAN/UPC range; the 2D symbol's size then keeps within the 2D range alone. By default the size of the 2D symbol; unused without linear |
| `domain` | query | no | string (default default) | The domain in the QR code: default (that of the record's prefix, else the installation's), installation, or a verified domain of the organisation |
| `hri` | query | no | string (one of `full`, `key`, `none`; default full) | Human readable text under the symbol |
| `version` | query | no | string (default auto) | QR version, or auto |
| `ecl` | query | no | string (one of `l`, `m`, `q`, `h`; default m) | Error correction level |
| `attr` | query | no | array of string | A GS1 Digital Link data attribute in the QR code, AI:value (repeatable; checked by the GS1 Barcode Syntax Engine) |

| Status | Answer |
|---|---|
| 200 | The label |
| 401 | No key (api.keyMissing), or a key that is unknown, expired, revoked or of a disabled organisation (api.keyInvalid) — [Error](#schema-error) |
| 403 | The key lacks the scope (api.scope), the call comes from an address the key does not name (api.addressNotAllowed, ADR 0076 §3), or the record is outside its reach (access.prefix) — [Error](#schema-error) |
| 422 | A rule of GS1 or of the portal refused the request (for example gtin.checkDigit, description.required, links.required, link.typeRequired, default.sharedMismatch, request.jsonRequired, api.limit), or a field of the body holds a value of another kind than the schema gives (request.fieldInvalid, with params.field the path of the field, e.g. links.2.url) — [Error](#schema-error) |
| 429 | Too many requests in this minute for the key (api.rateLimit); Retry-After gives the seconds to wait — [Error](#schema-error) |

## Schemas

### Schema: Error

| Field | Required | Type | Meaning |
|---|---|---|---|
| `code` | yes | string | A message code of the portal |
| `params` | no | object |  |

### Schema: Message

| Field | Required | Type | Meaning |
|---|---|---|---|
| `code` | yes | string |  |
| `params` | no | object |  |

### Schema: Link

| Field | Required | Type | Meaning |
|---|---|---|---|
| `linkType` | yes | string (pattern `^gs1:[A-Za-z]+$`) | A GS1 link type, e.g. gs1:pip |
| `url` | yes | string | An http or https address |
| `title` | no | string |  |
| `hreflang` | yes | array of string | Languages of the target (pt, en, pt-BR…) |

### Schema: RecordInput

| Field | Required | Type | Meaning |
|---|---|---|---|
| `description` | yes | string | What the item is (shown in the resolver's pages and the portal) |
| `links` | yes | array of [Link](#schema-link) |  |
| `defaultLinkType` | no | string | The link type of the default link (default: the first link's) |
| `landingPage` | no | boolean | The item's page as the record's default target: a gs1:defaultLink to the resolver's page of the record's links (Documentation/adr/0011-item-page.md). Each record of a key chooses for itself: the key's other records keep their own default targets (explicit default links, written by the portal) |
| `reason` | no | string | The reason for change (ADR 0075 §2), kept in the audit trail with the version; required (422 `change.reasonRequired`) when the organisation asks for one and the save adds, changes or removes a safety-critical link; at most 500 characters (422 `change.reasonTooLong`) |

### Schema: Record

| Field | Required | Type | Meaning |
|---|---|---|---|
| `key` | yes | string |  |
| `value` | yes | string |  |
| `qualifiers` | yes | string | The record's key qualifiers as a path, empty for the key's own record |
| `informative` | no | string | The variant and batch kept with a serial number (GS1-Conformant Resolver 2.5.9) |
| `description` | yes | string |  |
| `defaultLinkType` | yes | string or null | The type of the record's own default target; gs1:defaultLink when it is the item's page |
| `links` | yes | array of [Link](#schema-link) |  |
| `landingPage` | no | boolean | Whether the item's page is the default target (its link is not listed in links) |
| `digitalLink` | yes | string | The record's GS1 Digital Link URI |

### Schema: RecordSummary

| Field | Required | Type | Meaning |
|---|---|---|---|
| `id` | yes | string | Sort key of the list (anchor\|qualifiers) |
| `key` | yes | string |  |
| `value` | yes | string |  |
| `qualifiers` | yes | string |  |
| `informative` | no | string |  |
| `description` | yes | string |  |
| `defaultLinkType` | no | string or null |  |
| `links` | yes | integer | Number of links |

### Schema: RecordList

| Field | Required | Type | Meaning |
|---|---|---|---|
| `records` | yes | array of [RecordSummary](#schema-recordsummary) |  |
| `next` | yes | string or null | The `after` of the next page; null on the last page |
| `total` | yes | integer | Records within the key's reach (and the key filter), also those beyond the export limit |
| `exportLimit` | no | integer or null | The most records the listing reaches (the organisation's export limit for API keys); null: no limit |

### Schema: Saved

| Field | Required | Type | Meaning |
|---|---|---|---|
| `code` | yes | string (one of `save.created`, `save.updated`) |  |
| `created` | yes | boolean |  |
| `digitalLink` | yes | string |  |
| `warnings` | yes | array of [Warning](#schema-warning) | What a request for the saved record would receive from another record of its key, and batch or serial values close to another of the key's. Never a refusal: the record is saved. |

### Schema: Change

A safety-critical link added, removed or given another address (ADR 0073 §2.1).

| Field | Required | Type | Meaning |
|---|---|---|---|
| `change` | no | string (one of `added`, `removed`, `changed`) |  |
| `linktype` | no | string |  |
| `hreflang` | no | array of string |  |
| `context` | no | array of string |  |
| `before` | no | string or null |  |
| `after` | no | string or null |  |
| `on` | no | string | The record the line is about when it is not the one written (the key's own record created with it) |

### Schema: Held

A write held for a second person's approval: nothing was written.

| Field | Required | Type | Meaning |
|---|---|---|---|
| `code` | yes | string (one of `approval.pending`) |  |
| `pending` | yes | string | The pending change's id |
| `expiresAt` | yes | string | When it expires unless approved (7 days) |
| `url` | yes | string | Where its state is read (GET /pending/{pending_id}) |
| `changes` | no | array of [Change](#schema-change) |  |
| `params` | no | object |  |

### Schema: Pending

| Field | Required | Type | Meaning |
|---|---|---|---|
| `id` | yes | string |  |
| `record` | yes | string | The record: its key and qualifiers in the Digital Link's path form |
| `anchor` | no | string |  |
| `description` | no | string | The item's description as sent (empty for a delete) |
| `qualifiers` | no | array of array of string |  |
| `kind` | yes | string (one of `save`, `delete`) |  |
| `changes` | yes | array of [Change](#schema-change) |  |
| `author` | no | string |  |
| `via` | no | string | editor, import or api:<key id> |
| `created` | yes | string |  |
| `expiresAt` | yes | string |  |
| `state` | yes | string (one of `pending`, `approved`, `rejected`, `withdrawn`, `expired`, `conflict`) |  |
| `closedAt` | no | string or null |  |
| `closedBy` | no | string or null |  |
| `reason` | no | string or null | Why it was rejected, when the approver said |

### Schema: Warning

A warning on safety-critical link types (gs1:recallStatus, gs1:safetyInfo, gs1:epil, gs1:smpc, gs1:eifu) or a near-duplicate value. `warning.walkUp`: the record lacks `types` that the record of qualifiers `level` holds (`[]`: the key's own record); a request for this record receives that record's links or, when `strict` is true (the organisation's strict mode), a 404. `warning.productLevel`: the key's own record holds `types` while the key has `count` batch or serial records (`values`: the qualifiers of the first five); those without their own link of a type receive this one. `warning.nearDuplicate`: the value `value` of AI `ai` differs from the key's existing `existing` only in letter case, spaces, `-` `.` `/` or O/0 and I/1. `warning.noLanguage`: links of the safety-critical `types` declare no language (`hreflang`), so the resolver gives them to a request in any language without saying so. `warning.languageGap`: for each of `gaps`, the safety-critical `type` has no link in the languages `missing` that other links of the record have; a request in one of them receives the type in another language, with the header `Resolution-Fallback: language`.

| Field | Required | Type | Meaning |
|---|---|---|---|
| `code` | yes | string (one of `warning.walkUp`, `warning.productLevel`, `warning.nearDuplicate`, `warning.noLanguage`, `warning.languageGap`) |  |
| `params` | yes | object |  |

### Schema: Stats

| Field | Required | Type | Meaning |
|---|---|---|---|
| `period` | yes | object |  |
| `usage` | yes | object |  |
| `quality` | yes | object |  |
| `records` | yes | object |  |

### Schema: WhoAmI

| Field | Required | Type | Meaning |
|---|---|---|---|
| `key` | yes | object |  |
| `organisation` | yes | string or null | Null for the operator's keys |
| `rateLimit` | yes | object |  |
| `resolver` | no | string |  |

## Authentication

- `apiKey`: http bearer — An API key from the portal (API keys); shown once when it is created.
