# Role → Route/Callback Capability Matrix (Item 16)

Scope: which roles may reach each financial / adviser / auditor surface, and where a
surface has **no server-side capability check**. Source of truth is the code, not this
document; every cell cites the enforcing symbol.

## 1. Roles

**Platform / society roles** (`app/security/authorization.py` `DEFAULT_CAPABILITIES`):

`platform_operator`, `society_admin`, `society_secretary`, `society_president`,
`committee_member`, `treasurer`, `accountant`, `supervisor`, `staff`, `auditor`,
`resident_owner`, `resident_tenant`, `resident_family`, `resident_visitor`, `vendor`,
`security_staff`.

**Adviser logins** (`app/security/adviser_access.py` `CAPABILITIES`): a single login with
`role='adviser'` whose `kind` is one of `auditor`, `ca`, `advocate`. Reach is fixed there
and re-checked on every callback via `adviser_access.require()` / `may()`; an appointment
not in force is refused (`fn_adviser_in_force`).

## 2. Capability model (abridged)

| Role | Key capabilities (abridged) |
|------|------------------------------|
| `platform_operator` | platform rules + SQL inspect only; **no tenant data** (`authorization.py:225`) |
| `society_admin` / `society_secretary` | roles, enrollment, concerns, polls, channels, events |
| `society_president` | concerns, polls, channels, events, payment **approve**, report export |
| `committee_member` | concern triage/assign |
| `treasurer` | payment approve/reverse, reconcile, period close, report export, tax rates |
| `accountant` (the society's CA) | receipt/payment prepare, post, report export, tax rates |
| `supervisor` | concern triage and assign (to staff and security), staff roster (no finance, no gate visitor) |
| `staff` | none (read-only UI) |
| `auditor` (default role) | `AUDIT_VIEW`, `REPORT_EXPORT` only |
| `resident_owner` | self view, own finance, poll vote |
| `resident_tenant` / `resident_family` | common resident read |
| `resident_visitor` | self view only |
| `vendor` | self view/update, concern bid, self finance, event ticket |
| `security_staff` | gate visitor process |
| adviser `auditor` / `ca` | ledger, statements, resolutions, agreements, appointments, export (read-only) |
| adviser `advocate` | resolutions, agreements, appointments only — **every ledger read refused** |

## 3. Adviser / auditor read + write surface

✓ = allowed · ✗ = denied · — = not applicable. Cells cite the enforcing code.

| Surface (route / callback) | admin | accountant | treasurer | auditor (role) | adviser auditor | adviser ca | adviser advocate | resident | vendor |
|---|---|---|---|---|---|---|---|---|---|
| `GET /api/statements` (`api.py` `FINANCIAL_ROLES`) | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| `GET /api/msme/compliance` (`FINANCIAL_ROLES`) | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| `GET /api/statements/trial-balance/export` (`FINANCIAL_ROLES`) | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Adviser ledger export (`adviser_portal_callbacks.adviser_export` → `adviser_export.ledger_csv` → `adviser_access.require(uid,"export")`) | — | — | — | — | ✓ | ✓ | ✗ | — | — |
| Auditor run/load/run_checks (`auditor_callbacks._scope` requires `role=='auditor'`) | ✗ | ✗ | ✗ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Adviser appointment prepare (`adviser_callbacks.adv_init/adv_save` → `ad.may_prepare`) | ✓ | ✗ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Adviser appointment sign (`adviser_callbacks.adv_sign` → `ad.signing_roles`) | ✗ | ✗ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Document download (`document_routes._scope` requires `role=='admin'`) | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Evidence download (`evidence_routes._scope` requires `role=='admin'`) | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

Deny tests for the auditor/adviser cells live in
`test/test_authorization_core.py` (`test_auditor_cannot_*`, `test_advocate_cannot_read_ledger`,
`test_auditor_ca_can_read_ledger_and_export`, `test_adviser_access_capabilities_known`).

## 4. Routes / callbacks with NO role or capability check

These rely only on authentication (or are public by design). None of them serve
adviser/auditor-restricted financial data; the financial surfaces in §3 all carry a
role/capability check.

| Route | Guard | Assessment |
|-------|-------|------------|
| `GET /` , `GET /health` (`web.py`) | none | public (health / landing) — intentional |
| `POST /auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/check`, `/auth/societies` (`auth.py`) | `login_required` / none | authentication endpoints — intentional |
| `GET /verify/certificate/<id>`, `GET /verify/<kind>/<id>` (`verify.py`) | none | public tamper/signature verification — intentional |
| `GET /scan/qr` (`scan.py`) | `login_required` + rate limit | own-user QR scan; no financial data |
| `GET /sse/events` (`sse.py`) | `login_required` | streams the session's own society events only |
| `POST /push/subscribe`, `/push/delete`, `/push/fcm`, `/push/fcm/delete` (`push_routes.py`) | `Authorization` bearer (`_bearer_user_id`) | token-scoped to the caller |
| `POST /esign/callback/<vendor_request_id>` (`esign_routes.py`) | vendor request token | vendor-signed callback — intentional |

**Callback layer:** every Dash callback is wrapped with `@require_session`
(`app/security/guards.py`); capability-gated callbacks additionally call
`policy.authorize(...)` / `adviser_access.require(...)`. A callback that only has
`@require_session` and no capability call is reachable by any authenticated role, but the
adviser/auditor financial surfaces are all capability-gated (§3), so an adviser login
(`role='adviser'`, no `DEFAULT_CAPABILITIES`) is denied by the capability check on those.

## 5. Unfixed gaps (with reason)

1. **No exhaustive per-callback matrix (389 callbacks).** The capability decision is
   centralised in `policy.authorize` / `adviser_access`, not duplicated per callback, so a
   hand-written 389-row matrix would drift and add no enforcement. The authoritative matrix
   is `DEFAULT_CAPABILITIES` + `adviser_access.CAPABILITIES`, both asserted frozen/known by
   `test_authorization_core.py`. Reason: centralised enforcement is stronger than a doc.
2. **`GET /sse/events` and `GET /scan/qr` are login-only.** They are scoped to the caller's
   own session society/user and expose no cross-tenant or financial data, so no capability
   check was added. Reason: no data reachable that a capability would protect.
3. **Public `verify.*` pages.** Must stay reachable without login to be useful as tamper
   checks. Reason: by design.
4. **Live schema drift on the diagnostic function.** `fn_check_depreciation_on_fund_accounts`
   declares `TEXT` columns but the live DB's `accounts.name` is `varchar(100)`, so the
   function errors on that DB (the equivalent `::text` query works). Reason: seed/live drift,
   tracked separately; does not affect role gating.