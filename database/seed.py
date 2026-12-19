#!/usr/bin/env python3
# database/seed.py
"""
EstateHub — comprehensive demo/seed data.

  This seed is written for the block chart-of-accounts scheme
  (1000=Assets, 2000=Liabilities, 3000=Equity, 4000=Income, 5000=Expenses).
  Every acc_id in ACCOUNTS (mutuality_nature/tds_section are now inline fields
  on each ACCOUNTS row itself, not separate id-keyed dicts — see the comment
  above the ACCOUNTS list), BF_VALUES, SIMPLE_ASSETS, INSTRUMENT_PURCHASES,
  FULLY_DEPRECIATED_ASSET, EVENTS, RECEIPT_TYPES, and UP_AOA_ACCOUNT_MAPPINGS
  reflects the new IDs.

  estatehub.sql is the single source of truth for the schema; it carries no
  IF NOT EXISTS / DROP IF EXISTS guards, so it is installed onto an empty
  schema by database/migrate.py (or database/reset_database.py). This seed is
  run afterwards by migrate.py --seed and is fully idempotent: safe to run
  repeatedly.

  FINANCIAL YEAR SCOPE
  --------------------
  Everything the seed *does* belongs to one financial year: FY 2026-27,
  1-Apr-2026 to 31-Mar-2027, truncated at 30-Sep-2026 (SEED_FY_START /
  SEED_CUTOFF_DATE). A single FY therefore reconciles on its own, with no
  cross-year stitching in the statements, reconciliation or CA pack.

  Two kinds of pre-FY date remain, both opening balances rather than activity,
  both declared with opening=True so the FY-start floor skips them:
    * the four disposed DEPOSIT_PURCHASES (bought 2024-12 to 2025-11) and the
      written-down FULLY_DEPRECIATED_ASSET (2019), whose purchase dates are the
      cost basis the capital-gains holding period is measured from — without
      them the STCG/LTCG and STCL/LTCL disposal cases all collapse to
      short-term;
    * every statutory/compliance effective_from in STATE_COMPLIANCE_THRESHOLDS
      and the regime profiles in legal_reference.py, which are the real commencement dates of Acts,
      Rules and circulars and must not be back-dated to the seed's window.

  audit_seed_invariants() re-checks both ends of the window against the rows
  actually written, counting opening-balance legs separately rather than
  hiding them, and the seed refuses to report success if anything else falls
  outside FY 2026-27.

  What it seeds (society_id = 1, "Sunrise Residency"):
    * Society (id=1) + master admin + admin, 21 apartment owners (9 original
      + the 12 office-bearer flats in Block C), 12 vendors, 12 security guards,
      the society's employee logins (accountant, auditor, supervisor, staff)
      and family / tenant / visitor members (from USERS below).
  * The Managing Committee: President, Secretary and 10 Working Committee
    members. Each holds a flat (committee_offices, appointed through
    fn_appoint_office_bearer so bye-law 7 is enforced) AND the matching RBAC
    role (user_role_assignments: society_president / society_secretary /
    committee_member). The Accountant also holds the 'accountant' assignment.
    The admin keeps the treasurer post until a Treasurer is elected, and holds
    secretary only while no Secretary is seated.
  * 82 chart-of-accounts rows (block scheme), has_bf/drcr_bf already
    flagged inline.
  * societies.primary_bank_account_id -> SBI (id 1311 under BkAc 1310).
  * Opening (BF) balances — round numbers for easy inspection, sized so
    Cash-in-Hand and Capital Account are never negative (2026-09 CA-audit
    fix; see BF_VALUES below for the full derivation):
    CiH 300,000 Dr, SBI 300,000 Dr, ICICI 50,000 Dr, Furniture 10,000 Dr,
    Investments 10,000 Dr, Sundry Creditors 0, Sundry Debtors 330,000 Dr
    (on leaf 1510 "Sundry Debtors (Digital)"), CapAc 1,000,000 Cr.
    Sundry Debtors carries the balancing Dr receivable so that
    Assets (CiH+SBI+ICICI+Furniture+Investments+SDr = 1,000,000 Dr) equals
    Liabilities+Equity (CapAc = 1,000,000 Cr) exactly.
  * Two distinct apartment maintenance-charge histories:
        - A-101: society-default rate-based (apartment_size * rate)
        - B-202: apartment-specific FIXED apt_maintenance_amount
  * Depreciable-asset ledger for the Instruments account (1130), mirroring
    ld.xlsx sheets 'Inst' -> 'Dep' -> 'InExp':
        - BF instruments value implied by BF_VALUES (Investments, not
          Instruments, carries the BF here — Instruments' own BF is 0
          under the round-number scheme)
        - one purchase before 1-Sep  -> full-rate depreciation
        - one purchase after  1-Sep  -> HALF-rate depreciation
        - one old instrument fully written down (book_value = 0) but
          still in use (disposed = FALSE)
        - year-end journal: Dr Depreciation (5110) / Cr Accumulated Depreciation (1190)
  * Security roster + gate_access role='SEC' attendance rows.
  * Receipts: one admin-created CONFIRMED receipt, one security-created
    UNCONFIRMED (pending) receipt.
  * Salary: roster-driven auto-generated PENDING payables, plus one
    salary paid straight to `expenses` as PENDING.
  * Receivables: auto-generated from apt_charges_fines_basis via
    fn_auto_generate_receivables, then one deliberate apartment
    overpayment (B-202) to exercise fn_apply_advance_credit's FIFO drawdown.
  * Polls: one active poll, one closed poll with results declared.

Usage
-----
    python3 database/seed.py                   # standalone run
    python3 database/seed.py --list-societies  # show the seedable societies and their demo_data folders
    python3 database/seed.py                   # every society: Sunrise Residency (1) + Apple Farms (2)
    python3 database/seed.py --society sunrise # ONLY the societies named: sunrise, apple_farms, or all
    python3 database/seed.py --society apple_farms --overwrite   # delete Apple Farms (asks first; --yes skips) and rebuild it
    python3 database/seed.py --history         # Sunrise WITH FY 2025-26 history posted through Historical Upload
                                               # (only Sunrise has history data; --history NAME picks societies)
    python3 database/seed.py -i                # ask which societies, overwrite, history
    python3 database/seed.py --write-demo-files  # also (re)write generated files under demo_data/ (bank statements)
    python3 database/migrate.py --seed         # migrate.py delegates here
"""

import os
import re
from decimal import Decimal
import sys
import logging
import random
import string
import argparse
import hashlib
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from database.money import D, money, rupee  # noqa: F401  (Plan v4 C.9: rupee amounts are Decimal)

from dotenv import load_dotenv
load_dotenv(override=False)

import psycopg2
import psycopg2.extras
from werkzeug.security import generate_password_hash

from db_config import connection_params, describe_target  # noqa: E402


def _seed_signing_secret(plaintext: str):
    """One-way hash of the demo society's step-up password (it signs nothing; keys are made by ensure_society_keys)."""
    return generate_password_hash(plaintext)


class _ConnDB:
    """Adapter so signing_service can run on the seed's own connection."""
    def __init__(self, conn):
        self.conn = conn

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as c:
            c.execute(sql, params)
            if fetch_one:
                r = c.fetchone()
                return dict(r) if r else None
            if fetch_all:
                return [dict(r) for r in c.fetchall()]
        return None


def _seed_signing_keys(conn, society_id: int):
    """Four signing keys for the demo society. Needs SECRET_VAULT_KEY; without it the society keeps unsigned QR."""
    try:
        from app.services.signing_service import ensure_society_keys
        made = ensure_society_keys(society_id, None, db=_ConnDB(conn))
        conn.commit()
        if made:
            print(f"  ✓ Signing keys created: {', '.join(made)}")
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        print(f"  ⚠️  Skipping signing keys (SECRET_VAULT_KEY not configured?): {e}")


def _seed_ledger_anchor(conn, society_id: int):
    """Anchor and sign the finished demo ledger, so the signed-anchor check and the compliance certificate start
    from a real anchor (Plan v4, C.2). Runs after the chain is rebuilt; needs the society's SIGNING_LEDGER key
    (so SECRET_VAULT_KEY). A seed without the key still completes, and the anchor check then reports no anchor."""
    try:
        from app.security.ledger_anchor import anchor_society
        a = anchor_society(society_id, None, "manual", db=_ConnDB(conn))
        conn.commit()
        print(f"  ✓ Ledger anchored and signed: seq {a['ledger_seq']} ({a['row_count']} entries)")
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        print(f"  ⚠️  Skipping ledger anchor (needs SECRET_VAULT_KEY and the society's signing keys): {e}")


logging.basicConfig(level=logging.INFO, format="  %(message)s")
log = logging.getLogger(__name__)


# ═════════════════════════════════════════════════════════════════════════════
# SEED DATA RULES
# ═════════════════════════════════════════════════════════════════════════════
#   0. The dataset belongs to ONE financial year — FY 2026-27, i.e.
#      1-Apr-2026 .. 31-Mar-2027 — and stops at 30-Sep-2026 (see the two
#      constants below). Every receipt, expense, purchase, disposal, journal,
#      accrual, roster shift and event date must land inside that window, so a
#      single FY report, reconciliation or CA pack can be produced without
#      stitching several years together. Acquisition dates earlier than the FY
#      start are opening-balance facts, not activity: the assets and
#      investments the society already owned on 1-Apr-2026. They carry the
#      cost basis the STCG/LTCG permutation cases below depend on, and they
#      are declared with opening=True so _guard() checks them against the
#      cutoff only.
#   1. Every transaction is dated on or before 30-Sep-2026.
#   2. No single cash-mode transaction exceeds Rs 2,500 — anything larger is
#      booked through the bank (BANK_MODE).
#   3. Cash-in-Hand never goes negative in the running balance (follows from
#      rule 2 + the Rs 300,000 opening balance, and is re-checked by
#      audit_seed_invariants() after every run).
#
# Rules 0-1 also cover postings that the SQL functions stamp with CURRENT_DATE
# (receivable accruals, FIFO dues payments): the seed re-dates those itself —
# see _redate_receivable_accruals() / _redate_postings_since().
SEED_FY         = 2026                          # START year; FY 2026-27 = Apr-2026..Mar-2027
SEED_FY_START   = date(2026, 4, 1)              # first day of the seeded financial year
SEED_CUTOFF_DATE = date(2026, 9, 30)            # last permitted transaction date
CASH_LIMIT       = 2500.00             # max single cash-mode transaction (Rs)
# 'bank' is accepted by transactions, receipts AND expenses. (neft/rtgs/imp are
# only valid on transactions/receipts, and fn_buy_asset / fn_buy_deposit also
# write an expenses row, so they cannot be used for purchases.)
BANK_MODE        = "bank"
DEPOSIT_MODE     = BANK_MODE


def _guard(label: str, when, amount: float, mode: str, opening: bool = False):
    """Raise if one seed transaction breaks the date or cash-limit rule.

    opening=True marks a pre-FY acquisition date (an asset or investment the
    society already held when the financial year opened). Those are exempt from
    the FY-start floor — they are the opening balance, not this year's
    activity — but must still respect the cutoff."""
    d = when if isinstance(when, date) else date.fromisoformat(str(when))
    if d > SEED_CUTOFF_DATE:
        raise ValueError(f"seed rule: {label} is dated {d}, after {SEED_CUTOFF_DATE}")
    if not opening and d < SEED_FY_START:
        raise ValueError(f"seed rule: {label} is dated {d}, before the FY start "
                         f"{SEED_FY_START} — seed activity must stay inside one "
                         f"financial year (mark an opening balance with opening=True)")
    if mode == "cash" and float(amount) > CASH_LIMIT:
        raise ValueError(f"seed rule: {label} is a cash transaction of {amount:,.2f} "
                         f"(limit {CASH_LIMIT:,.0f}) — use a bank mode")


# ═════════════════════════════════════════════════════════════════════════════
# CONNECTION
# ═════════════════════════════════════════════════════════════════════════════

def get_conn():
    try:
        conn = psycopg2.connect(
            **connection_params(),
            cursor_factory=psycopg2.extras.RealDictCursor,
            connect_timeout=20,
            options="-c lock_timeout=15000 -c statement_timeout=180000",
        )
        conn.autocommit = False
        return conn
    except Exception as exc:
        print(f"❌  Cannot connect: {exc}")
        sys.exit(1)


def _one(cur, sql, params=None):
    cur.execute(sql, params or ())
    return cur.fetchone()


# ═════════════════════════════════════════════════════════════════════════════
# CHART OF ACCOUNTS — block scheme
# ═════════════════════════════════════════════════════════════════════════════
#
# Block layout:
#   1000  Assets                (root for all Dr-natured holding accounts)
#   2000  Liabilities           (root for all Cr-natured obligations)
#   3000  Equity / Reserves     (Capital Account + specific reserves)
#   4000  Income                (mutual + non-mutual)
#   5000  Expenses              (P&L — Income Expenditure A/c + leaves)
#
# (acc_id, name, tab, header, parent_id, drcr_ac, has_bf, dep_pct)

# mutuality/tds_section were previously two separate dicts
# (MUTUALITY_NATURE_MAP / TDS_SECTION_MAP, rekeyed by account id) applied
# during insert below — every new account needed editing in three places
# (the row itself, plus either/both side-maps) to be fully tagged, and
# nothing enforced that the id used in a side-map still matched a real row
# (that's exactly how TDS_SECTION_RATE_SEED ended up with two colliding
# '194C' rows in an earlier audit — a silent id mismatch is invisible when
# the tag lives in a separate dict). mutuality/tds_section are now the last
# two fields on each row itself, right next to depreciation_percent, so a
# new or edited account is fully tagged in one place. `None` for a field
# means what it always meant here: mutuality is meaningless outside Income
# accounts, and tds_section only applies to a handful of Expense accounts
# subject to TDS deduction — both stay NULL on every other account, exactly
# as the two side-maps' `.get(aid)` (defaulting to None) did before.
ACCOUNTS = [
    # ── Root ─────────────────────────────────────────────────────────────
    (1,     "Balance Sheet Root",         "Bal",        "Balance Sheet",            None, None, False, 100, None, None),

    # ── 1000 Assets ──────────────────────────────────────────────────────
    (1000,  "Assets",                     "As",         "Assets",                      1, "Dr", False, 100, None, None),
    (1100,  "Fixed Assets",               "FA",         "Fixed Assets",             1000, "Dr", False, 100, None, None),
    (1110,  "Immovable Assets",           "ImAs",       "Immovable Assets",         1100, "Dr", True,  100, None, None),
    (1120,  "Furniture",                  "Fur",        "Furniture",                1100, "Dr", True,   10, None, None),
    (1130,  "Instruments",                "Inst",       "Instruments & Tools",      1100, "Dr", True,   15, None, None),
    (1140,  "Machinery",                  "Mch",        "Machinery",                1100, "Dr", True,   15, None, None),
    (1150,  "Car",                        "Car",        "Car",                      1100, "Dr", True,   15, None, None),
    (1160,  "Computers",                  "Comp",       "Computers",                1100, "Dr", True,   40, None, None),
    (1170, "Generator",                   "Gen",        "Generator",                1100, "Dr", True,   15, None, None),
    (1190,  "Accumulated Depreciation",   "Adp",        "Accumulated Depreciation", 1100, "Cr", True,  100, None, None),
    (1200,  "Non-Current Investments", "Inv",        "Non-Current Investments",   1000, "Dr", True,  100, None, None),
    (1300,  "Current Assets",             "CA",         "Current Assets",           1000, "Dr", False, 100, None, None),
    (1310,  "Bank Accounts",              "BkAc",       "Bank Accounts",            1300, "Dr", False, 100, None, None),
    (1311,  "SBI A/c - Society",          "SBI",        "SBI A/c - Society",        1310, "Dr", True,  100, None, None),
    (1312,  "ICICI A/c - Society",        "ICICI",      "ICICI A/c - Society",      1310, "Dr", True,  100, None, None),
    (1320,  "Deposits (Assets)",          "Dp",         "Deposits (Assets)",        1300, "Dr", True,  100, None, None),
    (1330,  "Cash-in-hand",               "CiH",        "Cash-in-hand",             1300, "Dr", True,  100, None, None),
    (1340,  "Input Tax Credit (RCM)",     "ITCRCM",     "Input Tax Credit — RCM (recoverable)", 1300, "Dr", True,  100, None, None),
    (1350,  "TDS and Advance Tax Receivable", "TAR",   "TDS and Advance Tax Receivable", 1300, "Dr", True,  100, None, None),
    (1360,  "Interest Accrued on Deposits", "IAD",    "Interest Accrued on Deposits", 1300, "Dr", True,  100, None, None),
    (1370,  "Prepaid Expenses",           "Pre",        "Prepaid Expenses",         1300, "Dr", True,  100, None, None),
    (1400,  "Loans & Advances Given",     "LAG",        "Loans & Advances Given",   1000, "Dr", True,  100, None, None),
    (1410,  "Loans to Owners",            "LnOwn",      "Loans & Advances Given — Owners", 1400, "Dr", True,  100, None, None),
    (1500,  "Sundry Debtors",             "SDr",        "Sundry Debtors",           1000, "Dr", False, 100, None, None),
    (1510,  "Sundry Debtors (Digital)",   "SDrDig",     "Sundry Debtors (Digital)", 1500, "Dr", True,  100, None, None),
    (1520,  "Sundry Debtors (Cash)",      "SDrCash",    "Sundry Debtors (Cash)",    1500, "Dr", True,  100, None, None),
    (1530,  "Provision for Doubtful Debts", "PDD",     "Provision for Doubtful Debts (contra)", 1500, "Cr", True,  100, None, None),

    # ── 2000 Liabilities ─────────────────────────────────────────────────
    (2000,  "Liabilities",                "Lb",         "Liabilities",                 1, "Cr", False, 100, None, None),
    (2100,  "Non-Current Liabilities",    "NCL",        "Non-Current Liabilities",  2000, "Cr", False, 100, None, None),
    (2110,  "Loans & Advances Taken",     "LAT",        "Loans And Advances Taken", 2100, "Cr", True,  100, None, None),
    (2120,  "Long-term Provisions",       "LTP",        "Long-term Provisions",     2100, "Cr", True,  100, None, None),
    (2200,  "Current Liabilities",        "CL",         "Current Liabilities",      2000, "Cr", False, 100, None, None),
    (2210,  "CGST Payable",               "CGST",       "CGST Payable",             2200, "Cr", True,  100, None, None),
    (2220,  "SGST Payable",               "SGST",       "SGST Payable",             2200, "Cr", True,  100, None, None),
    (2230,  "CGST Payable (RCM)",         "CGSTRCM",    "CGST Payable (Reverse Charge)",        2200, "Cr", True,  100, None, None),
    (2231,  "SGST Payable (RCM)",         "SGSTRCM",    "SGST Payable (Reverse Charge)",        2200, "Cr", True,  100, None, None),
    (2232,  "IGST Payable (RCM)",         "IGSTRCM",    "IGST Payable (Reverse Charge, inter-state RCM)", 2200, "Cr", True,  100, None, None),
    (2240,  "Sundry Creditors",           "SCr",        "Sundry Creditors",         2200, "Cr", True,  100, None, None),
    (2250,  "Provisions",                 "Prov",       "Provisions",               2200, "Cr", True,  100, None, None),
    (2255,  "Provision for Income Tax",   "PIT",        "Provision for Income Tax", 2200, "Cr", True,  100, None, None),
    (2260,  "Outstanding Expenses",       "OEX",        "Outstanding Expenses",     2200, "Cr", True,  100, None, None),
    (2270,  "Advance Maintenance from Members", "AMM", "Advance Maintenance from Members", 2200, "Cr", True,  100, None, None),
    (2280,  "Deposits Received",          "DPR",        "Deposits Received",        2200, "Cr", True,  100, None, None),
    (2290,  "TDS Payable",                "TDSP",       "TDS Payable",              2200, "Cr", True,  100, None, None),
    (2295,  "Statutory Dues Payable",     "SDP",        "Statutory Dues Payable",   2200, "Cr", True,  100, None, None),

    # ── 3000 Equity / Reserves & Funds ───────────────────────────────────
    (3000,  "Equity / Reserves & Funds",  "Eq",         "Equity",                      1, "Cr", False, 100, None, None),
    (3100,  "Capital Account",            "CapAc",      "Capital Account",          3000, "Cr", True,  100, None, None),
    (3200,  "Reserves & Funds",           "Res",        "Reserves & Funds",         3000, "Cr", False, 100, None, None),
    (3210,  "Sinking Fund Reserve",       "SinkFund",   "Sinking Fund Reserve",     3200, "Cr", True,  100, None, None),
    (3220,  "Repair & Maintenance Fund Reserve", "RepFund", "Repair Fund Reserve",   3200, "Cr", True,  100, None, None),
    (3230,  "Corpus Fund",                "CorpusFund", "Corpus Fund",              3200, "Cr", True,  100, None, None),
    (3240,  "Earmarked Gifts Fund", "Gifts",      "Gifts Received (Earmarked Fund)", 3200, "Cr", True,  100, None, None),
    (3270,  "Major Repair Fund (Transfer Fee)", "MajRepFund", "Major Repair Fund",       3200, "Cr", True,  100, None, None),
    (3280,  "Depreciation Fund",          "DepFund",    "Depreciation Fund",        3200, "Cr", True,  100, None, None),
    (3300,  "Accumulated Surplus / (Deficit)", "ACS",  "Accumulated Surplus / (Deficit)", 3000, "Cr", True,  100, None, None),

    # ── 4000 Income ──────────────────────────────────────────────────────
    (4000,  "Income",                     "Inc",        "Income",                      1, "Cr", False, 100, None, None),
    (4100,  "Income Other Source",        "IncOther",   "Income other source",      4000, "Cr", False, 100, None, None),
    (4110,  "Interest Income",            "IncInt",     "Interest Income",          4100, "Cr", False, 100, None, None),
    (4111,  "Bank Interest",              "IntBK",      "Bank Interest",            4110, "Cr", False, 100, "non_mutual", None),
    (4112,  "Saving Interest",            "IntSav",     "Saving Interest",          4110, "Cr", False, 100, "non_mutual", None),
    (4113,  "FD Interest",                "IntFD",      "FD Interest",              4110, "Cr", False, 100, "non_mutual", None),
    (4114,  "Exempt Income",              "IncExmpt",   "Exempt Income",            4110, "Cr", False, 100, None, None),
    (4115,  "Due Interest",               "IntDue",     "Maintenance Due Interest", 4110, "Cr", False, 100, "mutual", None),
    (4116,  "Interest on Owner Loans",    "IntOwnLn",   "Interest on Owner Loans",  4110, "Cr", False, 100, "mutual", None),
    (4120,  "Profit on Sale of Assets",   "SellAs",     "Profit on Sale of Assets", 4100, "Cr", False, 100, "non_mutual", None),
    (4130,  "Property Income",            "PropInc",    "Property Income",          4100, "Cr", False, 100, "non_mutual", None),
    (4140,  "Donations & Gifts Received", "DonInc",     "Donations & Gifts Received (General)", 4100, "Cr", False, 100, "non_mutual", None),
    (4200,  "Member Contributions",       "MemCon",     "Member Contributions",     4000, "Cr", False, 100, None, None),
    (4210,  "Society Maintenance Charge", "SocM",       "Society Maintenance Charge", 4200, "Cr", False, 100, "mutual", None),
    (4220,  "Society Fine",               "SocF",       "Society Fine Charge",      4200, "Cr", False, 100, "mutual", None),
    (4230,  "Society Charge",             "SocC",       "Society Fees",             4200, "Cr", False, 100, "mutual", None),
    (4240,  "Event Ticket",               "EventT",     "Event Ticket",             4200, "Cr", False, 100, "mutual", None),
    (4241,  "Holi Ticket",                "HoliT",      "Holi Ticket",              4240, "Cr", False, 100, "mutual", None),
    (4242,  "Diwali Ticket",              "DiwaliT",    "Diwali Ticket",            4240, "Cr", False, 100, "mutual", None),

    # ── 5000 Expenses ────────────────────────────────────────────────────
    (5000,  "Expenses",                   "Exp",        "Expenses",                    1, "Dr", False, 100, None, None),
    (5100,  "Expenditure",                "InExp",      "Expenditure Account",       5000, "Dr", False, 100, None, None),
    (5110,  "Depreciation",               "Dep",        "Depreciation Account",      5100, "Dr", False, 100, None, None),
    (5111,  "Staff PF/ESI and Welfare",   "PFWE",       "Staff PF/ESI and Welfare",  5100, "Dr", False, 100, None, None),
    (5120,  "Rent Paid",                  "RentPaid",   "Rent Paid",                 5100, "Dr", False, 100, None, None),
    (5130,  "Miscellaneous",              "Misc",       "Miscellaneous",             5100, "Dr", False, 100, None, None),
    (5140,  "Vehicle Expenditure",        "VehExp",     "Vehicle Expenditure",       5100, "Dr", False, 100, None, None),
    (5150,  "Salary",                     "Salary",     "Salary",                    5100, "Dr", False, 100, None, None),
    (5160,  "Phone Charges",              "PhoneChrg",  "Phone Charges",             5100, "Dr", False, 100, None, None),
    (5170,  "Electricity",                "Elec",       "Electricity",               5100, "Dr", False, 100, None, None),
    (5180,  "Water Tax",                  "WTax",       "Water Tax",                 5100, "Dr", False, 100, None, None),
    (5190,  "House Tax",                  "HTax",       "House Tax",                 5100, "Dr", False, 100, None, None),
    (5101,  "Insurance Paid",             "Insur",      "Insurance Premium Paid",    5100, "Dr", False, 100, None, None),
    (5102,  "Repair and Maintenance",     "RM",         "Repair and Maintenance",    5100, "Dr", False, 100, None, "194C"),
    (5103,  "Stationery",                 "Statn",      "Stationery",                5100, "Dr", False, 100, None, None),
    (5104,  "Generator Charges",          "GenC",       "Generator Charges",         5100, "Dr", False, 100, None, None),
    (5105,  "Accountant Fee",             "AcctF",      "Accountant Fee",            5100, "Dr", False, 100, None, "194J"),
    (5106,  "Audit Fee",                  "AuditF",     "Audit Fee",                 5100, "Dr", False, 100, None, "194J"),
    (5107,  "Lift AMC",                   "Lift",       "Lift AMC",                  5100, "Dr", False, 100, None, "194C"),
    (5108,  "Intercom AMC",               "Inter",      "Intercom AMC",              5100, "Dr", False, 100, None, "194C"),
    (5109,  "CCTV AMC",                   "CCTV",       "CCTV AMC",                  5100, "Dr", False, 100, None, "194C"),
    (5115,  "Interest on Borrowings",     "IntB",       "Interest on Borrowings",    5100, "Dr", False, 100, None, None),
    (5116,  "Bank Charges",               "Bank",       "Bank Charges",              5100, "Dr", False, 100, None, None),
    (5117,  "Legal and Professional",     "Legl",       "Legal and Professional",    5100, "Dr", False, 100, None, None),
    (5118,  "Security Services",          "Secu",       "Security Services",         5100, "Dr", False, 100, None, None),
    (5119,  "Housekeeping and Gardening", "HouK",       "Housekeeping and Gardening",5100, "Dr", False, 100, None, None),
    (5121,  "Event Expenses",             "Even",       "Event Expenses",            5100, "Dr", False, 100, None, None),
    (5122,  "Bad Debts",                  "BadD",       "Bad Debts",                 5100, "Dr", False, 100, None, None),
    (5123,  "Loss on Sale of Assets",     "Loss",       "Loss on Sale of Assets",    5100, "Dr", False, 100, None, None),
    (5124,  "Penalties and Late Fees",    "PenL",       "Penalties and Late Fees",   5100, "Dr", False, 100, None, None),
    (5195,  "GST on Asset Disposal",      "GSTD",       "GST on Asset Disposal (sec 18(6)/Rule 44(6))", 5100, "Dr", False, 100, None, None),
    (5196,  "Gifts Given",                "Gift",       "Gifts & Donations Given",   5100, "Dr", False, 100, None, None),
    (5200,  "Duties Paid",                "DutyP",      "Duties Paid",               5000, "Dr", False, 100, None, None),
    (5210,  "Taxes Paid",                 "TaxP",       "Taxes Paid",                5000, "Dr", False, 100, None, None),
    (5220,  "Income Tax",                 "ITax",       "Income Tax",                5000, "Dr", False, 100, None, None),
]

# Statutory principal locks — the percentage of each fund's balance that law
# protects from being drawn down (accounts.statutory_lock_pct). Enforced by
# fn_process_fund_utilization, which refuses any utilization above the
# unlocked headroom.
#
# 3230 Corpus Fund at 100%: a builder's corpus handover is inviolable
# principal under UP RERA and the s.14(5) interest-free maintenance security. Only the
# interest it earns is the society's to spend, and that interest is credited
# to Interest Income (4110-4113), which is NOT locked — so the society is not
# left without access to the return on its corpus, only to the corpus itself.
#
# Deliberately absent: Capital Account (3100), Reserve (3220), Sinking (3210).
# Those are all spendable against a General Body resolution, so locking them
# would block legitimate, lawful utilisation rather than enforce a rule.
# An admin who wants a stricter local policy can raise a fund's lock from
# Settings > Accounts; the column is editable, not seeded-hardcoded.
def _fund_register():
    """schemes/fund_register.py: the UP AOA fund register (pure data, no app imports), so this script and the app agree."""
    import os
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from schemes import fund_register
    return fund_register


# Read from the register (account 3230, 100%). test_fund_register checks it against the accounts and SQL below.
STATUTORY_PRINCIPAL_LOCKS = _fund_register().principal_locks()

SOCIETY_ID = 1
APPLE_FARMS_ID = 2                      # fixed: Apple Farms is always society 2
HISTORY_MODE = False                    # set by --history: Sunrise gets FY 2025-26 history via Historical Upload

SOCIETY = {
    "name":             "Sunrise Residency",
    "PAN_number":       "ABCDE1234X",
    "TAN_number":       "BLRS12345E",
    "gstin":            "27AAAAA0000A1Z5",
    "address":          "12, MG Road, Sector 5, Agra, UP - 282001",
    "state":            "Uttar Pradesh",
    "email":            "admin@srr.com",
    "phone":            "9876543210",
    "secretary_name":   "Ramesh Kumar",
    "secretary_phone":  "9876543211",
    "secretary_email":  "secretary@srr.com",
    "secretary_sign":   "secretary_signature.png",   # bare filename -> /assets/1/<file>; copied by seed_images()
    "plan":             "Free",
    "plan_validity":    "2027-12-31",
    "calc_start_date":  "2026-04-01",
    "payment_qr":       "sunrise_qr.png",
    "logo":             "sunrise_logo.png",
    "login_background": "sunrise_bk.webp",
    "stepup_password_hash": _seed_signing_secret("Setup@2024"),
}

MASTER = {"email": "master@estatehub.com", "password": "Master@2024", "name": "Master Admin"}

USERS = [
    {"role": "admin",     "email": "admin@srr.com",    "password": "Admin@2024",
     "name": "Society Admin"},
    {"role": "apartment", "email": "owner1@srr.com",   "password": "Owner1@2024",
     "name": "Rajesh Sharma",   "flat_number": "A-101", "apartment_size": 1200,
     "mobile": "9811111111", "alt_mobile": "9811111112",
     "alt_address": "123, Main Street, Agra, UP - 282001",
     "apt_calc_start_date": "2026-04-01"},
    {"role": "apartment", "email": "owner2@srr.com",   "password": "Owner2@2024",
     "name": "Rahul Dev",   "flat_number": "A-201", "apartment_size": 1200,
     "mobile": "9821111111", "alt_mobile": "9821111112",
     "alt_address": "12, Charles Street, Agra, UP - 282005",
     "apt_calc_start_date": "2026-05-01"},
    {"role": "apartment", "email": "owner3@srr.com",   "password": "Owner3@2024",
     "name": "Priya Gupta",     "flat_number": "B-202", "apartment_size": 950,
     "mobile": "9822222222", "alt_mobile": "9822222223",
     "alt_address": "456, Secondary Road, Agra, UP - 282001",
     "apt_calc_start_date": "2026-06-01"},
    {"role": "vendor",    "email": "vendor1@srr.com",  "password": "Vendor1@2024",
      "business_name": "Speedy Plumbing", "name": "Raja bhaiyya", "service_type": "Plumbing",
      "mobile": "9833333333", "service_description": "Best plumber in town", "pan_number": "ABCDE1234F", "payee_type": "individual"},
    {"role": "vendor",    "email": "vendor2@srr.com",  "password": "Vendor2@2024",
      "business_name": "Green Gardeners", "name": "Babloo", "service_type": "Gardening",
      "mobile": "9844444444", "service_description": "Best Gardener", "pan_number": "FGHIJ5678K", "payee_type": "individual"},
    {"role": "security",  "email": "guard1@srr.com",   "password": "Guard1@2024",
     "name": "Ramu Singh",  "shift": "morning", "salary": 120, "mobile": "9855555555"},
    {"role": "security",  "email": "guard2@srr.com",   "password": "Guard2@2024",
     "name": "Shyam Yadav", "shift": "night",   "salary": 130, "mobile": "9866666666"},
    {"role": "apartment", "email": "owner4@srr.com",   "password": "Owner4@2024",
     "name": "Anjali Verma",     "flat_number": "A-102", "apartment_size": 1100,
     "mobile": "9877000001", "alt_mobile": "9877000002",
     "alt_address": "18, Green Park, Agra, UP - 282001",
     "apt_calc_start_date": "2026-04-01"},
    {"role": "apartment", "email": "owner5@srr.com",   "password": "Owner5@2024",
     "name": "Vikram Singh",     "flat_number": "A-103", "apartment_size": 1250,
     "mobile": "9877000003", "alt_mobile": "9877000004",
     "alt_address": "22, Civil Lines, Agra, UP - 282002",
     "apt_calc_start_date": "2026-04-01"},
    {"role": "apartment", "email": "owner6@srr.com",   "password": "Owner6@2024",
     "name": "Neha Kapoor",      "flat_number": "A-202", "apartment_size": 900,
     "mobile": "9877000005", "alt_mobile": "9877000006",
     "alt_address": "5, Fatehabad Road, Agra, UP - 282001",
     "apt_calc_start_date": "2026-05-01"},
    {"role": "apartment", "email": "owner7@srr.com",   "password": "Owner7@2024",
     "name": "Suresh Iyer",      "flat_number": "A-203", "apartment_size": 1300,
     "mobile": "9877000007", "alt_mobile": "9877000008",
     "alt_address": "9, Shastripuram, Agra, UP - 282001",
     "apt_calc_start_date": "2026-05-01"},
    {"role": "apartment", "email": "owner8@srr.com",   "password": "Owner8@2024",
     "name": "Meera Nair",       "flat_number": "B-101", "apartment_size": 1000,
     "mobile": "9877000009", "alt_mobile": "9877000010",
     "alt_address": "31, Kamla Nagar, Agra, UP - 282005",
     "apt_calc_start_date": "2026-06-01"},
    {"role": "apartment", "email": "owner9@srr.com",   "password": "Owner9@2024",
     "name": "Arjun Mehta",      "flat_number": "B-102", "apartment_size": 1150,
     "mobile": "9877000011", "alt_mobile": "9877000012",
     "alt_address": "44, Sanjay Place, Agra, UP - 282002",
     "apt_calc_start_date": "2026-06-01"},
    {"role": "apartment", "email": "family1@srr.com", "password": "Family1@2024",
     "name": "Arnav Sharma", "flat_number": "A-101", "user_type": "family", "mobile": "9811111121"},
    {"role": "apartment", "email": "family2@srr.com", "password": "Family2@2024",
     "name": "Riya Sharma", "flat_number": "A-101", "user_type": "family", "mobile": "9811111122"},
    {"role": "apartment", "email": "tenant1@srr.com", "password": "Tenant1@2024",
     "name": "Mohit Gupta", "flat_number": "A-201", "user_type": "tenant", "mobile": "9821111121"},
    {"role": "apartment", "email": "tenant2@srr.com", "password": "Tenant2@2024",
     "name": "Pooja Gupta", "flat_number": "A-201", "user_type": "tenant", "mobile": "9821111122"},
    {"role": "apartment", "email": "visitor1@srr.com", "password": "Visitor1@2024",
     "name": "Ajay Kumar", "flat_number": "B-202", "user_type": "visitor", "mobile": "9822222231"},
    {"role": "apartment", "email": "visitor2@srr.com", "password": "Visitor2@2024",
     "name": "Sunita Kumar", "flat_number": "B-202", "user_type": "visitor", "mobile": "9822222232"},
    {"role": "vendor",    "email": "vendor3@srr.com",  "password": "Vendor3@2024",
      "business_name": "Electrical Experts", "name": "Manoj Tiwari", "service_type": "Electrical",
      "mobile": "9877100001", "service_description": "Licensed electricians, 24x7 emergency call-out", "pan_number": "ELECP1234A", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor4@srr.com",  "password": "Vendor4@2024",
      "business_name": "WoodCraft Carpentry", "name": "Suresh Thakur", "service_type": "Carpentry",
      "mobile": "9877100002", "service_description": "Custom furniture repair and fittings", "pan_number": "WOODC5678B", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor5@srr.com",  "password": "Vendor5@2024",
      "business_name": "ColorMax Painters", "name": "Anil Rawat", "service_type": "Painting",
      "mobile": "9877100003", "service_description": "Interior and exterior painting specialists", "pan_number": "COLOR9012C", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor6@srr.com",  "password": "Vendor6@2024",
      "business_name": "PestFree Solutions", "name": "Ravi Kumar", "service_type": "Pest Control",
      "mobile": "9877100004", "service_description": "Odourless, eco-friendly pest control", "pan_number": "PESTF3456D", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor7@srr.com",  "password": "Vendor7@2024",
      "business_name": "SparkleClean Services", "name": "Geeta Devi", "service_type": "Housekeeping",
      "mobile": "9877100005", "service_description": "Deep cleaning and daily housekeeping staff", "pan_number": "SPARK7890E", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor8@srr.com",  "password": "Vendor8@2024",
      "business_name": "SecureTech Systems", "name": "Vikas Sharma", "service_type": "CCTV & Security",
      "mobile": "9877100006", "service_description": "CCTV installation and access-control systems", "pan_number": "SECUR1234F", "payee_type": "company"},
    {"role": "vendor",    "email": "vendor9@srr.com",  "password": "Vendor9@2024",
      "business_name": "CoolAir HVAC", "name": "Rakesh Yadav", "service_type": "AC Repair",
      "mobile": "9877100007", "service_description": "AC servicing, repair and installation", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor10@srr.com", "password": "Vendor10@2024",
      "business_name": "LiftCare Elevators", "name": "Prakash Jain", "service_type": "Elevator Maintenance",
      "mobile": "9877100008", "service_description": "AMC and breakdown support for society lifts", "payee_type": "company"},
    {"role": "vendor",    "email": "vendor11@srr.com", "password": "Vendor11@2024",
      "business_name": "Royal Caterers", "name": "Suman Bhatia", "service_type": "Catering",
      "mobile": "9877100009", "service_description": "Event and festival catering services", "payee_type": "firm"},
    {"role": "vendor",    "email": "vendor12@srr.com", "password": "Vendor12@2024",
      "business_name": "GreenScape Landscaping", "name": "Vijay Rathi", "service_type": "Landscaping",
      "mobile": "9877100010", "service_description": "Garden upkeep and landscaping design", "payee_type": "firm"},
    {"role": "security",  "email": "guard3@srr.com",   "password": "Guard3@2024",
     "name": "Mahesh Chand",  "shift": "evening", "salary": 125, "mobile": "9877200001"},
    {"role": "security",  "email": "guard4@srr.com",   "password": "Guard4@2024",
     "name": "Devendra Kumar", "shift": "morning", "salary": 120, "mobile": "9877200002"},
    {"role": "security",  "email": "guard5@srr.com",   "password": "Guard5@2024",
     "name": "Suraj Pal",     "shift": "night",   "salary": 135, "mobile": "9877200003"},
    {"role": "security",  "email": "guard6@srr.com",   "password": "Guard6@2024",
     "name": "Naresh Kumar",  "shift": "evening", "salary": 128, "mobile": "9877200004"},
    {"role": "security",  "email": "guard7@srr.com",   "password": "Guard7@2024",
     "name": "Bhola Nath",    "shift": "morning", "salary": 122, "mobile": "9877200005"},
    {"role": "security",  "email": "guard8@srr.com",   "password": "Guard8@2024",
     "name": "Chandan Singh", "shift": "night",   "salary": 140, "mobile": "9877200006"},
    {"role": "security",  "email": "guard9@srr.com",   "password": "Guard9@2024",
     "name": "Ajay Prasad",   "shift": "evening", "salary": 126, "mobile": "9877200007"},
    {"role": "security",  "email": "guard10@srr.com",  "password": "Guard10@2024",
     "name": "Vinod Kumar",   "shift": "morning", "salary": 121, "mobile": "9877200008"},
    {"role": "security",  "email": "guard11@srr.com",  "password": "Guard11@2024",
     "name": "Sanjay Tiwari", "shift": "night",   "salary": 138, "mobile": "9877200009"},
    {"role": "security",  "email": "guard12@srr.com",  "password": "Guard12@2024",
     "name": "Om Prakash",    "shift": "evening", "salary": 124, "mobile": "9877200010"},
]

# ── Managing Committee (office-bearers) + society employees ──────────────────────────────────────────────────
# Office-bearers are owners of their own flats (Block C), so nobody holds two posts and each flat's standing is its own.
# "office" -> committee_offices.office_code; "rbac_role" -> role_definitions.code held through user_role_assignments.
# These flats are billed from the month AFTER the seed runs (see seed_users), so on seed day they carry no arrears and
# bye-law 7 lets them stand; their terms start with the financial year.
OFFICE_TERM_START     = SEED_FY_START
OFFICE_RESOLUTION_REF = "GBM/2026-27/01"
SINGLE_SEAT_OFFICES   = ("president", "vice_president", "secretary", "joint_secretary", "treasurer")
# Deliberate error case: this committee member's flat is put into bye-law 7 arrears AFTER being seated, so the
# committee screen shows an "ineligible to stand" warning. audit_office_bearers expects exactly these flats.
ERROR_CASE_ARREARS_FLAT = "C-112"
EXPECTED_BYELAW7_FLATS  = (ERROR_CASE_ARREARS_FLAT,)
GRIEVANCE_OFFICER_EMAIL = "committee3@srr.com"      # Kavita Joshi, a Working Committee member
COMMITTEE_SIZE        = 10

_OFFICE_RBAC = {"president": "society_president", "secretary": "society_secretary",
                "vice_president": "committee_member", "joint_secretary": "committee_member",
                "treasurer": "treasurer", "working_committee_member": "committee_member"}


def _office_owner(email, password, name, flat, size, mobile, office):
    return {"role": "apartment", "email": email, "password": password, "name": name,
            "flat_number": flat, "apartment_size": size, "mobile": mobile,
            "alt_mobile": str(int(mobile) + 100),
            "alt_address": f"{flat}, Sunrise Residency, MG Road, Agra, UP - 282001",
            "billing_from_next_month": True,
            "office": office, "rbac_role": _OFFICE_RBAC[office]}


_COMMITTEE = [
    ("Sunita Agarwal", 1000), ("Harish Chandra", 1150), ("Kavita Joshi", 950), ("Mohan Lal Gupta", 1300),
    ("Deepa Saxena", 1050), ("Rakesh Bansal", 1200), ("Farhan Qureshi", 900), ("Lakshmi Menon", 1100),
    ("Gurpreet Singh", 1250), ("Nisha Chaturvedi", 1000),
]

USERS += [
    # The Secretary is the person already named on the society record (SOCIETY["secretary_*"]).
    _office_owner("president@srr.com", "President@2024", "Dr. Anil Mathur", "C-101", 1400,
                  "9878000001", "president"),
    _office_owner(SOCIETY["secretary_email"], "Secretary@2024", SOCIETY["secretary_name"], "C-102", 1200,
                  "9878000002", "secretary"),
] + [
    _office_owner(f"committee{i}@srr.com", f"Committee{i}@2024", name, f"C-{102 + i}", size,
                  str(9878000002 + i), "working_committee_member")
    for i, (name, size) in enumerate(_COMMITTEE, start=1)
] + [
    # The three remaining single-seat offices of the Managing Committee. With the President and Secretary above these
    # complete the five signing offices (bye-law: President, Vice-President, Secretary, Joint Secretary, Treasurer).
    _office_owner("vicepresident@srr.com", "VicePresident@2024", "Arvind Rao", "C-113", 1100, "9878000013", "vice_president"),
    _office_owner("jointsecretary@srr.com", "JointSecretary@2024", "Pooja Singhal", "C-114", 1000, "9878000014", "joint_secretary"),
    _office_owner("treasurer@srr.com", "Treasurer@2024", "Vikram Malhotra", "C-115", 1250, "9878000015", "treasurer"),
] + [
    # Society employees: each logs in to its own portal (users.role). They are not residents, so no linked_id.
    {"role": "accountant", "email": "accountant@srr.com", "password": "Accountant@2024",
     "name": "Sanjay Verma", "rbac_role": "accountant"},
    {"role": "auditor",    "email": "auditor@srr.com",    "password": "Auditor@2024",
     "name": "CA Meenakshi Rao"},
    {"role": "supervisor", "email": "supervisor@srr.com", "password": "Supervisor@2024",
     "name": "Dinesh Pandey"},
    {"role": "staff",      "email": "staff@srr.com",      "password": "Staff@2024",
     "name": "Kamla Devi"},
]

STAFF_LOGIN_ROLES = ("accountant", "supervisor", "staff", "auditor")


def _next_month_start(today=None):
    """First day of the month after `today`: where the office-bearer flats' billing begins."""
    d = today or date.today()
    return (d.replace(day=1) + timedelta(days=32)).replace(day=1)


# Event account_ids rekeyed to block IDs (SocC=4230, EventT=4240, HoliT=4241, DiwaliT=4242).
EVENTS = [
    {"title": "Annual General Meeting", "date": "2026-07-15",
     "time": "11:00:00", "venue": "Community Hall", "open_to": "all",
     "account_id": 4230,
     "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Yearly AGM for all residents to review society accounts and elect committee."},
    {"title": "Ganesh Chaturthi Celebration", "date": "2026-08-27",
     "time": "18:00:00", "venue": "Garden Area", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 100,
     "ticket_name2": "Child", "ticket_price2": 50,
     "description": "Society-wide celebration with puja, prasad and cultural programme."},
    {"title": "Independence Day Flag Hoisting", "date": "2026-08-15",
     "time": "08:00:00", "venue": "Main Gate", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Flag hoisting ceremony followed by sweets distribution for all residents."},
    {"title": "Fire Safety Awareness Workshop", "date": "2026-08-05",
     "time": "15:00:00", "venue": "Community Hall", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Fire drill demonstration and extinguisher-usage training by local fire department."},
    {"title": "Yoga & Wellness Camp", "date": "2026-09-20",
     "time": "06:30:00", "venue": "Garden Area", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 50,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Morning yoga and meditation session led by a certified wellness instructor."},
    {"title": "Blood Donation Drive", "date": "2026-09-28",
     "time": "10:00:00", "venue": "Community Hall", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Voluntary blood donation camp organised with a local hospital, open to all residents."},
    {"title": "Children's Day Fun Fair", "date": "2026-09-22",
     "time": "16:00:00", "venue": "Garden Area", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 200,
     "ticket_name2": "Child", "ticket_price2": 100,
     "description": "Games, face painting and prizes for the society's children."},
    {"title": "Diwali Mela", "date": "2026-09-24",
     "time": "17:00:00", "venue": "Garden Area", "open_to": "all",
     "account_id": 4242,
     "ticket_name": "Adult", "ticket_price": 150,
     "ticket_name2": "Child", "ticket_price2": 75,
     "description": "Diwali-themed stalls, rangoli competition and fireworks display."},
    {"title": "Society Cricket Tournament", "date": "2026-09-26",
     "time": "07:00:00", "venue": "Society Ground", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 100,
     "ticket_name2": "Child", "ticket_price2": 50,
     "description": "Inter-block cricket tournament with trophies for the winning team."},
    {"title": "New Year's Eve Party", "date": "2026-09-29",
     "time": "20:00:00", "venue": "Community Hall", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 500,
     "ticket_name2": "Child", "ticket_price2": 250,
     "description": "Live music, dinner and countdown celebration to welcome the new year."},
    {"title": "Republic Day Celebration", "date": "2026-09-30",
     "time": "09:00:00", "venue": "Main Gate", "open_to": "all",
     "account_id": 4240,
     "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0,
     "description": "Flag hoisting followed by a cultural programme by resident children."},
    {"title": "Holi Celebration", "date": "2026-09-27",
     "time": "10:00:00", "venue": "Garden Area", "open_to": "all",
     "account_id": 4241,
     "ticket_name": "Adult", "ticket_price": 100,
     "ticket_name2": "Child", "ticket_price2": 50,
     "description": "Colour-play, music and traditional snacks for all residents."},
]

CONCERNS = [
    {"flat_number": "A-101", "type": "plumbing",   "status": "open",
     "preferred_time": "09:00:00",
     "desc": "Water leakage from bathroom ceiling — needs urgent attention."},
    {"flat_number": "B-202", "type": "electrical", "status": "assigned",
     "preferred_time": "14:00:00",
     "desc": "Main corridor light flickering near staircase. Sparks observed twice.",
     "assign_role": "SEC", "assign_name": "Ramu Singh"},
    {"flat_number": "A-102", "type": "carpentry", "status": "open",
     "preferred_time": "00:00:00",
     "desc": "Main door hinge broken and door doesn't close properly."},
    {"flat_number": "A-103", "type": "painting", "status": "assigned",
     "preferred_time": "09:00:00",
     "desc": "Living room wall paint peeling due to water seepage from above.",
     "assign_role": "VND", "assign_name": "ColorMax Painters"},
    {"flat_number": "A-202", "type": "pest_control", "status": "open",
     "preferred_time": "18:00:00",
     "desc": "Cockroach infestation reported in the kitchen area."},
    {"flat_number": "A-203", "type": "housekeeping", "status": "resolved",
     "preferred_time": "09:00:00",
     "desc": "Common corridor on 2nd floor was left uncleaned for three days."},
    {"flat_number": "B-101", "type": "security", "status": "open",
     "preferred_time": "21:00:00",
     "desc": "Night-shift security guard found absent from the main gate post.",
      "assign_role": "SEC", "assign_name": "Mahesh Chand"},
    {"flat_number": "B-203", "type": "elevator", "status": "open",
     "preferred_time": "09:00:00",
     "desc": "Lift makes a loud grinding noise between the 3rd and 4th floors.",
     "assign_role": "VND", "assign_name": "LiftCare Elevators"},
    {"flat_number": "B-204", "type": "water_supply", "status": "resolved",
     "preferred_time": "09:00:00",
     "desc": "No water supply for about two hours during the morning peak."},
    {"flat_number": "C-101", "type": "noise", "status": "closed",
     "preferred_time": "18:00:00",
     "desc": "Loud construction noise from a renovation continued past permitted hours."},
    {"flat_number": "C-102", "type": "garbage", "status": "open",
     "preferred_time": "09:00:00",
     "desc": "Garbage bin near the C-block entrance has not been cleared for two days."},
]

# Asset class acc_ids rekeyed to block IDs:
#   Generator -> 51130 (GenChrg expense, for demo flow)
#   Projector -> 1130 (Instruments)
#   Office Desk -> 1120 (Furniture)
#   Water Pump  -> 1140 (Machinery)
#   Patrol Veh  -> 1150 (Car)
#   Security PC -> 1160 (Computers)
SIMPLE_ASSETS = [
    {"company_name": "Jackson","asset_name": "Society Generator", "asset_SNo": "JACKSON1234",
     "purchase_date": "2026-05-15", "purchase_value": 50000, "acc_id": 1170, "reference": "RTGS0515GEN"},
    {"company_name": "Samsung","asset_name": "Community Hall Projector",  "asset_SNo": "S234574",
     "purchase_date": "2026-06-20", "purchase_value": 7500,  "acc_id": 1130, "reference": "NEFT0620PROJ"},
    {"company_name": "Godrej","asset_name": "Office Desk & Chairs",       "asset_SNo": "GODREJ-F1",
     "purchase_date": "2026-07-10", "purchase_value": 15000, "acc_id": 1120, "reference": "NEFT0710DESK"},
    {"company_name": "Kirloskar","asset_name": "Water Pump Motor",        "asset_SNo": "KIR-M12",
     "purchase_date": "2026-08-05", "purchase_value": 25000, "acc_id": 1140, "reference": "NEFT0805PUMP"},
    {"company_name": "Tata","asset_name": "Society Patrol Vehicle",       "asset_SNo": "MH12AB1234",
     "purchase_date": "2026-09-12", "purchase_value": 350000, "acc_id": 1150, "reference": "NEFT0912VEH"},
    {"company_name": "Dell","asset_name": "Security Desktop PC",          "asset_SNo": "DELL-PC1",
     "purchase_date": "2026-09-25", "purchase_value": 45000, "acc_id": 1160, "reference": "NEFT0925PC"},
]

# Instruments purchases — acc_id is now 1130 (block).
INSTRUMENT_PURCHASES = [
    {"company_name": "LG","asset_name": "PA System (Community Hall)", "asset_SNo": "PA-2026-01",
     "purchase_date": "2026-06-10", "purchase_value": 8000.00, "half_rate": False, "reference": "NEFT0610PA"},
    {"company_name": "Huwaei","asset_name": "CCTV Recorder Unit",          "asset_SNo": "CCTV-2026-07",
     "purchase_date": "2026-09-18", "purchase_value": 6000.00, "half_rate": True, "reference": "NEFT0918CCTV"},
]

# Period-end depreciation journal date. Was 2027-03-31; moved to the last day of
# the seeded half-year so it sits on SEED_CUTOFF_DATE and inside FY 2026-27.
YEAR_END_DATE = "2026-09-30"

# Opening fixed asset: bought and fully written down long before the seeded
# financial year, so its book value is 0 while it is still in service. This is
# the legacy asset the two >3-year disposals in ASSET_DISPOSALS need (LTCG on
# gain, LTCL on loss) and the partner of the pre-FY DEPOSIT_PURCHASES — an
# opening balance, not FY 2026-27 activity. Guarded with opening=True.
FULLY_DEPRECIATED_ASSET = {
    "company_name": "Godrej", "asset_name": "Old Intercom Panel", "asset_SNo": "INTERCOM-2019",
    "purchase_date": "2019-04-01", "purchase_value": 5000.00,
    "acc_id": 1130, "depreciation_rate": 100.0, "last_depreciation_date": "2024-03-31",
    "opening": True,
}

# ═══════════════════════════════════════════════════════════════════════════════
# DEPOSIT PURCHASES — intangible investments (FDs, bonds, MF units, etc.)
# acc_id references: 1200 (Investments) or sub-accounts under it
#
# The four disposed deposits were bought BEFORE the seeded financial year: they
# are opening balances the society already held on 1-Apr-2026, and their
# acquisition date is the cost basis fn_dispose_deposit measures the holding
# period against. That is what makes this list cover all four capital-gains
# cases (STCG / LTCG gain, STCL / LTCL loss) — move a purchase date into the
# FY and every case collapses to short-term. They are guarded with
# opening=True so the FY-start floor does not reject them.
# ═══════════════════════════════════════════════════════════════════════════════
DEPOSIT_PURCHASES = [
    # --- Active deposits (still held) ---
    {"deposit_name": "SBI Fixed Deposit 40021", "isin": "SBIFD2026001",
     "purchase_date": "2026-04-01", "purchase_value": 500000.00, "acc_id": 1200, "reference": "FD20260401SBI"},
    {"deposit_name": "HDFC Corporate Bond Fund", "isin": "INF179KC1EV3",
     "purchase_date": "2026-06-15", "purchase_value": 200000.00, "acc_id": 1200, "reference": "MF20260615HDFC"},
    {"deposit_name": "ICICI Prudential Liquid Fund", "isin": "INF109K017Q9",
     "purchase_date": "2026-08-20", "purchase_value": 300000.00, "acc_id": 1200, "reference": "MF20260820ICICI"},
    {"deposit_name": "Kotak Mahindra FD 7.25%", "isin": "KOTAKFD202609",
     "purchase_date": "2026-09-23", "purchase_value": 150000.00, "acc_id": 1200, "reference": "FD20260923KOTAK"},

    # --- Deposits disposed at GAIN (sale_value > purchase_value) ---
    {"deposit_name": "Axis Mutual Fund Growth", "isin": "AXISMF202503",
     "purchase_date": "2025-04-10", "purchase_value": 100000.00, "opening": True,
     "disposed": True, "sale_date": "2026-05-20", "sale_value": 115000.00, "acc_id": 1200, "reference": "MF20260520AXIS",
     "tds_amount": 0.00, "sale_acc_id": 1311},   # Gain ~15k, held >1yr -> LTCG

    {"deposit_name": "SBI Magnum Equity Fund", "isin": "SBIMF202508",
     "purchase_date": "2025-11-01", "purchase_value": 200000.00, "opening": True,
     "disposed": True, "sale_date": "2026-09-15", "sale_value": 235000.00, "acc_id": 1200, "reference": "MF20260915SBI",
     "tds_amount": 0.00, "sale_acc_id": 1311},   # Gain ~35k, held <1yr -> STCG

    # --- Deposits disposed at LOSS (sale_value < purchase_value) ---
    {"deposit_name": "Franklin India Bond Fund", "isin": "FRANKBND202412",
     "purchase_date": "2024-12-01", "purchase_value": 150000.00, "opening": True,
     "disposed": True, "sale_date": "2026-06-18", "sale_value": 142000.00, "acc_id": 1200, "reference": "MF20260618FRANK",
     "tds_amount": 0.00, "sale_acc_id": 1311},     # Loss ~8k, held >1yr -> LTCL

    # --- more permutations: active FD, matured FD with interest + TDS, premature closure at a penalty ---
    {"deposit_name": "Bank of Baroda FD 7.10%", "isin": "BOBFD202607",
     "purchase_date": "2026-07-05", "purchase_value": 80000.00, "acc_id": 1200, "reference": "FD20260705BOB"},
    {"deposit_name": "Canara Bank FD 6.90% (matured)", "isin": "CANFD202510",
     "purchase_date": "2025-10-01", "purchase_value": 100000.00, "opening": True,
     "disposed": True, "sale_date": "2026-07-30", "sale_value": 107000.00, "acc_id": 1200, "reference": "FD20260730CAN",
     "tds_amount": 700.00, "sale_acc_id": 1311},   # 7k interest, 700 TDS deducted at source (Dr 1350 TDS Receivable), 106,300 received
    {"deposit_name": "PNB FD (premature closure)", "isin": "PNBFD202605",
     "purchase_date": "2026-05-05", "purchase_value": 50000.00, "acc_id": 1200, "reference": "FD20260918PNB",
     "disposed": True, "sale_date": "2026-09-18", "sale_value": 49200.00, "tds_amount": 0.00, "sale_acc_id": 1311},   # penalty -> loss
    {"deposit_name": "Aditya Birla Short Term Fund", "isin": "ABSTF202507",
     "purchase_date": "2025-07-15", "purchase_value": 180000.00, "opening": True,
     "disposed": True, "sale_date": "2026-07-10", "sale_value": 175000.00, "acc_id": 1200, "reference": "MF20260710AB",
     "tds_amount": 0.00, "sale_acc_id": 1311},   # Loss ~5k, held <1yr -> STCL
]

# ═══════════════════════════════════════════════════════════════════════════════
# ASSET DISPOSAL PERMUTATIONS — exercises fn_dispose_asset with varied
# STCG/LTCG outcomes (gain/loss, short/long term), different modes, TDS.
# Mirrors the RECEIPT_TYPES pattern for depositing.
# ═══════════════════════════════════════════════════════════════════════════════
ASSET_DISPOSALS = [
    # Asset name must match an existing asset from SIMPLE_ASSETS or INSTRUMENT_PURCHASES
    # disposed at GAIN, held >3 years -> LTCG
    {"asset_name": "Old Intercom Panel",   "sale_value": 8000.00,
     "sale_date": "2026-05-15", "mode": "cheque", "tds_amount": 0.00,
     "particulars": "Old Intercom Panel sold to scrap dealer", "reference": "CHQ20260515INT"},

    # disposed at GAIN, held <3 years -> STCG (Society Generator purchased 2026-05-15, sold 2026-09-20 -> ~4 months)
    {"asset_name": "Society Generator",    "sale_value": 40000.00,
     "sale_date": "2026-09-20", "mode": "neft", "tds_amount": 0.00,
     "particulars": "Society Generator sold to vendor", "reference": "NEFT20260920GEN"},

    # disposed at LOSS, held >3 years -> LTCL (Old asset from 2019)
    {"asset_name": "Old Intercom Panel",   "sale_value": 2000.00,
     "sale_date": "2026-08-10", "mode": "cash", "tds_amount": 0.00,
     "particulars": "Old Intercom Panel sold at loss", "reference": "CSH20260810INT"},

    # disposed at LOSS, held <3 years -> STCL (Community Hall Projector purchased 2026-06-20, sold 2026-09-28 -> ~3 months)
    {"asset_name": "Community Hall Projector", "sale_value": 5000.00,
     "sale_date": "2026-09-28", "mode": "imp", "tds_amount": 0.00,
     "particulars": "Projector sold at loss", "reference": "IMP20260928PROJ"},
]

POLLS = [
    {
        "title": "Preferred day for the Diwali Mela?",
        "description": "Help the committee pick the best day for this year's Diwali stalls and rangoli competition.",
        "choices": ["Saturday", "Sunday", "A weekday evening"],
        "status": "active",
        "voters": ["owner1@srr.com", "owner2@srr.com",
                   "owner4@srr.com"],
        "vote_choices": [1, 2, 1],
    },
    {
        "title": "Should we install solar panels on the clubhouse roof?",
        "description": "Committee is evaluating a one-time capex against long-term electricity savings.",
        "choices": ["Yes", "No"],
        "status": "results_declared",
        "voters": ["owner1@srr.com", "owner2@srr.com",
                   "owner3@srr.com", "owner4@srr.com",
                   "owner5@srr.com"],
        "vote_choices": [1, 1, 2, 1, 1],
    },
]

# Opening (BF) balances — rekeyed to block IDs:
#   CapAc 2      -> 3100
#   SBI   6311   -> 1311
#   ICICI 6312   -> 1312
#   Furn  61     -> 1120
#   Inv   62     -> 1200
#   CiH   633    -> 1330
#   SCr   9      -> 2240
#   SDr   81     -> 1510
BF_FY = 2026
BF_VALUES = {
    3100:  1_700_000.00,  # Capital Account (Cr)
    1311:  1_000_000.00,  # SBI A/c - Society (Dr) — sized so the bank never overdraws (see note below)
    1312:     50_000.00,  # ICICI A/c - Society (Dr)
    1120:     10_000.00,  # Furniture (Dr)
    1200:     10_000.00,  # Investments (Dr)
    1330:    300_000.00,  # Cash-in-hand (Dr)
    2240:          0.00,  # Sundry Creditors (Cr)
    1510:    330_000.00,  # Sundry Debtors (Digital) (Dr) — balancing plug
}


# ═════════════════════════════════════════════════════════════════════════════
# CORE: society, accounts, brought-forward, primary bank, users
# ═════════════════════════════════════════════════════════════════════════════

def seed_society(cur, conn) -> int:
    row = _one(cur, "SELECT id FROM societies WHERE id = %s", (SOCIETY_ID,))
    if row:
        print(f"  ✓ Society id={SOCIETY_ID} already exists — skipped.")
        return SOCIETY_ID

    cur.execute(
        """INSERT INTO societies
           (id, name, PAN_number, TAN_number, gstin, address, state, email, phone, secretary_name,
            secretary_phone, secretary_email, secretary_sign, plan, plan_validity, calc_start_date,
            payment_qr, logo, login_background, stepup_password_hash, duty_hrs, primary_bank_account_id, registration_number,
            onboarding_state)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active')
           ON CONFLICT (id) DO NOTHING""",
        (SOCIETY_ID, SOCIETY["name"], SOCIETY["PAN_number"], SOCIETY["TAN_number"], SOCIETY["gstin"], SOCIETY["address"], SOCIETY.get("state"),
         SOCIETY["email"], SOCIETY["phone"], SOCIETY["secretary_name"],
         SOCIETY["secretary_phone"], SOCIETY.get("secretary_email"), SOCIETY.get("secretary_sign"),
         SOCIETY["plan"], SOCIETY["plan_validity"],
         SOCIETY["calc_start_date"],
         SOCIETY.get("payment_qr"), SOCIETY.get("logo"), SOCIETY.get("login_background"),
         SOCIETY.get("stepup_password_hash"), SOCIETY.get("duty_hrs", "8"), None, "".join(random.choices(string.ascii_uppercase + string.digits, k=5))),
    )
    conn.commit()
    _seed_signing_keys(conn, SOCIETY_ID)
    cur.execute(
        "SELECT setval(pg_get_serial_sequence('societies','id'), "
        "(SELECT COALESCE(MAX(id),1) FROM societies))"
    )
    conn.commit()
    print(f"  ✓ Society '{SOCIETY['name']}' created (id={SOCIETY_ID})")
    return SOCIETY_ID


def seed_compliance_settings(cur, conn, society_id: int):
    row = _one(cur, "SELECT 1 FROM society_compliance_settings WHERE society_id = %s", (society_id,))
    if row:
        print("  ✓ Compliance settings already exist — skipped.")
        return

    cur.execute(
        """INSERT INTO society_compliance_settings
           (society_id, sinking_fund_rate_basis, repair_fund_rate_basis,
            fund_gst_exempt, fund_charges_interest, gst_filing_cadence,
            gst_registered, gstin, tds_no_pan_action, default_export_format)
           VALUES (%s,'per_sq_ft','per_sq_ft',FALSE,TRUE,'monthly',TRUE,
                   COALESCE((SELECT gstin FROM societies WHERE id=%s), %s),'warn','structured')""",
        (society_id, society_id, SOCIETY["gstin"]),
    )
    conn.commit()
    print("  ✓ Compliance settings seeded")


KPI_RULE_LINKS = [
    ("sinking_fund", "ALL", "Maharashtra Model Bye-Laws (official PDF)",
     "https://sahakarayukta.maharashtra.gov.in/site/upload/documents/Model_ByeLaws_of_Housing_Cooperative_societies.pdf",
     "Maharashtra Co-operative Commissioner — Model Bye-Laws for housing CHS (statutory minimums: 0.25% sinking, 0.75% repair).",
     10),
    ("sinking_fund", "UP", "UP Apartment Act 2010 (official)",
     "https://www.indiacode.nic.in/handle/123456789/1962?sam_handle=123456789/1234",
     "Uttar Pradesh Apartment (Promotion of Construction, Ownership and Maintenance) Act, 2010 — the dominant framework for group-housing in UP.",
     20),
    ("sinking_fund", "UP", "UP Apartment Rules 2011 (Chapter VII — Funds)",
     "https://www.indiacode.nic.in/handle/123456789/1962",
     "Chapter VII of the UP Apartment Rules — provides that Association funds may be raised through shares, contributions, donations, common profits (nucleus of reserve fund), and loans. No fixed statutory percentage.",
     30),
    ("fund_gst", "ALL", "CBIC Circular 109/28/2019-GST",
     "https://www.cbic.gov.in/resources/htdocs-cbec/gst/circular-cgst-109.pdf",
     "CBIC circular on GST treatment of maintenance charges and sinking fund collections by RWAs/CHS.",
     10),
    ("fund_gst", "ALL", "GST Council — GST on Co-operative Housing Societies flyer",
     "https://gstcouncil.gov.in/sites/default/files/e-version-gst-flyers/GST_ON_Co-operative_housing_Societies0509.pdf",
     "GST Council explanatory flyer on when GST applies to housing societies.",
     20),
    ("gst_registered", "ALL", "CBIC GST circular (maintenance threshold)",
     "https://www.cbic.gov.in/resources/htdocs-cbec/gst/circular-cgst-109.pdf",
     "Clarifies the ₹7,500/member/month threshold and the entire-amount-vs-excess-only question.",
     10),
    ("gst_registered", "ALL", "GST portal — registration & filing",
     "https://www.gst.gov.in/",
     "Official GST portal for registration, return filing (monthly/QRMP), and compliance.",
     20),
    ("tds_no_pan", "ALL", "Income Tax Dept — Section 194C (contractors)",
     "https://www.incometaxindia.gov.in/w/section-194c",
     "Thresholds: ₹30,000/single bill or ₹1,00,000/year aggregate.",
     10),
    ("tds_no_pan", "ALL", "Income Tax Dept — Section 194J (professionals)",
     "https://www.incometaxindia.gov.in/w/section-194j",
     "Threshold: ₹50,000/year (raised from ₹30,000).",
     20),
    ("tds_no_pan", "ALL", "Income Tax Dept — Section 206AA (no-PAN rate)",
     "https://www.incometaxindia.gov.in/w/section-206aa",
     "Higher TDS rate when payee has no PAN — typically 20%.",
     30),
    ("rera", "ALL", "RERA — Real Estate (Regulation and Development) Act 2016",
     "https://rera.gov.in/",
     "Central Act — state RERA authorities handle builder complaints.",
     10),
    ("rera", "UP", "UP RERA — Uttar Pradesh Real Estate Regulatory Authority",
     "https://www.up-rera.in/",
     "UP-specific RERA portal for homebuilder complaints and project registration.",
     20),
    ("apartment_act", "UP", "UP Apartment Act 2010 — full text",
     "https://www.indiacode.nic.in/handle/123456789/1962",
     "Regulates construction, ownership, and maintenance of apartment buildings with 4+ units in UP.",
     10),
    # REMOVED (audit, Oct 2026): "Allahabad HC — Designarch judgment" pointed at
    # indiankanoon.org/doc/1987654321/, an unverified placeholder-looking ID. Re-add it only
    # with a URL someone has opened and checked against the judgment.
    ("central_acts", "ALL", "Income Tax Act, 1961 — Income Tax Department portal",
     "https://www.incometaxindia.gov.in/",
     "Official Income Tax Department portal (Act, rules, circulars). Portal home page, not the Act text itself.",
     10),
    ("central_acts", "ALL", "CGST Act, 2017 — GST portal",
     "https://www.gst.gov.in/",
     "Official GST portal (Acts, rules, notifications). Portal home page, not the Act text itself.",
     20),
    ("central_acts", "ALL", "RERA Act, 2016 — RERA portal",
     "https://rera.gov.in/",
     "Official RERA portal. Portal home page, not the Act text itself.",
     30),
    ("cooperative_act", "UP", "UP Co-operative Societies Act 1965",
     "https://www.indiacode.nic.in/handle/123456789/1963",
     "The older, parallel route for cooperative housing societies in UP.",
     10),
    ("cooperative_act", "MH", "Maharashtra Co-operative Societies Act 1960",
     "https://sahakarayukta.maharashtra.gov.in/",
     "Governs CHS registration and operation in Maharashtra.",
     20),
    ("income_tax_mutuality", "ALL", "CBDT — Principle of Mutuality (vs. business income)",
     "https://www.incometaxindia.gov.in/Pages/about-us/circulars.aspx",
     "Judicially-developed doctrine determining what member-sourced income is taxable at all.",
     10),
]


def seed_kpi_rule_links(cur, conn):
    inserted = 0
    for category, state, label, url, description, sort_order in KPI_RULE_LINKS:
        row = _one(
            cur,
            "SELECT 1 FROM kpi_rule_links WHERE category=%s AND state=%s AND label=%s",
            (category, state, label),
        )
        if row:
            continue
        cur.execute(
            """INSERT INTO kpi_rule_links
               (category, state, label, url, description, sort_order, is_active, effective_from, effective_to)
               VALUES (%s,%s,%s,%s,%s,%s,TRUE,CURRENT_DATE,NULL)
               ON CONFLICT DO NOTHING""",
            (category, state, label, url, description, sort_order),
        )
        conn.commit()
        inserted += 1
    if inserted:
        print(f"  ✓ KPI rule links seeded ({inserted} new links)")


NULL_NO_FLOOR = None

STATE_COMPLIANCE_THRESHOLDS = [
    ("UP",  "sinking_fund_pct_construction_cost", None, NULL_NO_FLOOR,
     "percent", "2026-04-01", None,
     "No sinking-fund percentage is prescribed by the UP Apartment Act 2010 or the 2011 Model Bye-Laws; the rate is set by general-body resolution or the promoter agreement."),
    ("MH",  "sinking_fund_pct_construction_cost", 0.25, None,
     "percent", "2018-01-01", None,
     "Maharashtra Model Bye-Laws — statutory minimum 0.25% of construction cost/year."),
    ("UP",  "repair_fund_pct_construction_cost", None, NULL_NO_FLOOR,
     "percent", "2026-04-01", None,
     "No repair-fund percentage is prescribed by the UP Apartment Act 2010 or the 2011 Model Bye-Laws; the rate is set by general-body resolution."),
    ("MH",  "repair_fund_pct_construction_cost", 0.75, None,
     "percent", "2018-01-01", None,
     "Maharashtra Model Bye-Laws — statutory minimum 0.75% of construction cost/year."),
    ("ALL", "gst_turnover_lakh", 20.00, None,
     "lakh", "2017-07-01", None,
     "GST registration mandatory only when aggregate turnover exceeds ₹20 lakh/year (₹10 lakh for special-category states — not applicable to most housing societies)."),
    ("ALL", "gst_per_member_monthly", 7500.00, None,
     "rupees", "2017-07-01", None,
     "GST applies to maintenance charges ONLY when a single member's monthly contribution exceeds ₹7,500 (CBIC Circular 109/28/2019-GST). Once crossed, GST applies to ENTIRE amount, not just excess (Madras HC ruling contested)."),
    ("ALL", "gst_rwa_collective_monthly", 7500.00, None,
     "rupees", "2017-07-01", None,
     "When aggregate maintenance collected from all members exceeds ₹7,500/month AND individual member exceeds ₹7,500, GST applies to that member's share."),
    ("ALL", "tds_194c_single_bill", 30000.00, None,
     "rupees", "2017-04-01", None,
     "TDS 194C: single-bill threshold ₹30,000 (unchanged by Finance Act 2025). "
     "Aggregate threshold ₹1,00,000/year also unchanged. "
     "Historical note: before FY 2017-18 the threshold was ₹15,000 (Ind/HUF) / ₹30,000 (others) — "
     "both now unified at ₹30,000 single / ₹1,00,000 aggregate, differentiated only by deductee type."),
    ("ALL", "tds_194c_annual_aggregate", 100000.00, None,
     "rupees", "2017-04-01", None,
     "TDS 194C triggered when annual aggregate payments to a contractor exceed ₹1,00,000."),
    ("ALL", "tds_194j_annual_aggregate", 50000.00, None,
     "rupees", "2025-04-01", None,
     "TDS 194J threshold raised from ₹30,000 to ₹50,000/year by Finance Act 2025."),
    ("ALL", "tds_no_pan_rate", 20.00, None,
     "percent", "2010-04-01", None,
     "When payee has no PAN, TDS deducted at higher of 20% or the applicable section rate (Section 206AA of the 1961 Act; s.397(2) of the Income-tax Act 2025)."),
    ("ALL", "income_tax_basic_exemption_new_regime", 300000.00, None,
     "rupees", "2023-04-01", None,
     "FY 2025-26 (new tax regime): basic exemption ₹3 lakh. No tax on income up to ₹7 lakh due to rebate u/s 87A."),
    ("ALL", "income_tax_basic_exemption_old_regime", 250000.00, None,
     "rupees", "2023-04-01", None,
     "FY 2025-26 (old tax regime): basic exemption ₹2.5 lakh (₹3 lakh for senior citizens, ₹5 lakh for super-senior)."),
    ("ALL", "income_tax_surcharge_limit", 5000000.00, None,
     "rupees", "2023-04-01", None,
     "Surcharge applies when total income exceeds ₹50 lakh (10% up to ₹1Cr, 15% up to ₹2Cr, 25% above ₹2Cr — new regime rates)."),
    ("UP",  "rera_project_units", 8.00, None,
     "units", "2016-11-01", None,
     "UP RERA: mandatory registration for projects with 8+ apartments OR area > 500 sq m (whichever is lower). Smaller projects exempt."),
    ("UP",  "rera_project_area_sqft", 5382.00, None,
     "sqft", "2016-11-01", None,
     "UP RERA: mandatory registration when project area exceeds 500 sq m (~5,382 sq ft)."),
    ("UP",  "apartment_act_min_units", 4.00, None,
     "units", "2010-07-22", None,
     "UP Apartment Act 2010 applies only to apartment buildings with 4 or more units. Smaller buildings (1-3 flats) fall outside this Act."),
    ("UP",  "apartment_act_quorum_pct", 30.00, None,
     "percent", "2010-07-22", None,
     "UP Apartment Act: AOA general body meetings require 30% quorum. If quorum not met, adjourned meeting can proceed with reduced quorum."),
    ("UP",  "apartment_act_competent_authority", None, "Development Authority CEO",
     "text", "2010-07-22", None,
     "UP Apartment Act: Competent Authority is typically the CEO of the relevant development authority (NOIDA, Greater Noida, etc.) — NOT the Registrar of Societies (who registers the AOA itself under Societies Registration Act 1860)."),
]


def seed_gst_rates(cur, conn):
    cur.execute("SELECT 1 FROM gst_rates")
    if not cur.fetchone():
        cur.execute(
            """INSERT INTO gst_rates (society_id, cgst_rate_pct, sgst_rate_pct, effective_from, effective_to)
               VALUES (%s, %s, %s, %s, NULL)""",
            (SOCIETY_ID, 9.00, 9.00, '2017-07-01')
        )
        conn.commit()


def seed_state_compliance_thresholds(cur, conn):
    inserted = 0
    for (state, key, val, val_text, unit, eff_from, eff_to, notes) in STATE_COMPLIANCE_THRESHOLDS:
        row = _one(
            cur,
            "SELECT 1 FROM state_compliance_thresholds "
            "WHERE state=%s AND threshold_key=%s AND effective_from=%s",
            (state, key, eff_from),
        )
        if row:
            continue
        cur.execute(
            """INSERT INTO state_compliance_thresholds
               (state, threshold_key, value, value_text, unit,
                effective_from, effective_to, notes, is_active)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,TRUE)
               ON CONFLICT DO NOTHING""",
            (state, key, val, val_text, unit, eff_from, eff_to, notes),
        )
        conn.commit()
        inserted += 1
    if inserted:
        print(f"  ✓ State compliance thresholds seeded ({inserted} new rows)")


# Legal regime profiles and the Acts / Rules / Bye-laws catalogue are platform reference data, not demo data:
# they live in database/legal_reference.py and are installed by migrate.py / reset_database.py.

STATUTORY_HEADS_UP_AOA = [
    ("UP_AOA_2010", "IFMS_CORPUS", None, "Liabilities", "Interest-Free Maintenance Security Corpus", 10, True,
     "UP Apartment Act 2010, Sec 14(5)"),
    ("UP_AOA_2010", "MAJOR_REPAIR_FUND", None, "Liabilities", "Major Repair Fund (Transfer-Fee ½%)", 15, True,
     "Model Bye-Laws 2011, bye-law 39 (½% of transfer value held for major repairs)"),
    ("UP_AOA_2010", "RESERVE_FUND", None, "Liabilities", "Reserve Fund (Common Profits Nucleus)", 20, True,
     "Model Bye-Laws 2011, bye-laws 3(1)(d) and 46; Act Sec 14(8)(a)"),
    ("UP_AOA_2010", "SINKING_FUND", None, "Liabilities", "Sinking Fund (voluntary; no statutory rate in UP)", 25, False,
     "Not prescribed by the UP Apartment Act 2010 or the 2011 Model Bye-Laws; levied by general-body resolution"),
    ("UP_AOA_2010", "DEPRECIATION_FUND", None, "Liabilities", "Depreciation Fund (voluntary; society policy)", 27, False,
     "Not in the UP Apartment Act 2010, its Rules or the 2011 Model Bye-Laws (bye-law 46(d) is about loans); kept by general-body resolution"),
    ("UP_AOA_2010", "COMMON_EXPENSES_PAYABLE", None, "Liabilities", "Common Expenses Payable", 30, True,
     "UP Apartment Act 2010, Sec 18, 20; Model Bye-Laws 2011, bye-law 35"),
    ("UP_AOA_2010", "SUNDRY_CREDITORS", None, "Liabilities", "Sundry Creditors", 40, False, ""),
    ("UP_AOA_2010", "LOANS_TAKEN", None, "Liabilities", "Loans & Advances Taken", 50, False, ""),
    ("UP_AOA_2010", "STAFF_BENEFITS_PAYABLE", None, "Liabilities", "Staff Benefits Payable (PF/Gratuity)", 60, True,
     "Model Bye-Laws 2011, bye-law 3(1)(h)"),
    ("UP_AOA_2010", "TAX_PAYABLE", None, "Liabilities", "Taxes Payable (GST/TDS/Property Tax)", 70, False, ""),
    ("UP_AOA_2010", "OTHER_LIABILITIES", None, "Liabilities", "Other Liabilities", 80, False, ""),
    ("UP_AOA_2010", "CAPITAL_ACCOUNT", None, "Equity", "Capital Account / Share Capital", 10, True,
     "Model Bye-Laws 2011, bye-laws 5 and 46 (share capital, ₹1,000 entrance fee)"),
    ("UP_AOA_2010", "ACCUMULATED_SURPLUS", None, "Equity", "Accumulated Surplus / Deficit", 20, True, ""),
    ("UP_AOA_2010", "EARMARKED_FUNDS", None, "Equity", "Earmarked Funds", 25, False, ""),
    ("UP_AOA_2010", "CURRENT_YEAR_SURPLUS", None, "Equity", "Current Year Surplus / Deficit", 30, True, ""),
    ("UP_AOA_2010", "FIXED_ASSETS", None, "Assets", "Fixed Assets (Immovable + Movable)", 10, False, ""),
    ("UP_AOA_2010", "ACCUMULATED_DEPRECIATION", None, "Assets", "Less: Accumulated Depreciation", 15, False, ""),
    ("UP_AOA_2010", "INVESTMENTS", None, "Assets", "Investments", 20, False, ""),
    ("UP_AOA_2010", "CASH_BANK", None, "Assets", "Cash & Bank Balances", 30, False, ""),
    ("UP_AOA_2010", "SUNDRY_DEBTORS", None, "Assets", "Sundry Debtors (Maintenance Receivable)", 40, True,
     "UP Apartment Act 2010, Sec 18, 20; Model Bye-Laws 2011, bye-law 35"),
    ("UP_AOA_2010", "PROVISION_DOUBTFUL_DEBTS", None, "Assets", "Less: Provision for Doubtful Debts", 42, False, ""),
    ("UP_AOA_2010", "LOANS_GIVEN", None, "Assets", "Loans & Advances Given", 50, False, ""),
    ("UP_AOA_2010", "DEPOSITS_ASSETS", None, "Assets", "Deposits (Asset Side)", 60, False, ""),
    ("UP_AOA_2010", "OTHER_ASSETS", None, "Assets", "Other Assets", 70, False, ""),
    ("UP_AOA_2010", "MAINTENANCE_INCOME", None, "Income", "Maintenance Charges / Assessments", 10, True,
     "UP Apartment Act 2010, Sec 18(1)"),
    ("UP_AOA_2010", "COMMON_PROFITS", None, "Income", "Common Profits (Commercial/Common Area Income)", 20, True,
     "UP Apartment Act 2010, Sec 14(8)(a), 18(1); Model Bye-Laws 2011, bye-law 3(1)(d)"),
    ("UP_AOA_2010", "INTEREST_INCOME", None, "Income", "Interest Income", 30, False, ""),
    ("UP_AOA_2010", "OTHER_INCOME", None, "Income", "Other Income", 40, False, ""),
    ("UP_AOA_2010", "REPAIR_MAINTENANCE_EXP", None, "Expenditure", "Repair & Maintenance Expenses", 10, True,
     "Model Bye-Laws 2011, bye-law 3"),
    ("UP_AOA_2010", "STAFF_EXPENSES", None, "Expenditure", "Staff Salaries & Benefits", 20, False, ""),
    ("UP_AOA_2010", "ADMIN_EXPENSES", None, "Expenditure", "Administrative Expenses", 30, False, ""),
    ("UP_AOA_2010", "FINANCE_COSTS", None, "Expenditure", "Finance Costs / Interest", 40, False, ""),
    ("UP_AOA_2010", "DEPRECIATION_EXP", None, "Expenditure", "Depreciation", 50, False, ""),
    ("UP_AOA_2010", "INCOME_TAX_EXPENSE", None, "Expenditure", "Income Tax Expense", 55, False, ""),
    ("UP_AOA_2010", "OTHER_EXPENSES", None, "Expenditure", "Other Expenses", 60, False, ""),
]


# UP_REG_SOC: same chart of heads, but the 1860 Act prescribes none of the AOA funds, so nothing here is statutory
# (the society's accounts are audited under s.23, but the Act names no head). IFMS_CORPUS and MAJOR_REPAIR_FUND
# are AOA-only (Apartment Act s.14(5) / bye-law 39) and are not offered.
_REG_SOC_AOA_ONLY = {"IFMS_CORPUS", "MAJOR_REPAIR_FUND"}
STATUTORY_HEADS_UP_REG_SOC = [
    ("UP_REG_SOC", code, parent, section, label, order, False,
     "Society policy; not prescribed by the Societies Registration Act, 1860")
    for (_r, code, parent, section, label, order, _req, _src) in STATUTORY_HEADS_UP_AOA
    if code not in _REG_SOC_AOA_ONLY
]


def seed_statutory_head_catalog(cur, conn):
    inserted = 0
    for (regime_code, head_code, parent_head_code, statement_section, label,
         display_order, is_statutory_required, source_ref) in STATUTORY_HEADS_UP_AOA + STATUTORY_HEADS_UP_REG_SOC:
        row = _one(cur,
            "SELECT 1 FROM statutory_head_catalog WHERE regime_code=%s AND head_code=%s",
            (regime_code, head_code))
        if row:
            continue
        cur.execute(
            """INSERT INTO statutory_head_catalog
               (regime_code, head_code, parent_head_code, statement_section, label,
                display_order, is_statutory_required, source_reference, effective_from)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (regime_code, head_code, parent_head_code, statement_section, label,
             display_order, is_statutory_required, source_ref,
             '1975-01-01' if regime_code == "UP_REG_SOC" else '2011-11-16'),
        )
        conn.commit()
        inserted += 1
    if inserted:
        print(f"  ✓ Statutory head catalog seeded ({inserted} new rows)")


def seed_legal_reference(cur, conn):
    """Law is platform reference data (database/legal_reference.py), installed by migrate.py and reset_database.py
    on EVERY install. This call only keeps `python database/seed.py` safe on its own; on an installed database it is a
    no-op. It never marks anything verified."""
    from database import legal_reference
    out = legal_reference.seed_all(cur)
    conn.commit()
    if out["inserted"] or out["profiles_inserted"]:
        print(f"  ✓ Legal reference data installed by the demo seed ({out['inserted']} instruments, "
              f"{out['profiles_inserted']} regime profiles)")


def seed_society_legal_regime(cur, conn, society_id: int):
    row = _one(cur, "SELECT 1 FROM society_legal_regime WHERE society_id=%s", (society_id,))
    if row:
        return
    soc = _one(cur, "SELECT state FROM societies WHERE id=%s", (society_id,))
    if soc and soc.get("state") == "Uttar Pradesh":
        cur.execute(
            """INSERT INTO society_legal_regime
               (society_id, regime_code, effective_from, source_reference)
               VALUES (%s, %s, %s, %s)""",
            (society_id, "UP_AOA_2010", '2011-11-16', "UP Apartment Act 2010; Society address in Uttar Pradesh"),
        )
        conn.commit()
        print(f"  ✓ Society {society_id} assigned UP_AOA_2010 legal regime")


def seed_decision_types(cur, conn):
    """Seed the whitelisted decision types for resolutions (mirrors the INSERT in estatehub.sql).

    Columns: code, label, required_body, majority_pct, authority_layer, majority_basis, needs_advocate_opinion,
    verification, source_provision, description. Authority (which layer a decision changes) and majority (how
    many must agree) are separate columns; every majority except the 51% bye-law 2(e) ones is provisional."""
    rows = [
        ('ADOPT_BYE_LAW', 'Adopt Model Bye-Law Clause', 'GBM', 66.67, 1, 'all_votes', False, 'provisional', 'Model Bye-Laws 2011, bye-law 58 (as cited by the engine; gazette text not yet checked)', 'Adopt a Model Bye-Law 2011 clause as-is or with variation (2/3 of all votes)'),
        ('VARY_BYE_LAW', 'Vary Adopted Bye-Law Clause', 'GBM', 66.67, 1, 'all_votes', False, 'provisional', 'Model Bye-Laws 2011, bye-law 58 (as cited by the engine; gazette text not yet checked)', 'Change variation text of an already-adopted clause (2/3 of all votes)'),
        ('REJECT_BYE_LAW', 'Not Adopt Model Bye-Law Clause', 'GBM', 66.67, 1, 'all_votes', True, 'provisional', 'Engine reading: dropping a Model clause departs from the Model Bye-Laws, so it takes the same majority as a variation', "Record that a Model Bye-Law clause is not adopted. Needs a written advocate's opinion; never allowed for a clause the Act or Rules back"),
        ('SET_SOCIETY_POLICY', 'Set Society Policy (Layer 2)', 'GBM', 66.67, 2, 'all_votes', False, 'provisional', 'Engine policy: a policy that only applies an existing bye-law may need only an ordinary majority (bye-law 2(e)); 2/3 is the stricter reading pending the gazette text', 'Create or tighten a society policy within an adopted clause (2/3 of all votes; never loosens the Model Bye-Law)'),
        ('SET_BOARD_PARAM', 'Set Board Parameter (Layer 3)', 'MC', 50.0, 3, 'committee', False, 'provisional', 'Committee decision; must be placed before the General Body for ratification (loa_ratification, bye-law 47(1) as cited by the engine)', 'Operational parameter set by the Managing Committee / working committee (simple majority; within policy bounds)'),
        ('APPROVE_LOAN', 'Approve Owner Loan', 'GBM', 66.67, 2, 'all_votes', False, 'provisional', "Model Bye-Laws 2011, bye-law 3(1)(f) needs the consent of the apartment owners; the 2/3 figure is the engine's stricter reading", 'General Body approval for lending to an owner (Bye-Law 3(1)(f))'),
        ('APPROPRIATE_FUND', 'Appropriate Funds (Reserve/Sinking)', 'GBM', 66.67, 2, 'all_votes', False, 'provisional', 'Model Bye-Laws 2011, bye-laws 46-52 (as cited by the engine; majority not checked)', 'General Body resolution for fund appropriation per Bye-Laws 46-52'),
        ('SERVICE_CUTOFF', 'Authorize Service Cut-Off (s.22)', 'GBM', 66.67, 2, 'all_votes', False, 'provisional', "UP Apartment Act 2010 s.22; the Act's text was not checked for a General Body majority, so 2/3 is the engine's stricter reading", 'General Body resolution to cut essential service per UP Apartment Act s.22'),
        ('AMEND_CASH_LIMIT', 'Change Cash-Limit Enforcement Mode', 'GBM', 51.0, 2, 'all_votes', False, 'checked', 'Model Bye-Laws 2011, bye-law 2(e): a majority is owners holding 51 per cent of the votes', 'Override cash_limit_mode for this society (majority = 51% of all votes)'),
        ('GENERAL_RESOLUTION', 'General Resolution', 'GBM', 51.0, 2, 'all_votes', False, 'checked', 'Model Bye-Laws 2011, bye-law 2(e): a majority is owners holding 51 per cent of the votes', 'Any other GBM resolution not covered above (majority = 51% of all votes)'),
        ('RATIFY_VOTING_THRESHOLDS', 'Ratify Voting Thresholds and Quorum', 'GBM', 66.67, 1, 'all_votes', True, 'provisional', "The majorities and quorum in this table are provisional until the society's General Body ratifies them on a written advocate's opinion", 'General Body ratifies the voting thresholds and quorum this software applies (provisional until recorded)'),
    ]
    inserted = 0
    for row in rows:
        if not _one(cur, "SELECT 1 FROM decision_types WHERE code=%s", (row[0],)):
            cur.execute(
                """INSERT INTO decision_types (code, label, required_body, majority_pct, authority_layer, majority_basis,
                                               needs_advocate_opinion, verification, source_provision, description)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                row,
            )
            inserted += 1
    if inserted:
        conn.commit()
        print(f"  ✓ Decision types: {inserted} inserted")
    else:
        print("  ✓ Decision types already seeded — skipped")


# UP AOA statutory head mappings — rekeyed to block account IDs.
UP_AOA_ACCOUNT_MAPPINGS = [
    # Liabilities. Fund accounts (3210 Sinking, 3220 Reserve + Repair & Maintenance, 3230 IFMS Corpus, 3270 Major Repair)
    # come from the fund register, so the head, the citation and the principal lock live in one place.
    *_fund_register().account_mappings(),
    (2210, "TAX_PAYABLE", "CGST Payable"),
    (2220, "TAX_PAYABLE", "SGST Payable"),
    (2230, "TAX_PAYABLE", "CGST Payable (RCM)"),
    (2231, "TAX_PAYABLE", "SGST Payable (RCM)"),
    (2232, "TAX_PAYABLE", "IGST Payable (RCM)"),
    (2240, "SUNDRY_CREDITORS", "Sundry Creditors"),
    (2260, "OTHER_LIABILITIES", "Outstanding Expenses"),
    (2270, "OTHER_LIABILITIES", "Advance Maintenance from Members"),
    (2280, "OTHER_LIABILITIES", "Deposits Received"),
    (2110, "LOANS_TAKEN", "Loans & Advances Taken"),
    (2250, "OTHER_LIABILITIES", "Provisions"),
    (2255, "TAX_PAYABLE", "Provision for Income Tax"),
    (2120, "OTHER_LIABILITIES", "Long-term Provisions"),
    (3240, "EARMARKED_FUNDS", "Earmarked Gifts Fund"),
    (5220, "INCOME_TAX_EXPENSE", "Income Tax expense"),
    # Equity
    (3100, "CAPITAL_ACCOUNT", "Capital Account"),
    (3300, "ACCUMULATED_SURPLUS", "Accumulated Surplus / (Deficit)"),
    # Assets
    (1110, "FIXED_ASSETS", "Immovable Assets"),
    (1120, "FIXED_ASSETS", "Furniture"),
    (1200, "INVESTMENTS", "Non-Current Investments"),
    (1310, "CASH_BANK", "Bank Accounts"),
    (1340, "OTHER_ASSETS", "Input Tax Credit (RCM) - recoverable"),
    (1350, "OTHER_ASSETS", "TDS and Advance Tax Receivable"),
    (1360, "OTHER_ASSETS", "Interest Accrued on Deposits"),
    (1370, "OTHER_ASSETS", "Prepaid Expenses"),
    (1311, "CASH_BANK", "SBI A/c"),
    (1312, "CASH_BANK", "ICICI A/c"),
    (1320, "DEPOSITS_ASSETS", "Deposits (Assets)"),
    (1330, "CASH_BANK", "Cash-in-hand"),
    (1130, "FIXED_ASSETS", "Instruments & Tools"),
    (1140, "FIXED_ASSETS", "Machinery"),
    (1150, "FIXED_ASSETS", "Car"),
    (1160, "FIXED_ASSETS", "Computers"),
    (1170, "FIXED_ASSETS", "Generator"),
    (1190, "ACCUMULATED_DEPRECIATION", "Accumulated Depreciation (contra)"),
    (1400, "LOANS_GIVEN", "Loans & Advances Given"),
    (1410, "LOANS_GIVEN", "Model Bye-Laws 2011, bye-law 3(1)(f) - loans to owners"),
    (1500, "SUNDRY_DEBTORS", "Sundry Debtors parent"),
    (1510, "SUNDRY_DEBTORS", "Sundry Debtors (Digital)"),
    (1520, "SUNDRY_DEBTORS", "Sundry Debtors (Cash)"),
    (1530, "PROVISION_DOUBTFUL_DEBTS", "Provision for Doubtful Debts (contra)"),
    # Income
    (4210, "MAINTENANCE_INCOME", "Society Maintenance Charge"),
    (4110, "INTEREST_INCOME", "Interest Income"),
    (4111, "INTEREST_INCOME", "Bank Interest"),
    (4112, "INTEREST_INCOME", "Saving Interest"),
    (4113, "INTEREST_INCOME", "FD Interest"),
    (4114, "OTHER_INCOME", "Exempt Income"),
    (4115, "INTEREST_INCOME", "Maintenance Due Interest"),
    (4116, "INTEREST_INCOME", "Interest on Owner Loans"),
    (4140, "OTHER_INCOME", "Donations & Gifts Received"),
    (4130, "COMMON_PROFITS", "Property Income (common area commercial)"),
    (4120, "OTHER_INCOME", "Profit on Sale of Assets"),
    # Expenditure
    (5102, "REPAIR_MAINTENANCE_EXP", "Repair and Maintenance"),
    (5103, "ADMIN_EXPENSES", "Stationery"),
    (5104, "REPAIR_MAINTENANCE_EXP", "Generator Charges"),
    (5105, "ADMIN_EXPENSES", "Accountant Fee"),
    (5106, "ADMIN_EXPENSES", "Audit Fee"),
    (5107, "REPAIR_MAINTENANCE_EXP", "Lift AMC"),
    (5108, "REPAIR_MAINTENANCE_EXP", "Intercom AMC"),
    (5109, "REPAIR_MAINTENANCE_EXP", "CCTV AMC"),
    (5195, "OTHER_EXPENSES", "GST on Asset Disposal"),
    (5196, "OTHER_EXPENSES", "Gifts & Donations Given"),
    (5150, "STAFF_EXPENSES", "Salary"),
    (5160, "ADMIN_EXPENSES", "Phone Charges"),
    (5170, "OTHER_EXPENSES", "Electricity"),
    (5180, "OTHER_EXPENSES", "Water Tax"),
    (5190, "OTHER_EXPENSES", "House Tax"),
    (5101, "ADMIN_EXPENSES", "Insurance Premium Paid"),
    (5200, "OTHER_EXPENSES", "Duties Paid"),
    (5210, "OTHER_EXPENSES", "Taxes Paid"),
    (5110, "DEPRECIATION_EXP", "Depreciation"),
    (5111, "STAFF_EXPENSES", "Staff PF/ESI and Welfare"),
    (5115, "FINANCE_COSTS", "Interest on Borrowings"),
    (5116, "FINANCE_COSTS", "Bank Charges"),
    (5117, "ADMIN_EXPENSES", "Legal and Professional"),
    (5118, "ADMIN_EXPENSES", "Security Services"),
    (5119, "REPAIR_MAINTENANCE_EXP", "Housekeeping and Gardening"),
    (5120, "ADMIN_EXPENSES", "Rent Paid"),
    (5121, "OTHER_EXPENSES", "Event Expenses"),
    (5122, "OTHER_EXPENSES", "Bad Debts"),
    (5123, "OTHER_EXPENSES", "Loss on Sale of Assets"),
    (5124, "OTHER_EXPENSES", "Penalties and Late Fees"),
    (5130, "OTHER_EXPENSES", "Miscellaneous"),
    (5140, "REPAIR_MAINTENANCE_EXP", "Vehicle Expenditure"),
    (4220, "OTHER_INCOME", "Society Fine Charge"),
    (4230, "MAINTENANCE_INCOME", "Society Fees"),
    (4240, "OTHER_INCOME", "Event Ticket Income"),
    (4241, "OTHER_INCOME", "Holi Ticket Income"),
    (4242, "OTHER_INCOME", "Diwali Ticket Income"),
    (2290, "TAX_PAYABLE", "TDS Payable"),
    (2295, "TAX_PAYABLE", "Statutory Dues Payable"),
]


def seed_account_statutory_mappings(cur, conn, society_id: int):
    seed_society_legal_regime(cur, conn, society_id)

    inserted = 0
    for (account_id, head_code, source_ref) in UP_AOA_ACCOUNT_MAPPINGS:
        acc = _one(cur,
            "SELECT 1 FROM accounts WHERE id=%s AND society_id=%s",
            (account_id, society_id))
        if not acc:
            continue
        row = _one(cur,
            "SELECT 1 FROM account_statutory_mappings "
            "WHERE society_id=%s AND account_id=%s AND regime_code=%s AND effective_from=%s",
            (society_id, account_id, "UP_AOA_2010", '2011-11-16'))
        if row:
            continue
        cur.execute(
            """INSERT INTO account_statutory_mappings
               (society_id, account_id, regime_code, head_code, effective_from, source_reference)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (society_id, account_id, "UP_AOA_2010", head_code, '2011-11-16', source_ref),
        )
        conn.commit()
        inserted += 1
    if inserted:
        print(f"  ✓ Account statutory mappings seeded ({inserted} new rows)")


def seed_accounts(cur, conn, society_id: int, commit: bool = True):
    """
    Insert this society's chart of accounts using the literal seed-constant
    `aid` values as the real `accounts.id` (accounts.id is scoped per-society).
    Two-pass insert (parent first N/A, then backfill) to avoid FK ordering
    issues — same convention as before, ids now on the block scheme.

    commit=False leaves the surrounding transaction open so the caller can make
    seeding and a following write atomic (the Setup Wizard does this, A14).
    """
    created = 0
    inserted_ids = set()

    for (aid, name, tab, header, parent, drcr, has_bf, dep, mutuality, tds_section) in ACCOUNTS:
        try:
            cur.execute("SELECT 1 FROM accounts WHERE id = %s AND society_id = %s", (aid, society_id))
            if cur.fetchone():
                continue
            cur.execute(
                """INSERT INTO accounts
                   (id, society_id, name, tab_name, header, parent_account_id,
                    drcr_account, has_bf, depreciation_percent,
                    is_depreciable, mutuality_nature, tds_section)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (aid, society_id, name, tab, header, None,
                 drcr, has_bf, dep, dep < 100,
                 mutuality, tds_section),
            )
            inserted_ids.add(aid)
            created += 1
        except Exception as exc:
            conn.rollback()
            raise RuntimeError(
                f"Failed to seed account {aid} ({name!r}); aborting chart-of-accounts setup"
            ) from exc

    for (aid, name, tab, header, parent, drcr, has_bf, dep, mutuality, tds_section) in ACCOUNTS:
        if parent is not None and aid in inserted_ids:
            cur.execute(
                "UPDATE accounts SET parent_account_id = %s WHERE id = %s AND society_id = %s",
                (parent, aid, society_id),
            )

    # Statutory principal locks (see accounts.statutory_lock_pct in
    # estatehub.sql). Keyed by account id so the lock travels with the seeded
    # chart rather than depending on how a society later renames the account.
    #
    # Only the Corpus Fund is locked, and locked at 100%. UP RERA plus the UP
    # AOA Model Bye-Laws treat a builder's corpus handover as inviolable
    # principal: the interest it earns is income and freely usable, but the
    # principal is not the society's to spend. Every other fund (Capital,
    # Reserve, Sinking, Repair & Maintenance) is spendable against a General
    # Body / Managing Committee resolution, so those deliberately stay at 0.
    for aid, lock_pct in STATUTORY_PRINCIPAL_LOCKS.items():
        cur.execute(
            "UPDATE accounts SET statutory_lock_pct = %s WHERE id = %s AND society_id = %s",
            (lock_pct, aid, society_id),
        )

    if commit:
        conn.commit()

    if society_id == 1:
        cur.execute(
            "SELECT setval(pg_get_serial_sequence('accounts','id'), "
            "(SELECT COALESCE(MAX(id),1) FROM accounts))"
        )
        if commit:
            conn.commit()
    return created


def seed_demo_adviser_confirmations(cur, conn, society_id: int):
    """DEMO DATA ONLY: confirm the demo society's adviser decisions so the demo engines are not blocked.

    A real society has to do this itself, from Governance > Adviser Decisions, with its own Advocate / CA / Auditor
    reference and PDF (Plan v3, Phase 0). The reference below says plainly that it is not an opinion. The decisions
    start on 2000-01-01 so the seed's back-dated history is covered. Needs two different people in the Secretary and
    Treasurer seats; if the seat holders are not distinct the decisions are left provisional and the engines will block.
    """
    cur.execute("SELECT fn_init_society_decisions(%s, NULL, DATE '2000-01-01')", (society_id,))
    cur.execute("""SELECT office_code, user_id FROM committee_offices
                    WHERE society_id=%s AND status='active' AND office_code IN ('secretary','treasurer')""", (society_id,))
    holders = {r["office_code"]: r["user_id"] for r in cur.fetchall()}
    seated_treasurer = "treasurer" not in holders
    if seated_treasurer:
        # The demo committee has no Treasurer (other tests rely on that seat being vacant). Seat one committee member
        # as Treasurer just long enough to sign, then end the office below; the approvals keep the office record.
        cur.execute("""SELECT apartment_id, holder_name, user_id, appointed_by FROM committee_offices
                        WHERE society_id=%s AND status='active' AND office_code='working_committee_member'
                        ORDER BY id LIMIT 1""", (society_id,))
        member = cur.fetchone()
        if member:
            cur.execute("SELECT fn_appoint_office_bearer(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (society_id, member["apartment_id"], "treasurer", member["holder_name"], member["user_id"],
                         OFFICE_TERM_START, None, OFFICE_RESOLUTION_REF, None, member["appointed_by"]))
            holders["treasurer"] = member["user_id"]
    if len(holders) < 2 or holders["secretary"] == holders["treasurer"] or None in holders.values():
        conn.commit()
        print("  ! Adviser decisions left PROVISIONAL: the demo Secretary and Treasurer are not two different logins.")
        return
    pdf = (b"%PDF-1.4\n% DEMO SEED - NOT AN ADVISER'S OPINION. Replace with the real document.\n"
           b"1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    cur.execute("""INSERT INTO adviser_reference_documents (society_id, file_name, size_bytes, sha256, content)
                   VALUES (%s, 'DEMO-seed-placeholder.pdf', %s, encode(sha256(%s::bytea),'hex'), %s) RETURNING id""",
                (society_id, len(pdf), pdf, pdf))
    doc_id = cur.fetchone()["id"]
    cur.execute("""UPDATE society_decision_types SET on_behalf_of='CA', reference_text='DEMO-SEED (not an opinion)', reference_doc_id=%s
                    WHERE society_id=%s AND approved_status='provisional'""", (doc_id, society_id))
    cur.execute("""UPDATE rule_parameter_defs SET on_behalf_of='CA', reference_text='DEMO-SEED (not an opinion)', reference_doc_id=%s
                    WHERE society_id=%s AND approved_status='provisional'""", (doc_id, society_id))
    cur.execute("SELECT 'decision' AS kind, id FROM society_decision_types WHERE society_id=%s AND approved_status='provisional' "
                "UNION ALL SELECT 'rule', id FROM rule_parameter_defs WHERE society_id=%s AND approved_status='provisional'",
                (society_id, society_id))
    for row in cur.fetchall():
        for role in ("secretary", "treasurer"):
            cur.execute("SELECT fn_sign_society_decision(%s,%s,%s,%s)", (row["kind"], row["id"], role, holders[role]))
    if seated_treasurer:
        cur.execute("""UPDATE committee_offices SET status='ended', term_end=CURRENT_DATE, ended_at=NOW(),
                              ended_reason='Demo seed: seated only to sign the demo adviser decisions'
                        WHERE society_id=%s AND office_code='treasurer' AND status='active'""", (society_id,))
    conn.commit()
    print("  ✓ DEMO adviser decisions confirmed (placeholder reference; a real society fills these itself)")


def seed_society_created_by(cur, conn, society_id: int, admin_uid: int):
    """Every login of the society was created by its admin (the admin row itself is stamped by seed_admin_created_by)."""
    cur.execute("UPDATE users SET created_by = %s WHERE society_id = %s AND created_by IS NULL AND id <> %s",
                (admin_uid, society_id, admin_uid))
    conn.commit()


def seed_fill_optional_columns(cur, conn, society_id: int, admin_uid: int):
    """Last step of each society's seed: fill the plain-data columns that the earlier seeders leave NULL, wherever the
    row exists. Every statement is guarded by `IS NULL`, so it is safe to run twice and never overwrites a value.

    Deliberately NOT filled (they stay NULL, and the seed must not invent them):
      - tax opinions that change how tax is computed: accounts.gst_class_ref / gst_supply_class, the fund GST-exempt and
        ITC-reversal confirmations, TDS section / RCM category on expenses and vendors (a CA / advocate gives these);
      - audit_events and adviser_reference_documents (immutable evidence: they cannot be edited after the fact);
      - lifecycle / runtime values: effective_to, end_date, ended_*, updated_at, tokens, last_login, reset_*, last_emailed
        / printed, reported_* on receivables, payment_gateway_id (no gateway in the demo), cheque_no (no cheque payments);
      - values that only exist once an event has happened: matched statement-line entities, poll choices 4-5 beyond a
        poll's choice_count, tenancy_end of a running tenancy."""
    sid = (society_id,)
    steps = [
        # An office-bearer's term: 3 years from the day it started (typical AOA / co-operative term; demo assumption).
        ("committee terms", """UPDATE committee_offices SET term_end = (term_start + INTERVAL '3 years' - INTERVAL '1 day')::date
                                WHERE society_id = %s AND status = 'active' AND term_end IS NULL"""),
        # Fixed deposits only (funds have no fixed rate or maturity). The rate is read from the name ('FD 7.25%'),
        # otherwise 7%; a matured one matured the day it was sold, the others run one year from purchase.
        ("deposit rate/maturity", r"""UPDATE deposits
              SET interest_rate = COALESCE(NULLIF(substring(deposit_name from '([0-9]+\.[0-9]+)%%'), '')::numeric, 7.000),
                  maturity_date = CASE WHEN deposit_name ~* 'matured' AND sale_date IS NOT NULL THEN sale_date
                                       ELSE (purchase_date + INTERVAL '1 year')::date END
            WHERE society_id = %s AND interest_rate IS NULL AND maturity_date IS NULL AND purchase_date IS NOT NULL
              AND deposit_name ~* '(\mFD\M|fixed deposit)'"""),
        # A vendor that has been invited and bid has a bid amount.
        ("vendor bid amounts", """UPDATE concerns_assigns SET bid_amount = 1500 + 250 * (id %% 8)
                                   WHERE society_id = %s AND role = 'VND' AND bid_amount IS NULL
                                     AND status IN ('bid_submitted','assigned','accepted','resolved','closed')"""),
        ("resolved/closed by", """UPDATE concerns_assigns SET resolved_by = COALESCE(resolved_by, assigned_by),
                                         closed_by = CASE WHEN status = 'closed' THEN COALESCE(closed_by, assigned_by) END
                                   WHERE society_id = %s AND status IN ('resolved','closed')
                                     AND (resolved_by IS NULL OR (status = 'closed' AND closed_by IS NULL))"""),
        # The signed day's cash count agrees with the books (the same derived balance the cashbook screen compares).
        ("cashbook cash count", """UPDATE cashbook_signatures
                                      SET closing_cash_declared = fn_cih_balance_asof(society_id, day),
                                          notes = 'Cash counted at close of day; agrees with the cashbook'
                                    WHERE society_id = %s AND closing_cash_declared IS NULL AND signed_at IS NOT NULL"""),
        # A gate / duty entry is a manual one (no geofence or QR proof in the demo); closed shifts record who closed them.
        ("gate method", """UPDATE gate_access SET method = 'manual',
                                  updated_by = CASE WHEN time_out IS NOT NULL THEN COALESCE(updated_by, created_by) ELSE updated_by END
                            WHERE society_id = %s AND method IS NULL"""),
        ("segregation-of-duties user", "UPDATE sod_step_log SET user_id = %s WHERE society_id = %s AND user_id IS NULL"),
        ("decision-type creator", "UPDATE society_decision_types SET created_by = %s WHERE society_id = %s AND created_by IS NULL"),
        ("sealed annex submitter", """UPDATE onboarding_annexes SET submitted_by = %s, submitted_at = COALESCE(sealed_at, created_at)
                                       WHERE society_id = %s AND status IN ('submitted','sealed') AND submitted_at IS NULL"""),
        # A flat-owner's role grant is linked to their apartment (entity_link is "the apartment this grant is about").
        ("role entity link", """UPDATE user_role_assignments ura SET entity_link = u.linked_id
                                  FROM users u
                                 WHERE u.id = ura.user_id AND ura.society_id = %s AND ura.entity_link IS NULL
                                   AND u.role = 'apartment' AND u.linked_id IS NOT NULL"""),
    ]
    filled = []
    for label, sql in steps:
        # "%s" count decides the parameters: (admin, society) for the *_by steps, (society) for the rest.
        params = (admin_uid, society_id) if sql.count("%s") == 2 else sid
        cur.execute(sql, params)
        if cur.rowcount:
            filled.append(f"{label} ({cur.rowcount})")
    conn.commit()
    print(f"  ✓ Optional columns filled: {', '.join(filled) if filled else 'nothing to fill'}")


def seed_admin_created_by(cur, conn, admin_uid: int):
    cur.execute(
        "UPDATE users SET created_by = %s WHERE id = %s AND created_by IS NULL",
        (admin_uid, admin_uid),
    )
    conn.commit()


# ══ Indian CHS/RWA compliance: CBDT TDS section → rate + thresholds ══
# Tuple: (section, discriminator, nature, rate, rate_no_pan,
#          single_bill_threshold, annual_aggregate_threshold,
#          effective_from, act_version, section_2025)
#
# act_version: 'IT1961' = Income-tax Act 1961 (pre-1-Apr-2026)
#              'IT2025' = Income-tax Act 2025 (w.e.f. 1-Apr-2026, Sec 393 Table)
# section_2025: Cross-reference under IT Act 2025 (None where not mapped).
#
# Finance Act 2025 / 2024 changes (ER.md T-01):
#   194H  : threshold raised ₹15,000 → ₹20,000 from 1-Apr-2025 [FA 2025]
#   194-IB: rate reduced 5% → 2% from 1-Oct-2024 [FA 2024]
#   206AB : omitted by Finance Act 2025 from 1-Apr-2025
#
# Income-tax Act 2025 (ER.md T-02):
#   Applies from 1-Apr-2026. Residents' TDS is s.393(1), non-residents s.393(2),
#   "any person" s.393(3), salary s.392, higher rate for no PAN s.397(2).
#   The IT2025 rows live in TDS_IT2025_SEED below (figures from the Income-tax
#   Department's text of s.393).
#   IT1961 rows remain for look-ups of pre-Apr-2026 transactions; their
#   section_2025 field is the cross-reference to the 2025 Act.
TDS_SECTION_RATE_SEED = [
    # ── FY 2024-25 baseline (effective 2024-04-01, IT1961) ──────────────────
    ('192',    None,          'Salary income',                                            0.00, 20.00,        0,        0, '2024-04-01', 'IT1961', 'Sec 392'),
    ('192A',   None,          'Premature EPF withdrawal',                                10.00, 30.00,    50000,    50000, '2024-04-01', 'IT1961', 'Sec 392(7)'),
    ('193',    None,          'Interest on securities',                                  10.00, 20.00,    10000,    10000, '2024-04-01', 'IT1961', None),
    ('194',    None,          'Dividend on shares/mutual funds',                         10.00, 20.00,     5000,     5000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 7'),
    ('194A',   None,          'Interest other than securities',                          10.00, 20.00,    40000,    40000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 5(iii)'),
    ('194B',   None,          'Winnings from lottery, puzzles, crossword',               30.00, 30.00,    10000,    10000, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 1'),
    ('194BA',  None,          'Net winnings from online games',                          30.00, 30.00,        0,        0, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 2'),
    ('194BB',  None,          'Winnings from horse races',                               30.00, 30.00,    10000,    10000, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 3'),
    ('194C',   'ind_huf',     'Payments to contractors / subcontractors (Ind/HUF)',       1.00, 20.00,    30000,   100000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 6(i) [D(a)]'),
    ('194C',   'other',       'Payments to contractors / subcontractors (Others)',        2.00, 20.00,    30000,   100000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 6(i) [D(b)]'),
    ('194D',   'ind_huf',     'Insurance commission (Ind/HUF)',                           2.00, 20.00,    20000,    20000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 1(i)'),
    ('194D',   'company',     'Insurance commission (Company)',                          10.00, 20.00,    20000,    20000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 1(i)'),
    ('194DA',  None,          'Maturity proceeds from life insurance policies',           5.00, 20.00,   100000,   100000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 8(i)'),
    ('194EE',  None,          'Payments from National Savings Scheme (NSS)',             10.00, 20.00,     2500,     2500, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 6'),
    ('194F',   None,          'Repurchase of units by Mutual Fund/UTI',                 20.00, 20.00,        0,        0, '2024-04-01', 'IT1961', None),
    ('194G',   None,          'Commission on sale of lottery tickets',                   5.00, 20.00,    15000,    15000, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 4'),
    # 194H FY2024-25: threshold ₹15,000 (closed 2025-03-31 by seed_tds_section_rates)
    ('194H',   None,          'Brokerage or commission',                                  2.00, 20.00,    15000,    15000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 1(ii)'),
    # 194-I: ₹2,40,000/yr threshold (Finance Act 2019; unchanged by FA 2025)
    ('194-I',  'land_building',   'Rent on land, building, or furniture',                10.00, 20.00,   240000,   240000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 2(ii) [D(b)]'),
    ('194-I',  'plant_machinery', 'Rent on plant, machinery, or equipment',               2.00, 20.00,   240000,   240000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 2(ii) [D(a)]'),
    # 194-IB FY2024-25: rate 5% (closed 2024-09-30 by seed_tds_section_rates; 2% row below from 1-Oct-2024)
    ('194-IB', None,          'Rent paid by Individual / HUF (monthly rent > Rs 50,000)',  5.00, 20.00,   600000,   600000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 2(i)'),
    ('194-IA', None,          'Payment on transfer of immovable property',                1.00, 20.00,  5000000,  5000000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 3(i)'),
    ('194-IC', None,          'Monetary payment under Joint Development Agreement',      10.00, 20.00,        0,        0, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 3(ii)'),
    ('194J',   'technical',   'Technical fees, royalty, call centre operator',            2.00, 20.00,    50000,    50000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 6(iii) [D(a)]'),
    ('194J',   'professional','Professional fees, director fees, non-compete',           10.00, 20.00,    50000,    50000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 6(iii) [D(b)]'),
    ('194K',   None,          'Income in respect of mutual fund units',                  10.00, 20.00,     5000,     5000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 4(i)'),
    ('194M',   None,          'Contract/professional fees paid by Individual/HUF',        2.00, 20.00,  5000000,  5000000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 6(ii)'),
    ('194N',   None,          'Cash withdrawals from banking company/co-op bank',         2.00, 20.00, 10000000, 10000000, '2024-04-01', 'IT1961', 'Sec 393(3) Sl. 5'),
    ('194-O',  None,          'E-commerce operator on sale of goods/services',            0.10, 20.00,   500000,   500000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 8(v)'),
    ('194Q',   None,          'Purchase of goods exceeding specified limit',              0.10, 20.00,  5000000,  5000000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 8(ii)'),
    ('194R',   None,          'Benefit or perquisite arising from business/profession',  10.00, 20.00,    20000,    20000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 8(iv)'),
    ('194S',   None,          'Transfer of Virtual Digital Assets (Crypto, NFT)',         1.00, 20.00,    10000,    10000, '2024-04-01', 'IT1961', 'Sec 393(1) Sl. 8(vi)'),
    ('195',    None,          'Payments to Non-Resident / Foreign Company',              20.00, 20.00,        0,        0, '2024-04-01', 'IT1961', 'Sec 393(2)'),
    ('206AA',  None,          'Higher rate for failure to furnish PAN',                  20.00, 20.00,        0,        0, '2024-04-01', 'IT1961', 'Sec 397(2)'),
    # 206AB: omitted by Finance Act 2025 from 1-Apr-2025; row is closed by seed_tds_section_rates
    ('206AB',  None,          'Higher rate for non-filers of specified tax returns',      5.00, 20.00,        0,        0, '2024-04-01', 'IT1961', None),

    # ── Finance Act 2025 corrections (effective 2025-04-01) — T-01 ──────────
    # 194H threshold raised ₹15,000 → ₹20,000 [Finance Act 2025, w.e.f. 1-Apr-2025]
    ('194H',   None,          'Brokerage or commission',                                  2.00, 20.00,    20000,    20000, '2025-04-01', 'IT1961', 'Sec 393(1) Sl. 1(ii)'),

    # ── Finance Act 2024 correction (effective 2024-10-01) — T-01 ───────────
    # 194-IB rate reduced 5% → 2% [Finance Act 2024, w.e.f. 1-Oct-2024]
    ('194-IB', None,          'Rent paid by Individual / HUF (monthly rent > Rs 50,000)',  2.00, 20.00,   600000,   600000, '2024-10-01', 'IT1961', 'Sec 393(1) Sl. 2(i)'),

    # ── Income-tax Act 2025 rows (effective 2026-04-01) — T-02 ──────────────
    # The TDS engine must select by effective_from AND act_version='IT2025'
    # when the transaction date >= 2026-04-01.
    # 206AB is NOT seeded for IT2025 — omitted by Finance Act 2025 from 1-Apr-2025.
]


# ── Income-tax Act 2025 rows (effective 2026-04-01) — ER.md T-02 ─────────────
# Tuple: (section, discriminator, nature, rate, rate_no_pan, single_bill_threshold,
#         annual_aggregate_threshold, threshold_inclusive, threshold_basis, section_2025)
# Source: s.393 Income-tax Act 2025 (Income-tax Department text). Thresholds are
# 'exceeds' tests except threshold_inclusive rows (194-IA). Rent is Rs 50,000 per
# month (threshold_basis='month'), not per year.
TDS_IT2025_EFFECTIVE_FROM = '2026-04-01'
TDS_IT2025_SEED = [
    ('192', None, 'Salary income (Sec 392, not the Sec 393 table)', 0.00, 20.00, 0, 0, False, 'bill', 'Sec 392'),
    ('194', None, 'Dividend declared by a domestic company', 10.00, 20.00, 0, 0, False, 'bill', 'Sec 393(1) Sl. 7'),
    ('194A', None, 'Interest other than on securities (specified person)', 10.00, 20.00, 10000, 10000, False, 'bill', 'Sec 393(1) Sl. 5(iii)'),
    ('194B', None, 'Winnings from lottery, crossword, card/other game, betting', 30.00, 30.00, 10000, 0, False, 'transaction', 'Sec 393(3) Sl. 1'),
    ('194BA', None, 'Net winnings from online games', 30.00, 30.00, 0, 0, False, 'bill', 'Sec 393(3) Sl. 2'),
    ('194BB', None, 'Winnings from horse races', 30.00, 30.00, 10000, 0, False, 'transaction', 'Sec 393(3) Sl. 3'),
    ('194C', 'ind_huf', 'Contractor / sub-contractor (individual or HUF)', 1.00, 20.00, 30000, 100000, False, 'bill', 'Sec 393(1) Sl. 6(i) [D(a)]'),
    ('194C', 'other', 'Contractor / sub-contractor (other than individual or HUF)', 2.00, 20.00, 30000, 100000, False, 'bill', 'Sec 393(1) Sl. 6(i) [D(b)]'),
    ('194D', 'ind_huf', 'Insurance commission (individual / HUF payee)', 2.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(1) Sl. 1(i)'),
    ('194D', 'company', 'Insurance commission (company payee)', 10.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(1) Sl. 1(i)'),
    ('194DA', None, 'Life insurance policy payout (tax on the income comprised in it)', 2.00, 20.00, 100000, 100000, False, 'bill', 'Sec 393(1) Sl. 8(i)'),
    ('194EE', None, 'Payment of amount referred to in s.80CCA(2)(a) (NSS)', 10.00, 20.00, 2500, 2500, False, 'bill', 'Sec 393(3) Sl. 6'),
    ('194G', None, 'Commission / prize on lottery tickets', 2.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(3) Sl. 4'),
    ('194H', None, 'Commission or brokerage (not insurance commission)', 2.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(1) Sl. 1(ii)'),
    ('194-I', 'land_building', 'Rent: land, building, furniture or fittings', 10.00, 20.00, 50000, 0, False, 'month', 'Sec 393(1) Sl. 2(ii) [D(b)]'),
    ('194-I', 'plant_machinery', 'Rent: machinery, plant or equipment', 2.00, 20.00, 50000, 0, False, 'month', 'Sec 393(1) Sl. 2(ii) [D(a)]'),
    ('194-IB', None, 'Rent paid by a person who is not a specified person', 2.00, 20.00, 50000, 0, False, 'month', 'Sec 393(1) Sl. 2(i)'),
    ('194-IA', None, 'Transfer of immovable property (1% of higher of price / stamp-duty value)', 1.00, 20.00, 5000000, 0, True, 'bill', 'Sec 393(1) Sl. 3(i)'),
    ('194-IC', None, 'Consideration under a joint development agreement', 10.00, 20.00, 0, 0, False, 'bill', 'Sec 393(1) Sl. 3(ii)'),
    ('194J', 'technical', 'Technical services, film royalty, call-centre operator', 2.00, 20.00, 50000, 50000, False, 'bill', 'Sec 393(1) Sl. 6(iii) [D(a)]'),
    ('194J', 'professional', 'Professional fees, other royalty, non-compete fees', 10.00, 20.00, 50000, 50000, False, 'bill', 'Sec 393(1) Sl. 6(iii) [D(b)]'),
    ('194J', 'director', 'Remuneration / fees / commission to a company director (not salary)', 10.00, 20.00, 0, 0, False, 'bill', 'Sec 393(1) Sl. 6(iii) [D(b), nil threshold]'),
    ('194K', None, 'Income from mutual fund / specified undertaking / specified company units', 10.00, 20.00, 10000, 10000, False, 'bill', 'Sec 393(1) Sl. 4(i)'),
    ('194M', None, 'Contract / professional / commission paid by individual or HUF', 2.00, 20.00, 5000000, 5000000, False, 'bill', 'Sec 393(1) Sl. 6(ii)'),
    ('194N', None, 'Cash withdrawal from bank / co-op bank / post office (Rs 1 cr; Rs 3 cr for co-op recipient)', 2.00, 20.00, 10000000, 10000000, False, 'bill', 'Sec 393(3) Sl. 5'),
    ('194-O', None, 'E-commerce operator: sale of goods / services by participant', 0.10, 5.00, 0, 0, False, 'bill', 'Sec 393(1) Sl. 8(v)'),
    ('194Q', None, 'Purchase of goods above Rs 50 lakh (flat rate; tax is on the excess)', 0.10, 5.00, 5000000, 5000000, False, 'bill', 'Sec 393(1) Sl. 8(ii)'),
    ('194R', None, 'Benefit or perquisite from business / profession', 10.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(1) Sl. 8(iv)'),
    ('194S', None, 'Transfer of virtual digital asset (exemption proxy: Rs 10,000)', 1.00, 20.00, 10000, 10000, False, 'bill', 'Sec 393(1) Sl. 8(vi)'),
    ('194T', None, 'Remuneration / interest paid by a firm to a partner', 10.00, 20.00, 20000, 20000, False, 'bill', 'Sec 393(3) Sl. 7'),
    ('195', None, 'Payments to non-residents', 20.00, 20.00, 0, 0, False, 'bill', 'Sec 393(2)'),
    ('206AA', None, 'Higher rate where PAN is not furnished', 20.00, 20.00, 0, 0, False, 'bill', 'Sec 397(2)'),
]


def tds_wizard_rows():
    """The rows the Setup Wizard offers: ONE per (section, discriminator), the one in force today.

    TDS_SECTION_RATE_SEED also carries dated history (194H and 194-IB each appear twice: an older and a newer
    rate). The wizard saves the figure the Admin / CA types as the society's current rate, so offering both
    history rows made two boxes for one thing and the later one silently won. Earlier dated rates are added
    afterwards, one by one, on Settings > TDS & GST Rates > "Add a rate". Rows keep the seed's tuple shape and
    first-seen order, so existing code that indexes item[0..9] works unchanged."""
    latest, order = {}, []
    for row in TDS_SECTION_RATE_SEED:
        key = (row[0], row[1])
        if key not in latest:
            order.append(key)
            latest[key] = row
        elif str(row[7]) > str(latest[key][7]):
            latest[key] = row
    return [latest[k] for k in order]


def it2025_twin(section, discriminator=None):
    """The Income-tax Act 2025 (s.393) row that matches an IT1961 (section, discriminator), shaped as the 'it2025'
    object fn_complete_society_setup reads, or None when the 2025 table carries no such row (193, 192A, 194F and
    206AB have none, so a society gets no 2025 twin for them and the expense form flags it instead).

    Only the statutory parts are returned: thresholds, whether the threshold is inclusive, what it is measured over
    (bill / month / transaction) and the s.393 cross-reference. The RATE is never taken from here; the setup
    function copies the rate the Admin or CA entered, so no rate is assumed.
    """
    for (sec, disc, _nature, _rate, _rate_no_pan, single_thr, annual_thr,
         inclusive, basis, section_2025) in TDS_IT2025_SEED:
        if sec == section and disc == discriminator:
            return {
                "single_bill_threshold": single_thr,
                "annual_aggregate_threshold": annual_thr,
                "threshold_inclusive": inclusive,
                "threshold_basis": basis,
                "section_2025": section_2025,
            }
    return None


def seed_tds_section_rates(cur, conn, society_id: int):
    """Seed TDS section rates for a society (ER.md T-01, T-02).

    Inserts the IT1961 history (TDS_SECTION_RATE_SEED) and the Income-tax Act
    2025 rows (TDS_IT2025_SEED). Idempotent: an existing
    (section, discriminator, effective_from, act_version) row is left alone.
    """
    all_rows = []
    for (section, disc, nature, rate, rate_no_pan, single_thr, annual_thr,
         eff_from, act_version, section_2025) in TDS_SECTION_RATE_SEED:
        all_rows.append((section, disc, nature, rate, rate_no_pan, single_thr,
                         annual_thr, eff_from, act_version, section_2025,
                         False, "bill"))
    for (section, disc, nature, rate, rate_no_pan, single_thr, annual_thr,
         inclusive, basis, section_2025) in TDS_IT2025_SEED:
        all_rows.append((section, disc, nature, rate, rate_no_pan, single_thr,
                         annual_thr, TDS_IT2025_EFFECTIVE_FROM, "IT2025",
                         section_2025, inclusive, basis))

    inserted = 0
    for (section, discriminator, nature, rate, rate_no_pan, single_thr,
         annual_thr, eff_from, act_version, section_2025,
         inclusive, basis) in all_rows:
        row = _one(
            cur,
            "SELECT 1 FROM tds_section_rates "
            "WHERE society_id=%s AND section=%s AND discriminator IS NOT DISTINCT FROM %s "
            "AND effective_from=%s AND act_version=%s",
            (society_id, section, discriminator, eff_from, act_version),
        )
        if row:
            continue
        cur.execute(
            """INSERT INTO tds_section_rates
               (society_id, section, discriminator, nature_of_income, rate, rate_no_pan,
                single_bill_threshold, annual_aggregate_threshold, effective_from,
                act_version, section_2025, threshold_inclusive, threshold_basis)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT DO NOTHING""",
            (society_id, section, discriminator, nature, rate, rate_no_pan,
             single_thr, annual_thr, eff_from, act_version, section_2025,
             inclusive, basis),
        )
        conn.commit()
        inserted += 1
    # 206AB was omitted by the Finance Act 2025 from 1-Apr-2025: keep the row for
    # look-backs only, so it must not stay open-ended.
    # Close each superseded row on the day before its replacement starts, so the
    # history reads as a clean timeline rather than overlapping open-ended rows.
    for section, eff_from, eff_to in (
        ('206AB', None,         '2025-03-31'),   # omitted by Finance Act 2025
        ('194H',  '2024-04-01', '2025-03-31'),   # threshold 15,000 -> 20,000
        ('194-IB', '2024-04-01', '2024-09-30'),  # rate 5% -> 2% from 1-Oct-2024
    ):
        cur.execute(
            "UPDATE tds_section_rates SET effective_to = %s::date "
            "WHERE society_id=%s AND section=%s AND act_version='IT1961' "
            "AND effective_to IS NULL AND (%s::date IS NULL OR effective_from = %s::date)",
            (eff_to, society_id, section, eff_from, eff_from),
        )
    # The Income-tax Act 1961 stops governing on 31-Mar-2026; the IT2025 rows take over.
    cur.execute(
        "UPDATE tds_section_rates SET effective_to = DATE '2026-03-31' "
        "WHERE society_id=%s AND act_version='IT1961' AND effective_to IS NULL",
        (society_id,),
    )
    conn.commit()
    if inserted:
        print(f"  \u2713 TDS section rates seeded ({inserted} rows, IT1961 + IT2025 effective-dated)")


def seed_brought_forward(cur, conn, society_id: int, admin_uid: int):
    cur.execute(
        """SELECT id, drcr_account FROM accounts
           WHERE society_id = %s AND has_bf = TRUE
           ORDER BY id""",
        (society_id,),
    )
    bf_accounts = cur.fetchall()

    for row in bf_accounts:
        acc_id = row["id"]
        drcr = row["drcr_account"] or "Dr"
        amount = BF_VALUES.get(acc_id, 0.00)

        cur.execute(
            """INSERT INTO brought_forward
               (society_id, financial_year, acc_id, drcr_bf, bf_amount,
                is_auto_calculated, remarks)
               VALUES (%s,%s,%s,%s,%s,FALSE,%s)
               ON CONFLICT ON CONSTRAINT uq_bf_society_fy_acc
               DO UPDATE SET bf_amount = EXCLUDED.bf_amount,
                             drcr_bf   = EXCLUDED.drcr_bf,
                             updated_at = NOW()""",
            (society_id, BF_FY, acc_id, drcr, amount,
             f"Opening balance for FY {BF_FY}"),
        )
        conn.commit()

    print(f"  ✓ Brought-forward balances seeded for FY {BF_FY} "
          f"({len(bf_accounts)} accounts with has_bf=TRUE)")


def seed_primary_bank_account(cur, conn, society_id: int):
    """Points societies.primary_bank_account_id at SBI (tab 'SBI' under
    BkAc 1310). Under the block scheme the account id is 1311."""
    cur.execute(
        """SELECT a.id FROM accounts a JOIN accounts p
                  ON p.id = a.parent_account_id AND p.society_id = a.society_id
           WHERE a.society_id = %s AND a.tab_name = 'SBI' AND p.tab_name = 'BkAc'""",
        (society_id,),
    )
    row = cur.fetchone()
    if not row:
        log.warning("SBI account not found — primary_bank_account_id left unset")
        return
    cur.execute(
        "UPDATE societies SET primary_bank_account_id = %s WHERE id = %s",
        (row["id"], society_id),
    )
    conn.commit()
    print(f"  ✓ primary_bank_account_id -> SBI (id={row['id']})")


def seed_master_admin(cur, conn) -> int:
    row = _one(cur, "SELECT id FROM users WHERE is_master_admin = TRUE")
    if row:
        print("  ✓ Master admin already exists — skipped.")
        return row["id"]
    row = _one(
        cur,
        """INSERT INTO users (email, password_hash, name, role, login_method, is_master_admin)
           VALUES (%s, %s, %s, 'admin', 'password', TRUE)
           ON CONFLICT (email) DO UPDATE SET is_master_admin = TRUE
           RETURNING id""",
        (MASTER["email"], generate_password_hash(MASTER["password"]), MASTER["name"]),
    )
    conn.commit()
    print(f"  ✓ Master admin  {MASTER['email']}  /  {MASTER['password']}")
    return row["id"]


def _calc_start(u):
    """apartments.apt_calc_start_date for a seeded owner: the explicit date, or (office-bearer flats) the first of
    next month, which keeps them free of arrears on seed day. NULL = the society's own calc_start_date."""
    if u.get("apt_calc_start_date"):
        return u["apt_calc_start_date"]
    return _next_month_start() if u.get("billing_from_next_month") else None


def seed_users(cur, conn, society_id: int):
    """Returns dict keyed by email -> {user_id, linked_id, cfg}."""
    result = {}
    admin_email = next((u["email"] for u in USERS if u["role"] == "admin"), None)
    _existing_admin = _one(cur, "SELECT id FROM users WHERE email = %s", (admin_email,)) if admin_email else None
    admin_uid = _existing_admin["id"] if _existing_admin else None
    for u in USERS:
        row = _one(cur, "SELECT id, linked_id FROM users WHERE email = %s", (u["email"],))
        if row:
            print(f"  · {u['email']} already exists — skipped.")
            result[u["email"]] = {"user_id": row["id"], "linked_id": row["linked_id"], "cfg": u}
            if u["role"] == "admin":
                admin_uid = row["id"]
            continue

        ph = generate_password_hash(u["password"])

        if u["role"] == "apartment":
            user_type = u.get("user_type", "owner")
            if user_type == "owner":
                row = _one(
                    cur,
                    """INSERT INTO apartments
                       (society_id,flat_number,owner_name,owner_photo,id_proof,
                        mobile,alt_mobile,alt_address,
                        apartment_size,apt_calc_start_date,active)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE)
                       ON CONFLICT (society_id,flat_number) DO UPDATE
                         SET owner_name = EXCLUDED.owner_name
                       RETURNING id""",
                    (society_id, u["flat_number"], u["name"],
                     f"photos/owner_{u['flat_number']}.jpg",
                     f"id_proofs/owner_{u['flat_number']}.jpg",
                     u.get("mobile", ""),
                     u.get("alt_mobile", ""), u.get("alt_address", ""),
                     u.get("apartment_size", 1000), _calc_start(u)),
                )
            else:
                row = _one(
                    cur,
                    """INSERT INTO apartments
                       (society_id,flat_number,owner_name,owner_photo,id_proof,
                        mobile,alt_mobile,alt_address,
                        apartment_size,apt_calc_start_date,active)
                       VALUES (%s,%s,'Pending',%s,%s,%s,%s,%s,%s,%s,TRUE)
                       ON CONFLICT (society_id,flat_number) DO UPDATE SET active=TRUE
                       RETURNING id""",
                    (society_id, u["flat_number"],
                     f"photos/member_{u['flat_number']}.jpg",
                     f"id_proofs/member_{u['flat_number']}.jpg",
                     u.get("mobile", ""),
                     u.get("alt_mobile", ""), u.get("alt_address", ""),
                     u.get("apartment_size", 1000), u.get("apt_calc_start_date")),
                )
            conn.commit()
            linked_id = row["id"] if row else None
            row = _one(
                cur,
                """INSERT INTO users (society_id,email,password_hash,role,login_method,name,linked_id,user_type)
                   VALUES (%s,%s,%s,'apartment','password',%s,%s,%s)
                   ON CONFLICT (email) DO NOTHING RETURNING id""",
                (society_id, u["email"], ph, u["name"], linked_id, user_type),
            )
            conn.commit()
            uid = row["id"] if row else None
            if uid:
                print(f"  ✓ {user_type.title():8} {u['email']}  /  {u['password']}  [{u['flat_number']}]")

        elif u["role"] == "vendor":
            row = _one(
                cur,
                """INSERT INTO vendors
                   (society_id,business_name,name,logo,license,photo,
                    service_type,mobile,service_description,active,
                    pan_number,gstin,rcm_category,state)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s,%s,%s) RETURNING id""",
                (society_id, u.get("business_name", u["name"]), u["name"],
                 f"logos/{u.get('business_name', u['name']).replace(' ', '_').lower()}.png",
                 f"licenses/{u.get('business_name', u['name']).replace(' ', '_').lower()}.pdf",
                 f"photos/{u['name'].replace(' ', '_').lower()}.jpg",
                 u.get("service_type", "General"), u.get("mobile", ""),
                 u.get("service_description", "Best in town"),
                 u.get("pan_number"), u.get("gstin"), u.get("rcm_category"), u.get("state")),
            )
            conn.commit()
            linked_id = row["id"] if row else None
            row = _one(
                cur,
                """INSERT INTO users (society_id,email,password_hash,role,login_method,name,linked_id)
                   VALUES (%s,%s,%s,'vendor','password',%s,%s)
                   ON CONFLICT (email) DO NOTHING RETURNING id""",
                (society_id, u["email"], ph, u["name"], linked_id),
            )
            conn.commit()
            uid = row["id"] if row else None
            if uid:
                print(f"  ✓ Vendor   {u['email']}  /  {u['password']}")

        elif u["role"] == "security":
            row = _one(
                cur,
                """INSERT INTO security_staff
                   (society_id,name,photo,id_proof,mobile,shift,salary_per_shift,
                    joining_date,active)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,CURRENT_DATE,TRUE) RETURNING id""",
                (society_id, u["name"],
                 f"photos/{u['name'].replace(' ', '_').lower()}.jpg",
                 f"id_proofs/{u['name'].replace(' ', '_').lower()}.jpg",
                 u.get("mobile", ""),
                 u.get("shift", "morning"), u.get("salary", 10000)),
            )
            conn.commit()
            linked_id = row["id"] if row else None
            row = _one(
                cur,
                """INSERT INTO users (society_id,email,password_hash,role,login_method,name,linked_id)
                   VALUES (%s,%s,%s,'security','password',%s,%s)
                   ON CONFLICT (email) DO NOTHING RETURNING id""",
                (society_id, u["email"], ph, u["name"], linked_id),
            )
            conn.commit()
            uid = row["id"] if row else None
            if uid:
                print(f"  ✓ Security {u['email']}  /  {u['password']}")

        elif u["role"] in STAFF_LOGIN_ROLES:
            row = _one(
                cur,
                """INSERT INTO users (society_id,email,password_hash,role,login_method,name)
                   VALUES (%s,%s,%s,%s,'password',%s)
                   ON CONFLICT (email) DO NOTHING RETURNING id""",
                (society_id, u["email"], ph, u["role"], u["name"]),
            )
            conn.commit()
            if row:
                print(f"  ✓ {u['role'].title():10} {u['email']}  /  {u['password']}")

        elif u["role"] == "admin":
            row = _one(
                cur,
                """INSERT INTO users (society_id,email,password_hash,role,login_method,name)
                   VALUES (%s,%s,%s,'admin','password',%s)
                   ON CONFLICT (email) DO NOTHING RETURNING id""",
                (society_id, u["email"], ph, u["name"]),
            )
            conn.commit()
            uid = row["id"] if row else None
            if uid:
                admin_uid = uid
                print(f"  ✓ Admin    {u['email']}  /  {u['password']}")

        final = _one(cur, "SELECT id, linked_id FROM users WHERE email = %s", (u["email"],))
        result[u["email"]] = {"user_id": final["id"], "linked_id": final["linked_id"], "cfg": u}
        if u["role"] == "admin" and admin_uid is None:
            admin_uid = final["id"]

    return result


def seed_events_and_concerns(cur, conn, society_id: int, created_by: int = None, events=None, concerns=None):
    for ev in (EVENTS if events is None else events):
        if _one(cur, "SELECT id FROM events WHERE society_id=%s AND title=%s", (society_id, ev["title"])):
            continue
        cur.execute(
            """INSERT INTO events (society_id,title,description,event_date,event_time,venue,open_to,
                account_id,ticket_name,ticket_price,ticket_name2,ticket_price2,image)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL)""",
            (society_id, ev["title"], ev["description"], ev["date"], ev["time"], ev["venue"],
             ev["open_to"], ev.get("account_id"), ev.get("ticket_name", "Adult"),
             ev.get("ticket_price", 0), ev.get("ticket_name2", "Child"), ev.get("ticket_price2", 0)),
        )
        conn.commit()
        print(f"  ✓ Event    '{ev['title']}' on {ev['date']}")

    for con in (CONCERNS if concerns is None else concerns):
        apt_row = _one(cur, "SELECT id FROM apartments WHERE society_id=%s AND flat_number=%s",
                        (society_id, con["flat_number"]))
        apt_id = (apt_row or {}).get("id")
        existing = _one(cur, "SELECT id FROM concerns WHERE society_id=%s AND apartment_id=%s AND concern_type=%s",
                        (society_id, apt_id, con["type"]))
        if existing:
            continue
        preferred_time = con.get("preferred_time", "00:00:00")
        row = _one(
            cur,
            """INSERT INTO concerns (society_id,apartment_id,concern_type,description,
                preferred_time,status,created_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (society_id, apt_id, con["type"], con["desc"], preferred_time,
             con["status"], created_by),
        )
        conn.commit()
        concern_id = row["id"] if row else None
        print(f"  ✓ Concern  [{con['flat_number']}] {con['type']} — {con['status']}")

        assign_role = con.get("assign_role")
        assign_name = con.get("assign_name")
        if concern_id and assign_role and assign_name:
            entity_id = None
            if assign_role == "ADM":
                r = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='admin' AND name=%s",
                         (society_id, assign_name))
                entity_id = r["id"] if r else None
            elif assign_role == "VND":
                r = _one(cur, "SELECT id FROM vendors WHERE society_id=%s AND business_name=%s",
                         (society_id, assign_name))
                entity_id = r["id"] if r else None
            elif assign_role == "SEC":
                r = _one(cur, "SELECT id FROM security_staff WHERE society_id=%s AND name=%s",
                         (society_id, assign_name))
                entity_id = r["id"] if r else None

            if entity_id:
                cur.execute(
                    """INSERT INTO concerns_assigns (concern_id, society_id, role, entity_id,
                        invited_by, assigned_by, status)
                       VALUES (%s,%s,%s,%s,%s,%s,'assigned')
                       ON CONFLICT (concern_id, role, entity_id) DO NOTHING""",
                    (concern_id, society_id, assign_role, entity_id, created_by, created_by),
                )
                conn.commit()
                print(f"    ↳ Assigned to {assign_role} '{assign_name}'")


def seed_apt_charge_histories(cur, conn, society_id: int, apartments_by_flat: dict,
                                 admin_uid: int = None):
    if not _one(cur, """SELECT 1 FROM apt_charges_fines_basis
                         WHERE society_id=%s AND apt_id IS NULL AND end_date IS NULL""",
                (society_id,)):
        cur.execute(
            """INSERT INTO apt_charges_fines_basis
               (society_id, apt_id, start_date, end_date, apt_maintenance_rate,
                apt_maintenance_amount, apt_due_day, apt_interest_pct, apt_status,
                apt_sinking_fund_rate, apt_repair_fund_rate, charges_interest)
               VALUES (%s,NULL,%s,NULL,%s,0,%s,%s,TRUE,%s,%s,%s)""",
             (society_id, SOCIETY["calc_start_date"], 3.0, 5, None, 0.25, 0.25, True),
        )
        conn.commit()
        print("  ✓ Apartment charge basis (default, rate-based) added")

    b202 = apartments_by_flat.get("B-202")
    if b202:
        if not _one(cur, """SELECT 1 FROM apt_charges_fines_basis
                             WHERE society_id=%s AND apt_id=%s AND end_date IS NULL""",
                    (society_id, b202)):
            cur.execute(
                """INSERT INTO apt_charges_fines_basis
                   (society_id, apt_id, start_date, end_date, apt_maintenance_rate,
                    apt_maintenance_amount, apt_due_day, apt_interest_pct, apt_status,
                    apt_sinking_fund_rate, apt_repair_fund_rate, charges_interest)
                   VALUES (%s,%s,%s,NULL,0,%s,%s,%s,TRUE,%s,%s,%s)""",
                 (society_id, b202, B202_CHARGE_START, 3500.00, 5, None, 0.25, 0.25, True),
            )
            conn.commit()
            print("  ✓ Apartment charge basis (B-202, fixed amount) added")

    if not _one(cur, """SELECT 1 FROM ven_charges_fines_basis
                         WHERE society_id=%s AND ven_id IS NULL AND end_date IS NULL""",
                (society_id,)):
        cur.execute(
            """INSERT INTO ven_charges_fines_basis
               (society_id, ven_id, start_date, end_date, vendor_1day, vendor_7day, vendor_1mth,
                ven_status)
               VALUES (%s,NULL,%s,NULL,%s,%s,%s,TRUE)""",
            (society_id, SOCIETY["calc_start_date"], 100.0, 500.0, 2000.0),
        )
        conn.commit()
        print("  ✓ Vendor charge basis added")


SECURITY_ROSTER_DATES = [date(2026, 7, d) for d in (14, 15, 16, 17)]

# B-202 is billed on a flat per-apartment amount rather than the society's
# default rate x area, effective from this date.
B202_CHARGE_START = "2026-06-01"


def seed_security_roster_and_attendance(cur, conn, society_id: int, guards: list,
                                          admin_uid: int = None):
    roster_dates = SECURITY_ROSTER_DATES

    for g in guards:
        sec_id = g["linked_id"]
        for i, d in enumerate(roster_dates):
            cur.execute(
                """INSERT INTO security_roster (society_id, security_id, roster_date, shift_type,
                    assigned_by)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (society_id, security_id, roster_date) DO NOTHING""",
                (society_id, sec_id, d, g.get("shift", "morning"), admin_uid),
            )
            conn.commit()

            is_latest = (i == len(roster_dates) - 1)
            if not _one(cur, """SELECT 1 FROM gate_access
                                 WHERE society_id=%s AND entity_id=%s AND role='SEC'
                                   AND time_in::DATE=%s""",
                        (society_id, sec_id, d)):
                if is_latest:
                    cur.execute(
                        """INSERT INTO gate_access (society_id, entity_id, role, time_in, created_by)
                           VALUES (%s,%s,'SEC', %s,%s)""",
                        (society_id, sec_id, f"{d} 08:00:00", admin_uid),
                    )
                else:
                    cur.execute(
                        """INSERT INTO gate_access (society_id, entity_id, role, time_in, time_out,
                            created_by)
                           VALUES (%s,%s,'SEC', %s, %s,%s)""",
                        (society_id, sec_id, f"{d} 08:00:00", f"{d} 20:00:00", admin_uid),
                    )
                conn.commit()
        status = "ON duty (open shift)" if roster_dates else "—"
        print(f"  ✓ Security roster + attendance seeded for staff id={sec_id} "
              f"({len(roster_dates)} shifts, latest left {status})")


def seed_instruments_depreciation(cur, conn, society_id: int, admin_uid: int):
    """Instrument class is acc_id 1130 under the block scheme; the
    depreciation expense account is 5110 and the P&L root is 5100."""
    for item in INSTRUMENT_PURCHASES:
        if _one(cur, "SELECT id FROM assets WHERE society_id=%s AND asset_name=%s",
                (society_id, item["asset_name"])):
            print(f"  · Asset '{item['asset_name']}' already exists — skipped.")
            continue
        result = _one(
            cur,
            "SELECT * FROM fn_buy_asset(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (society_id, item["company_name"], item["asset_name"], item["asset_SNo"], item["purchase_value"],
             1130, item["purchase_date"], item.get("installation_date"), BANK_MODE, admin_uid,
             f"Instrument purchase - {item['asset_name']}"),
        )
        cur.execute(
            "UPDATE expenses SET transaction_id=%s WHERE id=%s",
            (item["reference"], result["expense_id"]),
        )
        conn.commit()
        print(f"  ✓ Instrument '{item['asset_name']}' purchased "
              f"{'(half-rate, post 1-Sep)' if item['half_rate'] else '(full-rate)'} "
              f"on {item['purchase_date']}")

    if not _one(cur, "SELECT id FROM assets WHERE society_id=%s AND asset_name=%s",
                (society_id, FULLY_DEPRECIATED_ASSET["asset_name"])):
        a = FULLY_DEPRECIATED_ASSET
        cur.execute(
            """INSERT INTO assets
               (society_id,company_name,asset_name,asset_SNo,purchase_date,purchase_value,
                acc_id,depreciation_rate,last_depreciation_date,disposed)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,FALSE)""",
            (society_id, a["company_name"], a["asset_name"], a["asset_SNo"],
             a["purchase_date"], a["purchase_value"], a["acc_id"],
             a["depreciation_rate"], a["last_depreciation_date"]),
        )
        conn.commit()
        print(f"  ✓ Asset    '{a['asset_name']}' — book_value=0, disposed=FALSE (still in use)")

    full_base = sum(i["purchase_value"] for i in INSTRUMENT_PURCHASES if not i["half_rate"])
    half_base = sum(i["purchase_value"] for i in INSTRUMENT_PURCHASES if i["half_rate"])

    dep_percent = next(row[7] for row in ACCOUNTS if row[0] == 1130)
    dep_full = round(full_base * (dep_percent / 100), 2)
    dep_half = round(half_base * (dep_percent / 100) * 0.5, 2)
    total_dep = round(dep_full + dep_half, 2)

    if total_dep <= 0:
        return

    already = _one(
        cur,
        """SELECT 1 FROM transactions
           WHERE society_id=%s AND acc_id=1190 AND trx_date=%s
             AND acc_particulars LIKE 'Depreciation on Instruments%%'""",
        (society_id, YEAR_END_DATE),
    )
    if already:
        print("  · Instruments depreciation journal already posted — skipped.")
        return

    journal_id = _one(cur, "SELECT NEXTVAL('seq_transaction_number') AS n")["n"]
    desc = (f"Depreciation on Instruments @ {dep_percent}% "
            f"(full ₹{dep_full} + half-year ₹{dep_half} on post-1-Sep additions)")

    # Dr Depreciation A/c (5110) / Cr Accumulated Depreciation (1190)
    cur.execute(
        """INSERT INTO transactions
           (society_id, entry_side, trx_date, acc_id, acc_particulars, amount, mode, status,
            created_by, source_table, journal_id, payment_gateway_id, role, entity_id, source_id, transaction_number)
           VALUES (%s,'Dr',%s,5110,%s,%s,'journal','paid',%s,'depreciation_seed',%s,NULL,NULL,NULL,NULL,NULL)""",
        (society_id, YEAR_END_DATE, desc, total_dep, admin_uid, journal_id),
    )
    cur.execute(
        """INSERT INTO transactions
           (society_id, entry_side, trx_date, acc_id, acc_particulars, amount, mode, status,
            created_by, source_table, journal_id, payment_gateway_id, role, entity_id, source_id, transaction_number)
           VALUES (%s,'Cr',%s,1190,%s,%s,'journal','paid',%s,'depreciation_seed',%s,NULL,NULL,NULL,NULL,NULL)""",
        (society_id, YEAR_END_DATE, desc, total_dep, admin_uid, journal_id),
    )
    conn.commit()
    print(f"  ✓ Depreciation journal posted: Dr Dep A/c ₹{total_dep} / Cr Accumulated Depreciation ₹{total_dep}")


def seed_simple_assets(cur, conn, society_id: int, admin_uid: int):
    for asset in SIMPLE_ASSETS:
        if _one(cur, "SELECT id FROM assets WHERE society_id=%s AND asset_name=%s",
                (society_id, asset["asset_name"])):
            continue
        result = _one(
            cur,
            "SELECT * FROM fn_buy_asset(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (society_id, asset["company_name"], asset["asset_name"], asset["asset_SNo"], asset["purchase_value"],
             asset["acc_id"], asset["purchase_date"], asset.get("installation_date"), BANK_MODE, admin_uid,
             f"Asset purchase - {asset['asset_name']}"),
        )
        cur.execute(
            "UPDATE expenses SET transaction_id=%s WHERE id=%s",
            (asset["reference"], result["expense_id"]),
        )
        conn.commit()
        print(f"  ✓ Asset    '{asset['asset_name']}' purchased on {asset['purchase_date']}")


# ═══════════════════════════════════════════════════════════════════════════════
# DEPOSIT SEEDING — intangible investments (FDs, bonds, MF units)
# ═══════════════════════════════════════════════════════════════════════════════
def seed_deposits(cur, conn, society_id: int, admin_uid: int):
    for dep in DEPOSIT_PURCHASES:
        if _one(cur, "SELECT id FROM deposits WHERE society_id=%s AND deposit_name=%s",
                (society_id, dep["deposit_name"])):
            print(f"  · Deposit '{dep['deposit_name']}' already exists — skipped.")
            continue

        mode = dep.get("mode", DEPOSIT_MODE)

        # Build fn_buy_deposit call
        result = _one(
            cur,
            """SELECT * FROM fn_buy_deposit(
                %s, %s, %s, %s, %s, %s, %s, %s, %s
            )""",
            (society_id, dep["deposit_name"], dep.get("isin", ""), dep["purchase_value"],
             dep["acc_id"], dep["purchase_date"], mode, admin_uid,
             f"Deposit purchase - {dep['deposit_name']}"),
        )

        # If disposed, also call fn_dispose_deposit (it sets disposed / sale_date / sale_value / disposed_by itself)
        if dep.get("disposed"):
            _one(
                cur,
                """SELECT * FROM fn_dispose_deposit(
                    %s, %s, %s, %s, %s, %s, %s, %s
                )""",
                (result["deposit_id"], dep["sale_value"], mode, admin_uid,
                 dep["sale_date"], f"Deposit disposal - {dep['deposit_name']}",
                 dep.get("sale_acc_id"), dep.get("tds_amount", 0.00)),
            )
            print(f"  ✓ Deposit  '{dep['deposit_name']}' purchased {dep['purchase_date']} & disposed {dep['sale_date']} (sale ₹{dep['sale_value']:g}, ref: {dep['reference']})")
        else:
            print(f"  ✓ Deposit  '{dep['deposit_name']}' purchased {dep['purchase_date']} (₹{dep['purchase_value']:g}, ref: {dep['reference']})")

        conn.commit()


# ═══════════════════════════════════════════════════════════════════════════════
# ASSET DISPOSAL PERMUTATIONS — exercises fn_dispose_asset with varied
# STCG/LTCG outcomes (gain/loss, short/long term), different modes, TDS
# ═══════════════════════════════════════════════════════════════════════════════
def seed_asset_disposals(cur, conn, society_id: int, admin_uid: int):
    for disp in ASSET_DISPOSALS:
        # Find the asset by name
        asset_row = _one(cur, "SELECT id FROM assets WHERE society_id=%s AND asset_name=%s",
                         (society_id, disp["asset_name"]))
        if not asset_row:
            print(f"  · Asset '{disp['asset_name']}' not found — skipped.")
            continue

        asset_id = asset_row["id"]

        # Check if already disposed
        if _one(cur, "SELECT 1 FROM assets WHERE id=%s AND disposed=TRUE", (asset_id,)):
            print(f"  · Asset '{disp['asset_name']}' already disposed — skipped.")
            continue

        # Check if disposal already seeded (by reference)
        if _one(cur, """SELECT 1 FROM transactions
            WHERE society_id=%s AND source_table='assets' AND source_id=%s
            AND acc_particulars LIKE 'Asset disposed%%'""",
                (society_id, asset_id)):
            print(f"  · Asset '{disp['asset_name']}' disposal already seeded — skipped.")
            continue

        _one(
            cur,
            """SELECT * FROM fn_dispose_asset(
                %s, %s, %s, %s, %s, %s, %s, %s
            )""",
            (asset_id, disp["sale_value"], disp.get("mode", "cash"),
             admin_uid, disp["sale_date"], disp.get("particulars"),
             disp.get("sale_acc_id"), disp.get("tds_amount", 0.00)),
        )
        conn.commit()
        print(f"  ✓ Asset    '{disp['asset_name']}' disposed {disp['sale_date']} (sale ₹{disp['sale_value']:g}, ref: {disp['reference']})")

    conn.commit()


# Receipt types rekeyed:
#   2311 -> 4210 (SocM)
#   212  -> 4120 (SellAs)
#   2318 -> 4230 (SocC)
#   2317 -> 4220 (SocF)
#   21111 -> 4112 (IntSav)
#   23192 -> 4242 (DiwaliT)
#   22   -> 4140 (DonInc)
RECEIPT_TYPES = [
    ("2026-04-01", 4210, "Apartment Maintenance - Annual Bulk Payment A-201", 120000.00,
     "owner2", "apartment", "neft", "NEFT20260401A201"),
    ("2026-04-02", 4210, "Apartment Maintenance - Annual Bulk Payment A-102", 120000.00,
     "owner4", "apartment", "neft", "NEFT20260402A102"),
    ("2026-04-08", 4120, "Old Furniture Sold (scrap dealer pickup)", 3500.00,
     None, "other", "imp", "IMPS0408SCRAP"),
    ("2026-04-22", 4230, "NOC / Ownership Transfer Fee - A-102", 1000.00,
     "owner4", "apartment", "cash", "NEFT0422NOC"),
    ("2026-05-03", 4220, "Late Maintenance Payment Fine - A-201", 500.00,
     "owner2", "apartment", "cash", "NEFT0503FINE"),
    ("2026-07-20", 4112, "Savings Bank Interest Credited (SBI)", 850.00,
     None, "other", "bank", "INT0720SBI"),
    ("2026-09-05", 4242, "Diwali Mela Stall Booking Fee", 4000.00,
     "vendor1", "vendor", "neft", "NEFT0905DIWALI"),
    ("2026-09-22", 4140, "Corporate Sponsorship Gift - Winter Fete", 2500.00,
     "vendor2", "vendor", "cheque", "000512"),
    ("2026-09-27", 4230, "Community Event Ticket Sales", 1200.00,
     None, "other", "upi", "UPI0214TICKET"),
    # More cash collected over the year, each within the cash limit, so Cash-in-Hand really moves (audit_bank_and_cash
    # tests its end-of-day balance after every cash day).
    ("2026-05-18", 4230, "Tenant Registration Fee - A-201", 2000.00,
     "owner2", "apartment", "cash", "RCPT0518TRF"),
    ("2026-06-25", 4220, "Late Maintenance Payment Fine - A-102", 750.00,
     "owner4", "apartment", "cash", "RCPT0625FINE"),
    ("2026-07-30", 4230, "Club House Booking Fee - A-102", 2400.00,
     "owner4", "apartment", "cash", "RCPT0730HALL"),
    ("2026-08-12", 4230, "Parking Sticker Fee - A-201", 1500.00,
     "owner2", "apartment", "cash", "RCPT0812PARK"),
]


def seed_receipts_and_salary(cur, conn, society_id: int, admin_uid: int,
                              security_user_id: int, apt1_id: int,
                              users: dict = None):
    users = users or {}

    def _linked(email_prefix):
        for email, info in users.items():
            if email.startswith(email_prefix + "@"):
                return info["linked_id"]
        return None

    entity_lookup = {
        "owner2":  _linked("owner2"),
        "owner4":  _linked("owner4"),
        "vendor1": _linked("vendor1"),
        "vendor2": _linked("vendor2"),
    }

    # acc_ids rekeyed: 2318 -> 4230 (SocC); 213 -> 4130 (PropInc)
    if not _one(cur, """SELECT 1 FROM receipts WHERE society_id=%s AND particulars=%s""",
                (society_id, "Community Hall Booking Fee")):
        cur.execute(
            "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (society_id, 4230, "Community Hall Booking Fee", 2000.00,
             apt1_id, "apartment", "cash", "2026-07-10", admin_uid, None, "NEFT0710HALL", None),
        )
        conn.commit()
        print("  ✓ Receipt (admin-created): Community Hall Booking Fee ₹2000")

    if not _one(cur, """SELECT 1 FROM receipts WHERE society_id=%s AND particulars=%s""",
                (society_id, "Visitor Parking Fee (gate collection)")):
        cur.execute(
            "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (society_id, 4130, "Visitor Parking Fee (gate collection)", 300.00,
             apt1_id, "other", "cash", "2026-07-16", security_user_id, None, "NEFT0716PARK", "R. Sharma"),
        )
        conn.commit()
        print("  ✓ Receipt (security, UNCONFIRMED/pending): Visitor Parking Fee ₹300")

    for date_, acc_id, particulars, amount, entity_key, role, mode, reference in RECEIPT_TYPES:
        if _one(cur, """SELECT 1 FROM receipts WHERE society_id=%s AND particulars=%s""",
                (society_id, particulars)):
            continue
        entity_id = entity_lookup.get(entity_key) if entity_key else None
        cheque_no = reference if mode == "cheque" else None
        trx_id = reference if mode != "cheque" else None
        cur.execute(
            "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (society_id, acc_id, particulars, amount,
             entity_id, role, mode, date_, admin_uid, cheque_no, trx_id, None),
        )
        conn.commit()
        print(f"  ✓ Receipt (admin-created, mode={mode}): {particulars} ₹{amount:g}")

    # Every receipt now starts 'pending' (separation of duties: the creator can never confirm their own receipt), so
    # the admin-created receipts above are confirmed here by a DIFFERENT person - the society's accountant. The
    # security-created Visitor Parking Fee deliberately stays pending (it is the "awaiting verification" example).
    verifier = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='accountant' AND id<>%s "
                         "ORDER BY id LIMIT 1", (society_id, admin_uid))
    if verifier:
        cur.execute("SELECT id FROM receipts WHERE society_id=%s AND status='pending' AND created_by=%s "
                    "ORDER BY id", (society_id, admin_uid))
        for row in cur.fetchall():
            cur.execute("SELECT * FROM fn_verify_receipt(%s,%s,NULL)", (row["id"], verifier["id"]))
            res = cur.fetchone() or {}
            if str(res.get("msg", "")).lower().startswith("error"):
                raise RuntimeError(f"seed: could not confirm receipt {row['id']}: {res.get('msg')}")
            # One transaction per receipt: the hash chain orders by confirmed_at (= NOW(), fixed within a
            # transaction), so receipts confirmed together would tie and chain to the wrong predecessor.
            conn.commit()
        print("  ✓ Admin-created receipts confirmed by the accountant (creator never confirms own receipt)")
    else:
        print("  ! No accountant login seeded; admin-created receipts stay pending")

    cur.execute("SELECT fn_auto_generate_payables(%s)", (society_id,))
    conn.commit()
    cur.execute("SELECT COUNT(*) AS c FROM payables WHERE society_id=%s AND status='pending'",
                (society_id,))
    pending_count = cur.fetchone()["c"]
    print(f"  ✓ Salary payables auto-generated — {pending_count} pending (not yet paid)")

    # Salary 235 -> 5150
    # Rs 12,000 is over the cash limit, so the advance is paid by bank transfer.
    if not _one(cur, """SELECT 1 FROM expenses WHERE society_id=%s AND particulars=%s""",
                (society_id, "Salary advance - Ramu Singh (paid, pending confirmation)")):
        _guard("salary advance - Ramu Singh", "2026-07-16", 12000.00, BANK_MODE)
        cur.execute(
            """INSERT INTO expenses
               (society_id, user_id, entity_id, role, expense_date, acc_id, particulars,
                amount, mode, status, tds_pct, tds_section, transaction_id, created_at)
               VALUES (%s,%s,%s,'security',%s,5150,%s,%s,%s,'pending',0,NULL,%s,NOW())""",
            (society_id, security_user_id, None, "2026-07-16",
             "Salary advance - Ramu Singh (paid, pending confirmation)", 12000.00,
             BANK_MODE, "NEFT0716SAL"),
        )
        conn.commit()
        print("  ✓ Expense (salary paid, status=pending, needs admin confirmation): ₹12000")


def _redate_receivable_accruals(cur, conn, society_id: int):
    """fn_post_receivable_accrual stamps every accrual with CURRENT_DATE, so on
    the day the seed runs they all land on one date (and past the cutoff when the
    seed is run after 1-Oct-2026). Re-date each accrual to the first day of the
    month it bills (receivables.period_month), capped at SEED_CUTOFF_DATE."""
    cur.execute(
        """UPDATE transactions t
              SET trx_date = LEAST(COALESCE(r.period_month, %(cut)s), %(cut)s)
             FROM receivables r
            WHERE t.society_id = %(sid)s AND t.source_table = 'receivables'
              AND t.source_id = r.id AND t.mode = 'journal'
              AND t.trx_date > %(cut)s""",
        {"cut": SEED_CUTOFF_DATE, "sid": society_id},
    )
    n = cur.rowcount
    conn.commit()
    if n:
        print(f"  ✓ {n} receivable-accrual postings re-dated to their billing month (<= {SEED_CUTOFF_DATE})")


def _redate_postings_since(cur, conn, society_id: int, trx_mark: int, rcp_mark: int):
    """Clamp transactions / receipts created after the given id watermarks (i.e.
    by the SQL call just made, which dates them CURRENT_DATE) to SEED_CUTOFF_DATE."""
    cur.execute(
        "UPDATE transactions SET trx_date = %s WHERE society_id = %s AND id > %s AND trx_date > %s",
        (SEED_CUTOFF_DATE, society_id, trx_mark, SEED_CUTOFF_DATE),
    )
    # The Pay Dues functions create the receipt BEFORE posting the legs (it is the
    # voucher's source document), so by now trg_receipts_source_guard has frozen
    # receipt_date. Demo data only: suspend that guard for this one backdating.
    cur.execute("ALTER TABLE receipts DISABLE TRIGGER trg_receipts_source_guard")
    try:
        cur.execute(
            "UPDATE receipts SET receipt_date = %s WHERE society_id = %s AND id > %s AND receipt_date > %s",
            (SEED_CUTOFF_DATE, society_id, rcp_mark, SEED_CUTOFF_DATE),
        )
    finally:
        cur.execute("ALTER TABLE receipts ENABLE TRIGGER trg_receipts_source_guard")
    conn.commit()


def seed_advance_credit_demo(cur, conn, society_id: int, apt2_id: int, admin_uid: int):
    cur.execute("SELECT fn_auto_generate_receivables(%s)", (society_id,))
    conn.commit()
    _redate_receivable_accruals(cur, conn, society_id)

    cur.execute(
        """SELECT COALESCE(SUM(amount - paid_amount),0) AS outstanding
           FROM receivables WHERE society_id=%s AND entity_id=%s AND role='apartment'
             AND status IN ('pending','partial')""",
        (society_id, apt2_id),
    )
    outstanding = cur.fetchone()["outstanding"] or 0

    if outstanding <= 0:
        print("  · No outstanding dues to demonstrate advance-credit overpayment — skipped.")
        return

    already_paid = _one(
        cur,
        """SELECT 1 FROM transactions WHERE society_id=%s AND source_table='receivables'
             AND entity_id=%s AND acc_particulars LIKE 'Advance overpayment%%'""",
        (society_id, apt2_id),
    )
    if already_paid:
        print("  · Advance-credit overpayment already seeded — skipped.")
        return

    overpay = money(D(outstanding) + 500)
    # Paid by UPI, not cash: the amount is far above CASH_LIMIT. The SQL function
    # dates its postings CURRENT_DATE, so they are re-dated right after the call.
    _guard("advance overpayment B-202", SEED_CUTOFF_DATE, overpay, "upi")
    trx_mark = _one(cur, "SELECT COALESCE(MAX(id),0) AS m FROM transactions")["m"]
    rcp_mark = _one(cur, "SELECT COALESCE(MAX(id),0) AS m FROM receipts")["m"]
    cur.execute(
        "SELECT * FROM fn_pay_apartment_dues_fifo(%s,%s,%s,%s,%s)",
        (apt2_id, overpay, "upi", admin_uid, "Advance overpayment - B-202"),
    )
    conn.commit()
    _redate_postings_since(cur, conn, society_id, trx_mark, rcp_mark)
    print(f"  ✓ Apartment B-202 overpaid by ₹500 (paid ₹{overpay} against ₹{outstanding} due) "
          f"— generates an advance-credit row via fn_apply_advance_credit")


def seed_polls(cur, conn, society_id: int, admin_uid: int, users: dict):
    for p in POLLS:
        row = _one(cur, "SELECT id, status FROM polls WHERE society_id=%s AND title=%s",
                   (society_id, p["title"]))
        if row:
            print(f"  · Poll '{p['title']}' already exists — skipped.")
            continue

        choices = p["choices"]
        choice_cols = {f"choice_{i+1}": c for i, c in enumerate(choices)}
        for i in range(len(choices), 5):
            choice_cols[f"choice_{i+1}"] = None

        if p["status"] == "active":
            ends_at = "NOW() + INTERVAL '30 days'"
        else:
            ends_at = "NOW() - INTERVAL '1 day'"

        row = _one(
            cur,
            f"""INSERT INTO polls
                (society_id, title, description, status, choice_count,
                 choice_1, choice_2, choice_3, choice_4, choice_5, ends_at)
                VALUES (%s,%s,%s,'active',%s,%s,%s,%s,%s,%s,{ends_at})
                RETURNING id""",
            (society_id, p["title"], p["description"], len(choices),
             choice_cols["choice_1"], choice_cols["choice_2"], choice_cols["choice_3"],
             choice_cols["choice_4"], choice_cols["choice_5"]),
        )
        conn.commit()
        poll_id = row["id"]
        print(f"  ✓ Poll     '{p['title']}' ({len(choices)} choices)")

        for email, choice in zip(p["voters"], p["vote_choices"]):
            voter = users.get(email)
            if not voter:
                continue
            cur.execute("SELECT * FROM fn_cast_vote(%s,%s,%s,%s::SMALLINT)", (poll_id, voter["user_id"], society_id, choice))
            conn.commit()
        print(f"    ↳ {len(p['voters'])} votes cast")

        if p["status"] != "active":
            cur.execute(
                "UPDATE polls SET status=%s, results_announced_at=NOW() WHERE id=%s",
                (p["status"], poll_id),
            )
            conn.commit()
            print(f"    ↳ status -> {p['status']}, results announced")


# ═════════════════════════════════════════════════════════════════════════════
# SEED DATA RULES — static check (before seeding) + DB audit (after seeding)
# ═════════════════════════════════════════════════════════════════════════════

# ═════════════════════════════════════════════════════════════════════════════
# TEST-MATRIX SEEDING — images, grievance officer, bank statements, receivable /
# deposit / expense permutations and deliberate error cases.
#
# Goal: every screen of the app has something to show, including its warnings.
# Everything goes through the same SQL functions the app uses; the only direct
# writes are the ones the seed already makes for demo data (re-dating postings
# that the SQL functions stamp CURRENT_DATE, and expense rows created pending).
# ═════════════════════════════════════════════════════════════════════════════
import shutil
import uuid as _uuid
from pathlib import Path

REPO_ROOT       = Path(__file__).resolve().parent.parent
DEMO_IMAGE_DIR  = REPO_ROOT / "demo_data" / "Sunrise"
ASSET_ROOT      = REPO_ROOT / "app" / "assets"          # served at /assets/<society_id>/<file>

# societies column -> (source file under demo_data/Sunrise, bare filename stored in the column)
SOCIETY_IMAGE_FILES = {
    "logo":             ("sunrise_logo.png",            "sunrise_logo.png"),
    "login_background": ("sunrise_bk.webp",             "sunrise_bk.webp"),
    "payment_qr":       ("sunrise_qr.png",              "sunrise_qr.png"),
    "secretary_sign":   ("signatures/secretary.png",    "secretary_signature.png"),
}
# office_code -> signature file (single seats); working members use committee_<n>.png in seat order
OFFICE_SIGNATURE_FILES = {
    "president":       "signatures/president.png",
    "vice_president":  "signatures/vice_president.png",
    "secretary":       "signatures/secretary.png",
    "joint_secretary": "signatures/joint_secretary.png",
    "treasurer":       "signatures/treasurer.png",
}


def _flat_user(users: dict, flat: str):
    """users[email] entry of the owner of `flat`."""
    for email, info in users.items():
        if info["cfg"].get("flat_number") == flat and info["cfg"].get("user_type", "owner") == "owner":
            return info
    raise KeyError(f"no seeded owner for flat {flat}")


def _bf_amount(acc_id: int) -> float:
    return float(BF_VALUES[acc_id])


def seed_images(cur, conn, society_id: int, users: dict):
    """Copy the demo images into app/assets/<society_id>/ and point the society and every office at them.

    Bare filenames only: get_image_url() turns 'x.png' into /assets/<society_id>/x.png, whereas a name containing
    '/' is treated as a path from /assets/ and would miss the society folder. Idempotent."""
    dest = ASSET_ROOT / str(society_id)
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0

    def put(src_rel: str, name: str):
        nonlocal copied
        src = DEMO_IMAGE_DIR / src_rel
        if not src.is_file():
            raise FileNotFoundError(f"seed image missing: {src}")
        shutil.copyfile(src, dest / name)
        copied += 1

    for col, (src_rel, name) in SOCIETY_IMAGE_FILES.items():
        put(src_rel, name)
        cur.execute(f"UPDATE societies SET {col} = %s WHERE id = %s", (name, society_id))

    member_no = 0
    cur.execute("""SELECT id, office_code, user_id FROM committee_offices
                    WHERE society_id=%s AND status='active' ORDER BY id""", (society_id,))
    by_uid = {info["user_id"]: info["cfg"] for info in users.values()}
    for row in cur.fetchall():
        if row["office_code"] == "working_committee_member":
            member_no += 1
            src_rel = f"signatures/committee_{member_no}.png"
            name = f"sig_committee_{member_no}.png"
        else:
            src_rel = OFFICE_SIGNATURE_FILES[row["office_code"]]
            name = f"sig_{row['office_code']}.png"
        put(src_rel, name)
        cfg = by_uid.get(row["user_id"], {})
        cur.execute("UPDATE committee_offices SET signature_image=%s, email=COALESCE(email,%s), phone=COALESCE(phone,%s) "
                    "WHERE id=%s", (name, cfg.get("email"), cfg.get("mobile"), row["id"]))
    conn.commit()
    print(f"  ✓ Images: {copied} file(s) copied to app/assets/{society_id}/ "
          f"(logo, background, payment QR, secretary + {member_no + len(OFFICE_SIGNATURE_FILES) - 1} office signatures)")


def seed_grievance_officer(cur, conn, society_id: int, users: dict):
    """Name the grievance officer (DPDP): shown on the login page and in every notice. A committee member, not the admin."""
    cfg = users[GRIEVANCE_OFFICER_EMAIL]["cfg"]
    cur.execute("""UPDATE societies SET grievance_officer_name=%s, grievance_officer_email=%s, grievance_officer_phone=%s
                    WHERE id=%s""", (cfg["name"], cfg["email"], cfg["mobile"], society_id))
    conn.commit()
    print(f"  ✓ Grievance officer: {cfg['name']} <{cfg['email']}> {cfg['mobile']}")


def _set_dates_since(cur, conn, society_id: int, trx_mark: int, rcp_mark: int, when=None):
    """Re-date what the SQL call just made (it stamps CURRENT_DATE). With `when`, the new postings land on that day;
    without it they are clamped to the cutoff. The receipt source guard is suspended for the one backdating."""
    day = when or SEED_CUTOFF_DATE
    cur.execute("UPDATE transactions SET trx_date=%s WHERE society_id=%s AND id>%s AND trx_date>%s",
                (day, society_id, trx_mark, day if when else SEED_CUTOFF_DATE))
    cur.execute("ALTER TABLE receipts DISABLE TRIGGER trg_receipts_source_guard")
    try:
        cur.execute("UPDATE receipts SET receipt_date=%s WHERE society_id=%s AND id>%s AND receipt_date>%s",
                    (day, society_id, rcp_mark, day if when else SEED_CUTOFF_DATE))
    finally:
        cur.execute("ALTER TABLE receipts ENABLE TRIGGER trg_receipts_source_guard")
    conn.commit()


def _marks(cur):
    return (_one(cur, "SELECT COALESCE(MAX(id),0) AS m FROM transactions")["m"],
            _one(cur, "SELECT COALESCE(MAX(id),0) AS m FROM receipts")["m"])


def _stamp_receipt_reference(cur, receipt_id: int, reference: str):
    cur.execute("ALTER TABLE receipts DISABLE TRIGGER trg_receipts_source_guard")
    try:
        cur.execute("UPDATE receipts SET transaction_id=%s WHERE id=%s", (reference, receipt_id))
    finally:
        cur.execute("ALTER TABLE receipts ENABLE TRIGGER trg_receipts_source_guard")


# ── Bank transfers between the two accounts ───────────────────────────────────────────────────────────────────
BANK_TRANSFERS = [
    # (date, from, to, amount, particulars, ref)
    (date(2026, 8, 1),  1311, 1312, 100_000.00, "Bank transfer SBI to ICICI - sinking fund parking", "TRF0801SBIICICI"),
    (date(2026, 9, 10), 1311, 1312,  25_000.00, "Bank transfer SBI to ICICI - event float",           "TRF0910SBIICICI"),
]


def seed_inter_bank_transfers(cur, conn, society_id: int, admin_uid: int):
    for when, src, dst, amount, particulars, ref in BANK_TRANSFERS:
        _guard(f"bank transfer {ref}", when, amount, BANK_MODE)
        if _one(cur, "SELECT 1 FROM transactions WHERE society_id=%s AND source_table='bank_transfer' "
                     "AND acc_particulars LIKE %s", (society_id, f"%[{ref}]")):
            continue
        trx_mark, rcp_mark = _marks(cur)
        cur.execute("SELECT fn_transfer_between_banks(%s,%s,%s,%s,%s,%s,%s)",
                    (society_id, src, dst, amount, particulars, admin_uid, ref))
        _set_dates_since(cur, conn, society_id, trx_mark, rcp_mark, when=when)
        print(f"  ✓ Transfer {when}: SBI -> ICICI ₹{amount:,.0f}")


# ── Petty cash and bank-paid expenses ─────────────────────────────────────────────────────────────────────────
# Saved through fn_save_expense (always pending: a creator never confirms their own entry) and confirmed by the
# accountant through fn_verify_expense - the same two steps the app performs. TDS is 0 here: these petty-cash and
# repair bills are below every TDS threshold, so no rate applies (the expenses.tds_pct column default is now 0).
EXPENSES = [
    # (date, acc_id, particulars, amount, mode, reference, confirm)
    (date(2026, 8, 3),  5119, "Housekeeping supplies (petty cash)",     1800.00, "cash", None,             True),
    (date(2026, 8, 18), 5103, "Stationery and printing (petty cash)",     950.00, "cash", None,             True),
    (date(2026, 9, 9),  5160, "Courier and phone recharge (petty cash)",  400.00, "cash", None,             True),
    (date(2026, 9, 26), 5119, "Garden maintenance labour (petty cash)", 2200.00, "cash", None,             True),
    (date(2026, 8, 15), 5107, "Lift AMC - quarterly instalment",       18000.00, "bank", "NEFT0815LIFTAMC", True),
    (date(2026, 9, 3),  5106, "Statutory audit fee - first instalment", 12000.00, "bank", "NEFT0903AUDIT",   True),
    (date(2026, 4, 14), 5119, "Cleaning consumables (petty cash)",        1200.00, "cash", None,             True),
    (date(2026, 6, 8),  5103, "Photocopy and notice printing (petty cash)", 650.00, "cash", None,           True),
    (date(2026, 7, 24), 5160, "Courier charges (petty cash)",              380.00, "cash", None,             True),
    # left pending on purpose: shows the "awaiting verification" state on the expense screens
    (date(2026, 9, 29), 5102, "Repair - clubhouse door lock (awaiting approval)", 1500.00, "cash", None,   False),
]


def seed_expense_permutations(cur, conn, society_id: int, admin_uid: int):
    verifier = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1", (society_id,))
    made = confirmed = 0
    for when, acc, particulars, amount, mode, ref, confirm in EXPENSES:
        _guard(f"expense '{particulars}'", when, amount, mode)
        if _one(cur, "SELECT 1 FROM expenses WHERE society_id=%s AND particulars=%s", (society_id, particulars)):
            continue
        row = _one(cur, "SELECT * FROM fn_save_expense(%s,%s,%s,%s,NULL,'other',%s,%s,%s,NULL,%s,NULL,0)",
                   (society_id, acc, particulars, amount, mode, when, admin_uid, ref))
        conn.commit()
        made += 1
        if confirm and verifier:
            cur.execute("SELECT fn_verify_expense(%s,%s,%s)", (row["expense_id"], verifier["id"], mode))
            conn.commit()
            confirmed += 1
    if made:
        print(f"  ✓ Expenses: {made} added ({confirmed} confirmed by the accountant, {made - confirmed} left pending); "
              f"petty cash each ≤ ₹{CASH_LIMIT:,.0f}")


# ── Receivable permutations ───────────────────────────────────────────────────────────────────────────────────
def seed_receivable_scenarios(cur, conn, society_id: int, users: dict):
    """Every state a bill or a payment can be in: partial, paid by reported payment, rejected, awaiting verification,
    disputed (open / upheld / dismissed), overdue with interest."""
    if _one(cur, "SELECT 1 FROM receivable_disputes WHERE society_id=%s LIMIT 1", (society_id,)):
        print("  · Receivable scenarios already seeded — skipped.")
        return
    acct = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1", (society_id,))["id"]
    admin = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='admin' ORDER BY id LIMIT 1", (society_id,))["id"]

    def first_bill(flat):
        return _one(cur, """SELECT r.id FROM receivables r JOIN apartments a ON a.id=r.entity_id
                             WHERE r.society_id=%s AND a.flat_number=%s AND r.role='apartment' AND r.status='pending'
                             ORDER BY r.period_month LIMIT 1""", (society_id, flat))["id"]

    # 1. partial payment in cash (A-101 pays 2,000 of a 3,600 bill)
    _guard("partial payment A-101", date(2026, 8, 5), 2000, "cash")
    t, r = _marks(cur)
    out = _one(cur, "SELECT * FROM fn_pay_apartment_dues_fifo(%s,%s,'cash',%s,%s)",
               (_flat_user(users, "A-101")["linked_id"], 2000, acct, "Part payment of maintenance - A-101"))
    conn.commit()
    _set_dates_since(cur, conn, society_id, t, r, when=date(2026, 8, 5))
    print("  ✓ Receivable: A-101 partial payment ₹2,000 cash (bill left 'partial')")

    # 2. self-reported UPI payment, confirmed by the accountant
    u = _flat_user(users, "A-102")
    rep = _one(cur, "SELECT * FROM fn_report_apartment_payment_fifo(%s,%s,'upi',%s,%s,%s)",
               (u["linked_id"], 3300, u["user_id"], "Maintenance paid via UPI - A-102", "UPI0812A102"))
    conn.commit()
    t, r = _marks(cur)
    cur.execute("SELECT fn_confirm_apartment_self_payment(%s,%s,'upi')", (rep["receipt_id"], acct))
    conn.commit()
    _set_dates_since(cur, conn, society_id, t, r, when=date(2026, 8, 12))
    cur.execute("ALTER TABLE receipts DISABLE TRIGGER trg_receipts_source_guard")
    cur.execute("UPDATE receipts SET receipt_date=%s WHERE id=%s", (date(2026, 8, 12), rep["receipt_id"]))
    cur.execute("ALTER TABLE receipts ENABLE TRIGGER trg_receipts_source_guard")
    conn.commit()
    print("  ✓ Receivable: A-102 self-reported UPI ₹3,300, confirmed by the accountant")

    # 3. self-reported payment the accountant rejects
    u = _flat_user(users, "A-103")
    t, r = _marks(cur)
    rep = _one(cur, "SELECT * FROM fn_report_apartment_payment_fifo(%s,%s,'upi',%s,%s,%s)",
               (u["linked_id"], 3750, u["user_id"], "Maintenance paid via UPI - A-103", "UPI0902A103"))
    cur.execute("SELECT fn_reject_apartment_self_payment('receipt',%s,%s,0)", (str(rep["receipt_id"]), acct))
    conn.commit()
    _set_dates_since(cur, conn, society_id, t, r, when=date(2026, 9, 2))
    print("  ✓ Receivable: A-103 reported payment REJECTED (no matching credit at the bank)")

    # 4. self-reported payment still awaiting verification
    u = _flat_user(users, "A-203")
    t, r = _marks(cur)
    _one(cur, "SELECT * FROM fn_report_apartment_payment_fifo(%s,%s,'upi',%s,%s,%s)",
         (u["linked_id"], 3900, u["user_id"], "Maintenance paid via UPI - A-203", "UPI0928A203"))
    conn.commit()
    _set_dates_since(cur, conn, society_id, t, r, when=date(2026, 9, 28))
    print("  ✓ Receivable: A-203 reported payment awaiting verification")

    # 5. disputes: open (B-101), upheld (A-201), dismissed (B-102)
    for flat, outcome in (("B-101", None), ("A-201", "upheld"), ("B-102", "dismissed")):
        rid = first_bill(flat)
        d = _one(cur, "SELECT fn_raise_receivable_dispute(%s,%s,%s,%s,%s) AS id",
                 (society_id, rid, admin, f"{flat}: bill contested - flat was locked and unoccupied that month", "MC-2026/09"))
        if outcome:
            t, r = _marks(cur)
            cur.execute("SELECT fn_decide_receivable_dispute(%s,%s,%s,%s,%s,%s)",
                        (society_id, d["id"], outcome, admin, f"Committee decision: {outcome}", "MC-2026/10"))
            conn.commit()
            _set_dates_since(cur, conn, society_id, t, r, when=date(2026, 9, 25))   # reversal legs
        conn.commit()
        print(f"  ✓ Receivable: {flat} bill dispute {outcome or 'OPEN (interest held)'}")

    # 6. overdue interest on everything still unpaid
    t, r = _marks(cur)
    cur.execute("SELECT fn_apply_receivable_interest(%s)", (society_id,))
    conn.commit()
    _set_dates_since(cur, conn, society_id, t, r)
    print("  ✓ Receivable: overdue interest applied")


# ── Error case set-up ─────────────────────────────────────────────────────────────────────────────────────────
def seed_error_case_arrears(cur, conn, society_id: int, users: dict):
    """Start billing the flat of one seated committee member from the beginning of the year, so by the time the
    receivables are generated it is in bye-law 7 arrears while still holding office (committee screen warning)."""
    apt = _flat_user(users, ERROR_CASE_ARREARS_FLAT)["linked_id"]
    cur.execute("UPDATE apartments SET apt_calc_start_date=%s WHERE id=%s", (SEED_FY_START, apt))
    conn.commit()
    print(f"  ✓ Error case: {ERROR_CASE_ARREARS_FLAT} billed from {SEED_FY_START} (will be in bye-law 7 arrears while in office)")


# ── Bank statements ───────────────────────────────────────────────────────────────────────────────────────────
BANK_ONLY_LINES = {
    # acc_id: [(date, description, debit, credit, reference)] - on the statement, not in the books
    1311: [(date(2026, 6, 30), "SMS alert charges Q1",                  23.60,  None,    "CHG0630SMS"),
           (date(2026, 8, 22), "Cheque book issue charges",            118.00,  None,    "CHG0822CHQBK"),
           (date(2026, 9, 30), "Interest credited for the quarter",      None, 1125.40,  "INT0930Q2")],
    1312: [(date(2026, 9, 30), "Interest credited for the quarter",      None,  312.50,  "INT0930Q2"),
           (date(2026, 9, 30), "Account maintenance charges",           59.00,  None,    "CHG0930AMC")],
}
STATEMENT_ACCOUNTS = ((1311, "SBI"), (1312, "ICICI"))


def seed_bank_statements(cur, conn, society_id: int, admin_uid: int):
    """Statement lines for SBI and ICICI, built from the ledger so they tie to the books, with every reconciliation
    state: exact match, manual match, left for review (no reference), amount mismatch, cheque in transit (in the books,
    not yet on the statement) and bank-only charges and interest.

    transactions.bank_reconciled is deliberately NOT touched: fn_balance_sheet_fy and the cashbook count only legs with
    bank_reconciled = TRUE, because FALSE marks bank-statement-only postings that are still outside the books. Setting it
    FALSE on one leg of an ordinary entry removes that leg from the balance sheet and unbalances it. Reconciliation state
    lives in bank_statement_lines.reconciled and receipts/expenses.reconciled_at instead."""
    if _one(cur, "SELECT 1 FROM bank_statement_lines WHERE society_id=%s AND NOT COALESCE(onboarding_history,FALSE) LIMIT 1",
            (society_id,)):
        print("  · Bank statements already seeded — skipped.")
        return
    accountant = _one(cur, "SELECT id FROM users WHERE society_id=%s AND role='accountant' ORDER BY id LIMIT 1",
                      (society_id,))["id"]
    stats = {"exact": 0, "manual": 0, "review": 0, "mismatch": 0, "transit": 0, "bank_only": 0, "internal": 0}
    cur.execute("ALTER TABLE receipts DISABLE TRIGGER trg_receipts_source_guard")
    try:
        for acc_id, label in STATEMENT_ACCOUNTS:
            batch = str(_uuid.uuid4())
            cur.execute("""SELECT t.id, t.trx_date, t.entry_side, t.amount, t.source_table, t.source_id, t.acc_particulars,
                                  rc.transaction_id AS r_ref, rc.cheque_no AS r_chq, rc.particulars AS r_part,
                                  ex.transaction_id AS e_ref, ex.cheque_no AS e_chq
                             FROM transactions t
                             LEFT JOIN receipts rc ON t.source_table='receipts' AND rc.id=t.source_id
                             LEFT JOIN expenses ex ON t.source_table='expenses' AND ex.id=t.source_id
                            WHERE t.society_id=%s AND t.acc_id=%s AND t.trx_date >= %s AND NOT COALESCE(t.is_reversal,FALSE)
                            ORDER BY t.trx_date, t.id""", (society_id, acc_id, SEED_FY_START))
            events = []     # (date, sort, description, debit, credit, ref, link) link = (kind, id, confidence, leg_id) | None
            for t in cur.fetchall():
                money_in = t["entry_side"] == "Dr"          # Dr on a bank account = money in
                amt = float(t["amount"])
                ref = t["r_ref"] or t["r_chq"] or t["e_ref"] or t["e_chq"]
                desc = (t["acc_particulars"] or "")[:120]
                when = t["trx_date"]
                kind = {"receipts": "receipt", "expenses": "expense"}.get(t["source_table"])
                link = None
                if kind and ref:
                    link = (kind, t["source_id"], "exact", t["id"])
                elif kind:
                    ref = f"BNK{when:%m%d}{t['id']}"          # the bank's own reference; the books hold none -> review
                if t["source_table"] in ("deposits", "assets", "bank_transfer"):
                    stats["internal"] += 1
                    link = ("internal", None, None, t["id"])
                    ref = ref or f"{t['source_table'][:3].upper()}{when:%m%d}{t['id']}"
                part = t["r_part"] or ""
                if t["r_chq"] == "000512":                    # cheque deposited, not yet cleared: in the books only
                    stats["transit"] += 1       # not on the statement, so no line and no match; the books stay as posted
                    continue
                if part.startswith("Community Event Ticket Sales"):   # gateway deducted its fee: amounts differ
                    amt -= 24.00
                    link = None
                    stats["mismatch"] += 1
                if part.startswith("Diwali Mela Stall"):              # credited 3 days late, still an exact match
                    when = when + timedelta(days=3)
                if part.startswith("Old Furniture Sold") and link:     # matched by hand
                    link = (link[0], link[1], "manual", link[3])
                events.append((when, len(events), desc, None if money_in else amt, amt if money_in else None, ref, link))
            for (d, desc, deb, cred, ref) in BANK_ONLY_LINES.get(acc_id, []):
                events.append((d, 10_000 + len(events), desc, deb, cred, ref, ("bank_only", None, None, None)))
                stats["bank_only"] += 1
            events.sort(key=lambda e: (e[0], e[1]))
            bal = _bf_amount(acc_id)
            for (d, _s, desc, deb, cred, ref, link) in events:
                bal += (cred or 0) - (deb or 0)
                if bal < 0:
                    raise RuntimeError(f"seed: {label} statement balance would go negative ({bal:,.2f}) on {d}")
                line = _one(cur, """INSERT INTO bank_statement_lines
                                      (society_id,txn_date,description,debit,credit,reference_no,balance,batch_id,
                                       bank_acc_id,uploaded_by)
                                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                            (society_id, d, desc, deb, cred, ref, round(bal, 2), batch, acc_id, admin_uid))
                kind, mid, conf, leg = link if link else (None, None, None, None)
                if kind in ("receipt", "expense"):
                    cur.execute("""UPDATE bank_statement_lines SET matched_entity=%s, matched_id=%s, match_confidence=%s,
                                          reconciled=TRUE WHERE id=%s""", (kind, mid, conf, line["id"]))
                    tbl = "receipts" if kind == "receipt" else "expenses"
                    cur.execute(f"UPDATE {tbl} SET reconciled_at=NOW(), reconciled_by=%s, bank_statement_line_id=%s "
                                f"WHERE id=%s", (accountant, line["id"], mid))
                    cur.execute("UPDATE transactions SET bank_line_id=%s, bank_reconciled=TRUE WHERE id=%s", (line["id"], leg))
                    stats["exact" if conf == "exact" else "manual"] += 1
                elif kind == "internal":
                    cur.execute("UPDATE bank_statement_lines SET reconciled=TRUE WHERE id=%s", (line["id"],))
                    cur.execute("UPDATE transactions SET bank_line_id=%s, bank_reconciled=TRUE WHERE id=%s", (line["id"], leg))
                elif kind is None:
                    stats["review"] += 1                       # unmatched (no reference / amount differs): needs a human
    finally:
        cur.execute("ALTER TABLE receipts ENABLE TRIGGER trg_receipts_source_guard")
    conn.commit()
    print(f"  ✓ Bank statements: SBI + ICICI lines built from the ledger — {stats['exact']} exact, {stats['manual']} manual, "
          f"{stats['internal']} deposits/assets/transfers, {stats['review']} to review (incl. {stats['mismatch']} amount mismatch), "
          f"{stats['transit']} cheque in transit, {stats['bank_only']} bank-only charge/interest lines")


def audit_bank_and_cash(cur, society_id: int) -> bool:
    """Cash-in-Hand AND both bank accounts must stay positive, and each statement must add up internally.

    Cash-in-Hand has no ledger rows, so it is measured the way the app measures it: fn_cih_balance_asof() at the end of
    every day that has a cash leg. It must never be negative and must close inside the petty-cash limit."""
    ok = True
    days = _one(cur, """SELECT COUNT(*) AS n, MIN(fn_cih_balance_asof(%(s)s, d)) AS lowest
                          FROM (SELECT DISTINCT trx_date AS d FROM transactions
                                 WHERE society_id=%(s)s AND mode='cash' AND trx_date >= %(f)s) x""",
                {"s": society_id, "f": SEED_FY_START})
    closing = float(_one(cur, "SELECT fn_cih_balance_asof(%s, %s) AS b", (society_id, SEED_CUTOFF_DATE))["b"])
    lowest = float(days["lowest"]) if days["lowest"] is not None else closing
    limit = _one(cur, "SELECT limit_amount FROM fn_petty_cash_check(%s, %s)", (society_id, SEED_CUTOFF_DATE))
    limit = float(limit["limit_amount"]) if limit and limit["limit_amount"] is not None else None
    if lowest < 0 or closing <= 0:
        ok = False
        # Say which: a day on which cash is negative, or a year that closes with nothing in hand.
        what = "Cash-in-Hand is negative on at least one day" if lowest < 0 else "Cash-in-Hand closes at or below zero"
        print(f"  ⚠  {what}: dips to ₹{lowest:,.2f}, closes ₹{closing:,.2f} — must stay positive")
    else:
        print(f"  ✓ Cash-in-Hand never negative on any day: {days['n']} cash day(s), lowest ₹{lowest:,.2f}, closing ₹{closing:,.2f}"
              + (f" (petty-cash limit ₹{limit:,.0f})" if limit is not None else ""))
        if limit is not None and closing > limit:
            # Expected, and deliberate for testing: the app has no cash-deposit / cash-withdrawal entry (an all-cash
            # voucher must cite a receipt, expense, receivable, payable or loan), so cash can never be banked and the
            # opening ₹300,000 stays above the UP AOA petty-cash limit. The admin dashboard shows the breach.
            print(f"  ⚠  Expected error case: Cash-in-Hand ₹{closing:,.2f} is above the ₹{limit:,.0f} petty-cash limit "
                  f"(shown as a breach in the app)")
    for acc_id, label in STATEMENT_ACCOUNTS:
        led = _one(cur, """SELECT %(open)s::numeric + COALESCE(SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END),0) AS closing
                             FROM transactions WHERE society_id=%(s)s AND acc_id=%(a)s AND trx_date >= %(f)s
                              AND NOT COALESCE(is_reversal,FALSE)""",
                   {"open": _bf_amount(acc_id), "s": society_id, "a": acc_id, "f": SEED_FY_START})
        run = _one(cur, """WITH l AS (SELECT %(open)s::numeric + SUM(CASE WHEN entry_side='Dr' THEN amount ELSE -amount END)
                                             OVER (ORDER BY trx_date, id) AS bal
                                      FROM transactions WHERE society_id=%(s)s AND acc_id=%(a)s AND trx_date >= %(f)s
                                       AND NOT COALESCE(is_reversal,FALSE))
                           SELECT COALESCE(MIN(bal), %(open)s) AS lowest FROM l""",
                   {"open": _bf_amount(acc_id), "s": society_id, "a": acc_id, "f": SEED_FY_START})
        if float(run["lowest"]) < 0 or float(led["closing"]) < 0:
            ok = False
            print(f"  ⚠  {label}: ledger balance dips to ₹{float(run['lowest']):,.2f} (closing ₹{float(led['closing']):,.2f})")
        else:
            print(f"  ✓ {label}: books never below ₹{float(run['lowest']):,.2f}, closing ₹{float(led['closing']):,.2f}")
        st = _one(cur, """SELECT COUNT(*) AS n, COALESCE(MIN(balance),0) AS lowest,
                                  COALESCE(SUM(COALESCE(credit,0)-COALESCE(debit,0)),0) AS net,
                                  (SELECT balance FROM bank_statement_lines WHERE society_id=%(s)s AND bank_acc_id=%(a)s
                                    ORDER BY txn_date DESC, id DESC LIMIT 1) AS last_bal
                             FROM bank_statement_lines WHERE society_id=%(s)s AND bank_acc_id=%(a)s""",
                   {"s": society_id, "a": acc_id})
        if not st["n"]:
            ok = False
            print(f"  ⚠  {label}: no bank statement lines")
            continue
        expect = round(_bf_amount(acc_id) + float(st["net"]), 2)
        if float(st["lowest"]) < 0 or abs(float(st["last_bal"]) - expect) > 0.005:
            ok = False
            print(f"  ⚠  {label} statement: lowest ₹{float(st['lowest']):,.2f}, closing ₹{float(st['last_bal']):,.2f}, "
                  f"opening+lines ₹{expect:,.2f}")
        else:
            diff = float(st["last_bal"]) - float(led["closing"])
            print(f"  ✓ {label} statement: {st['n']} lines, closing ₹{float(st['last_bal']):,.2f} "
                  f"(differs from the books by ₹{diff:,.2f} = the reconciling items shown in the app)")
    return ok


def _validate_users():
    """Fail fast on a malformed USERS list: unknown roles, duplicate logins or flats, short passwords, and a
    Managing Committee that is not exactly one President, one Secretary and COMMITTEE_SIZE members."""
    try:
        from app.security.roles import PERSISTED_ROLES
    except Exception:  # the roles module is the source of truth; fall back to the schema's list if it cannot load
        PERSISTED_ROLES = ("admin", "apartment", "vendor", "security", "accountant", "supervisor", "staff", "auditor")
    emails = [u["email"].lower() for u in USERS]
    dup = {e for e in emails if emails.count(e) > 1}
    if dup:
        raise ValueError(f"duplicate seed logins: {sorted(dup)}")
    bad = [u["email"] for u in USERS if u["role"] not in PERSISTED_ROLES]
    if bad:
        raise ValueError(f"seed users with a role the schema does not allow: {bad}")
    short = [u["email"] for u in USERS if len(u["password"]) < 8]
    if short:
        raise ValueError(f"seed passwords shorter than the 8-character minimum: {short}")
    flats = [u["flat_number"] for u in USERS if u["role"] == "apartment" and u.get("user_type", "owner") == "owner"]
    if len(flats) != len(set(flats)):
        raise ValueError("two seed owners share a flat number")
    offices = [u["office"] for u in USERS if u.get("office")]
    for code in SINGLE_SEAT_OFFICES:
        if offices.count(code) > 1:
            raise ValueError(f"single-seat office '{code}' is given to more than one user")
    if any(offices.count(code) != 1 for code in SINGLE_SEAT_OFFICES) \
            or offices.count("working_committee_member") != COMMITTEE_SIZE:
        raise ValueError(f"the Managing Committee must be 1 President, 1 Vice-President, 1 Secretary, 1 Joint Secretary, "
                         f"1 Treasurer and {COMMITTEE_SIZE} members; got "
                         + "/".join(str(offices.count(c)) for c in SINGLE_SEAT_OFFICES)
                         + f"/{offices.count('working_committee_member')}")
    for u in USERS:
        if u.get("office") and u["role"] != "apartment":
            raise ValueError(f"{u['email']}: an office-bearer must be an apartment owner (the flat holds the office)")
    missing = [r for r in ("accountant", "auditor") if r not in {u["role"] for u in USERS}]
    if missing:
        raise ValueError(f"seed has no {missing} login")


def _validate_seed_constants():
    """Fail fast, before touching the DB, if an edit to the seed data above
    breaks the financial-year window, the date cutoff or the cash limit.

    opening=True items (pre-FY acquisitions) are exempt from the FY-start floor
    but not from the cutoff or the cash limit."""
    for a in SIMPLE_ASSETS:
        _guard(f"asset '{a['asset_name']}'", a["purchase_date"], a["purchase_value"], BANK_MODE)
    for i in INSTRUMENT_PURCHASES:
        _guard(f"instrument '{i['asset_name']}'", i["purchase_date"], i["purchase_value"], BANK_MODE)
    _guard("depreciation journal", YEAR_END_DATE, 0, BANK_MODE)
    fd = FULLY_DEPRECIATED_ASSET
    _guard(f"opening asset '{fd['asset_name']}'", fd["purchase_date"], 0, BANK_MODE,
           opening=fd.get("opening", False))
    for d in DEPOSIT_PURCHASES:
        m = d.get("mode", DEPOSIT_MODE)
        _guard(f"deposit purchase '{d['deposit_name']}'", d["purchase_date"], d["purchase_value"], m,
               opening=d.get("opening", False))
        if d.get("disposed"):
            _guard(f"deposit sale '{d['deposit_name']}'", d["sale_date"], d["sale_value"], m)
    for x in ASSET_DISPOSALS:
        _guard(f"asset disposal '{x['asset_name']}'", x["sale_date"], x["sale_value"], x.get("mode", "cash"))
    for (dt, _acc, particulars, amount, _ent, _role, mode, _ref) in RECEIPT_TYPES:
        _guard(f"receipt '{particulars}'", dt, amount, mode)
    for e in EVENTS:
        _guard(f"event '{e['title']}'", e["date"], 0, BANK_MODE)
    for d in SECURITY_ROSTER_DATES:
        _guard(f"security roster shift {d}", d, 0, BANK_MODE)
    # Charge-basis effective dates open this year's billing, so they may not
    # predate the year they bill.
    _guard("default charge basis", SOCIETY["calc_start_date"], 0, BANK_MODE)
    _guard("B-202 charge basis", B202_CHARGE_START, 0, BANK_MODE)
    _validate_users()
    for email, u in ((u["email"], u) for u in USERS):
        if u.get("apt_calc_start_date"):
            _guard(f"charge basis start for {email}", u["apt_calc_start_date"], 0, BANK_MODE)
    # The two ad-hoc receipts and the salary advance are written inline in
    # seed_receipts_and_salary rather than through the tables above.
    _guard("receipt 'Community Hall Booking Fee'", "2026-07-10", 2000.00, "cash")
    _guard("receipt 'Visitor Parking Fee (gate collection)'", "2026-07-16", 300.00, "cash")
    _guard("salary advance - Ramu Singh", "2026-07-16", 12000.00, BANK_MODE)


def audit_seed_invariants(cur, society_id: int) -> bool:
    """Re-check the seed rules against what is actually in the database (not
    just the constants) and print a report. Returns True when all hold."""
    ok = True
    cut = SEED_CUTOFF_DATE
    fy_start = SEED_FY_START

    late = _one(cur, """
        SELECT (SELECT COUNT(*) FROM transactions WHERE society_id=%(s)s AND trx_date    > %(c)s)
             + (SELECT COUNT(*) FROM receipts     WHERE society_id=%(s)s AND receipt_date > %(c)s)
             + (SELECT COUNT(*) FROM expenses     WHERE society_id=%(s)s AND expense_date > %(c)s)
             + (SELECT COUNT(*) FROM assets       WHERE society_id=%(s)s AND (purchase_date > %(c)s OR disposed_at > %(c)s))
             + (SELECT COUNT(*) FROM deposits     WHERE society_id=%(s)s AND (purchase_date > %(c)s OR sale_date   > %(c)s))
               AS n,
               (SELECT MAX(trx_date) FROM transactions WHERE society_id=%(s)s) AS last_trx
    """, {"s": society_id, "c": cut})
    if late["n"]:
        ok = False
        print(f"  ⚠  {late['n']} row(s) dated after {cut} — database holds data from an older seed; "
              f"run reset_database.py and re-seed.")
    else:
        print(f"  ✓ Dates: every transaction is on/before {cut} (latest: {late['last_trx']})")

    # One financial year only. Money movement must sit inside FY 2026-27.
    # The one documented exception is an OPENING-BALANCE acquisition: a deposit
    # bought before the FY opened still posts its own Dr/Cr legs and expense row
    # at the purchase date, because that date is the cost basis the later
    # disposal measures its holding period against. Those legs are counted and
    # reported separately rather than silently ignored; anything else dated
    # before the FY start fails the seed.
    early = _one(cur, """
        WITH opening_deposits AS (
            SELECT d.id
              FROM deposits d
             WHERE d.society_id = %(s)s AND d.purchase_date < %(f)s
        ),
        early_movement (kind, is_opening) AS (
            -- fn_buy_deposit posts both journal legs against source_table='deposits'
            SELECT 'transaction', EXISTS (SELECT 1 FROM opening_deposits o WHERE o.id = t.source_id)
              FROM transactions t
             WHERE t.society_id = %(s)s AND t.trx_date < %(f)s AND t.source_table = 'deposits'
            UNION ALL
            SELECT 'transaction', FALSE
              FROM transactions t
             WHERE t.society_id = %(s)s AND t.trx_date < %(f)s
               AND (t.source_table IS NULL OR t.source_table NOT IN ('deposits', 'bank_statement_lines'))   -- history journals are declared, not stray
            UNION ALL
            -- the matching expenses row links to its deposit via entity_id
            SELECT 'expense', EXISTS (SELECT 1 FROM opening_deposits o WHERE o.id = e.entity_id)
              FROM expenses e
             WHERE e.society_id = %(s)s AND e.expense_date < %(f)s AND e.role = 'deposits'
            UNION ALL
            SELECT 'expense', FALSE
              FROM expenses e
             WHERE e.society_id = %(s)s AND e.expense_date < %(f)s
               AND (e.role IS NULL OR e.role <> 'deposits')
            UNION ALL
            SELECT 'receipt', FALSE
              FROM receipts r
             WHERE r.society_id = %(s)s AND r.receipt_date < %(f)s
            UNION ALL
            SELECT 'asset disposal', FALSE
              FROM assets a
             WHERE a.society_id = %(s)s AND a.disposed_at IS NOT NULL AND a.disposed_at < %(f)s
            UNION ALL
            SELECT 'deposit disposal', FALSE
              FROM deposits d
             WHERE d.society_id = %(s)s AND d.sale_date IS NOT NULL AND d.sale_date < %(f)s
        )
        SELECT COUNT(*) FILTER (WHERE NOT is_opening) AS unexpected,
               COUNT(*) FILTER (WHERE is_opening)     AS opening_rows,
               (SELECT MIN(trx_date) FROM transactions WHERE society_id = %(s)s) AS first_trx
          FROM early_movement
    """, {"s": society_id, "f": fy_start})
    if early["unexpected"]:
        ok = False
        print(f"  ⚠  {early['unexpected']} money-movement row(s) dated before {fy_start} — the seed "
              f"must cover one financial year only; run reset_database.py and re-seed.")
    else:
        opening_note = (f" ({early['opening_rows']} opening-balance leg(s) excluded)"
                        if early["opening_rows"] else "")
        print(f"  ✓ Financial year: all FY activity within {fy_start} onwards "
              f"(earliest: {early['first_trx']}){opening_note}")

    big = _one(cur, """
        SELECT (SELECT COUNT(*) FROM transactions WHERE society_id=%(s)s AND mode='cash' AND amount > %(l)s)
             + (SELECT COUNT(*) FROM receipts     WHERE society_id=%(s)s AND mode='cash' AND amount > %(l)s)
             + (SELECT COUNT(*) FROM expenses     WHERE society_id=%(s)s AND mode='cash' AND amount > %(l)s) AS n
    """, {"s": society_id, "l": CASH_LIMIT})
    if big["n"]:
        ok = False
        print(f"  ⚠  {big['n']} cash-mode row(s) above Rs {CASH_LIMIT:,.0f}")
    else:
        print(f"  ✓ Cash: no cash transaction above Rs {CASH_LIMIT:,.0f}")

    # Same formula as fn_cih_balance_asof: opening (BF) + cash-mode Cr - Dr, in date order.
    cih = _one(cur, """
        WITH bf AS (
            SELECT COALESCE(SUM(CASE WHEN b.drcr_bf='Dr' THEN b.bf_amount ELSE -b.bf_amount END), 0) AS v
              FROM brought_forward b JOIN accounts a ON a.id = b.acc_id AND a.society_id = b.society_id
             WHERE a.society_id = %(s)s AND a.tab_name = 'CiH' AND b.financial_year = %(fy)s),
        run AS (
            SELECT (SELECT v FROM bf) + SUM(CASE WHEN t.entry_side='Cr' THEN t.amount
                                                 WHEN t.entry_side='Dr' THEN -t.amount ELSE 0 END)
                       OVER (ORDER BY t.trx_date, t.id) AS bal
              FROM transactions t
             WHERE t.society_id = %(s)s AND t.status = 'paid' AND t.mode = 'cash'
               AND t.trx_date >= make_date(%(fy)s, 4, 1))
        SELECT (SELECT v FROM bf) AS opening,
               COALESCE((SELECT MIN(bal) FROM run), (SELECT v FROM bf)) AS lowest
    """, {"s": society_id, "fy": BF_FY})
    if float(cih["lowest"]) < 0:
        ok = False
        print(f"  ⚠  Cash-in-Hand running balance dips to Rs {float(cih['lowest']):,.2f}")
    else:
        print(f"  ✓ Cash-in-Hand: opening Rs {float(cih['opening']):,.2f}, "
              f"running balance never below Rs {float(cih['lowest']):,.2f}")
    # Cash in hand must never be negative on ANY day of the year. The check above walks the ledger legs in posting
    # order; this one asks the question the app asks: the dashboard's "Cash in Hand" tile shows
    # fn_cih_balance_asof(society, CURRENT_DATE), so evaluate that very function for every calendar day from the FY
    # start to the later of the cutoff and today (nothing posts after the cutoff, so today's tile is covered too).
    daily = _one(cur, """
        WITH days AS (
            SELECT d::date AS d, COALESCE(fn_cih_balance_asof(%(s)s, d::date), 0) AS b
              FROM generate_series(%(f)s::date, GREATEST(%(c)s::date, CURRENT_DATE), interval '1 day') d)
        SELECT MIN(b) AS lowest,
               COUNT(*) FILTER (WHERE b < 0) AS negative_days,
               MIN(d) FILTER (WHERE b < 0) AS first_negative,
               (SELECT d FROM days ORDER BY b, d LIMIT 1) AS lowest_on
          FROM days
    """, {"s": society_id, "f": fy_start, "c": cut})
    if daily["negative_days"]:
        ok = False
        print(f"  ⚠  Cash-in-Hand is negative on {daily['negative_days']} day(s) (first {daily['first_negative']}, "
              f"lowest Rs {float(daily['lowest']):,.2f} on {daily['lowest_on']}) — raise the opening cash, "
              f"move the spending to a bank mode, or add cash receipts before it")
    else:
        print(f"  ✓ Cash-in-Hand never negative on any day {fy_start} to today "
              f"(lowest Rs {float(daily['lowest']):,.2f} on {daily['lowest_on']})")
    if not audit_bank_and_cash(cur, society_id):
        ok = False
    if not audit_office_bearers(cur, society_id):
        ok = False
    return ok


# ═════════════════════════════════════════════════════════════════════════════
# MAIN SEED ENTRYPOINT
# ═════════════════════════════════════════════════════════════════════════════

def _grant_role(cur, user_id: int, role_code: str, society_id: int, granted_by: int) -> bool:
    """Give `user_id` the society role `role_code` unless they already hold it actively. True if a row was added."""
    rd = _one(cur, "SELECT id FROM role_definitions WHERE code=%s AND scope='society'", (role_code,))
    if not rd:
        raise RuntimeError(f"role_definitions has no society role '{role_code}' - is estatehub.sql current?")
    cur.execute(
        """INSERT INTO user_role_assignments (user_id, role_definition_id, society_id, source, status, granted_by)
           SELECT %(u)s, %(r)s, %(s)s, 'aoa', 'active', %(g)s
            WHERE NOT EXISTS (SELECT 1 FROM user_role_assignments x
                               WHERE x.user_id = %(u)s AND x.role_definition_id = %(r)s AND x.society_id = %(s)s
                                 AND x.status = 'active' AND (x.effective_to IS NULL OR x.effective_to > NOW()))
           ON CONFLICT (user_id, role_definition_id, society_id, entity_link, effective_from) DO NOTHING""",
        {"u": user_id, "r": rd["id"], "s": society_id, "g": granted_by})
    return cur.rowcount > 0


def seed_office_bearers(cur, conn, society_id: int, users: dict, admin_uid: int):
    """Seat the Managing Committee and give every office-bearer / accountant their RBAC role.

    The office is recorded through fn_appoint_office_bearer, so the database applies bye-law 7 (a flat in arrears
    cannot hold office) and the one-holder-per-seat rule. Idempotent: an office already held is left alone.
    """
    seated = granted = 0
    for email, info in users.items():
        cfg = info["cfg"]
        office, rbac = cfg.get("office"), cfg.get("rbac_role")
        if office:
            if office in SINGLE_SEAT_OFFICES:
                held = _one(cur, "SELECT 1 FROM committee_offices WHERE society_id=%s AND office_code=%s "
                                 "AND status='active'", (society_id, office))
            else:
                held = _one(cur, "SELECT 1 FROM committee_offices WHERE society_id=%s AND apartment_id=%s "
                                 "AND office_code=%s AND status='active'", (society_id, info["linked_id"], office))
            if not held:
                cur.execute("SELECT fn_appoint_office_bearer(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (society_id, info["linked_id"], office, cfg["name"], info["user_id"], OFFICE_TERM_START,
                             None, OFFICE_RESOLUTION_REF, None, admin_uid))
                seated += 1
        if rbac and _grant_role(cur, info["user_id"], rbac, society_id, admin_uid):
            granted += 1
    conn.commit()
    if seated or granted:
        print(f"  ✓ Managing Committee: {seated} office(s) seated, {granted} role assignment(s) granted")
    else:
        print("  ✓ Managing Committee already seated — skipped.")


def audit_office_bearers(cur, society_id: int) -> bool:
    """The committee in the database is the committee USERS describes, in good standing, with working logins."""
    ok = True
    rows = _one(cur, """
        SELECT COUNT(*) FILTER (WHERE office_code = 'president')                 AS pres,
               COUNT(*) FILTER (WHERE office_code = 'vice_president')            AS vp,
               COUNT(*) FILTER (WHERE office_code = 'secretary')                 AS sec,
               COUNT(*) FILTER (WHERE office_code = 'joint_secretary')           AS js,
               COUNT(*) FILTER (WHERE office_code = 'treasurer')                 AS tr,
               COUNT(*) FILTER (WHERE office_code = 'working_committee_member')  AS wc,
               COUNT(*) FILTER (WHERE user_id IS NULL)                           AS no_login,
               COUNT(*) FILTER (WHERE signature_image IS NULL)                   AS no_sign
          FROM committee_offices WHERE society_id = %s AND status = 'active'""", (society_id,))
    got = (rows["pres"], rows["vp"], rows["sec"], rows["js"], rows["tr"], rows["wc"])
    if got != (1, 1, 1, 1, 1, COMMITTEE_SIZE) or rows["no_login"]:
        ok = False
        print(f"  ⚠  Committee is {got} (president/vp/secretary/joint-secretary/treasurer/members), "
              f"{rows['no_login']} without a login; expected (1, 1, 1, 1, 1, {COMMITTEE_SIZE})")
    else:
        print(f"  ✓ Committee: President, Vice-President, Secretary, Joint Secretary, Treasurer and "
              f"{COMMITTEE_SIZE} members, each with a login")
    if rows["no_sign"]:
        ok = False
        print(f"  ⚠  {rows['no_sign']} office(s) have no signature image (run seed_images)")
    else:
        print("  ✓ Committee: every office has a signature image")
    bad = _one(cur, "SELECT COUNT(*) AS n, array_agg(flat_number) AS flats FROM fn_committee_current(%s) "
                    "WHERE ineligible_stand", (society_id,))
    flagged = sorted(f for f in (bad["flats"] or []) if f)
    if flagged != sorted(EXPECTED_BYELAW7_FLATS):
        ok = False
        print(f"  ⚠  bye-law 7 arrears on {flagged}; expected exactly {sorted(EXPECTED_BYELAW7_FLATS)}")
    elif flagged:
        print(f"  ✓ Committee: bye-law 7 arrears only on the deliberate error-case flat(s) {flagged}")
    else:
        print("  ✓ Committee: every office-bearer flat is eligible to hold office (bye-law 7)")
    missing = _one(cur, """
        SELECT COUNT(*) AS n FROM (VALUES ('society_president'), ('society_secretary'), ('committee_member'),
                                          ('treasurer'), ('accountant')) v(code)
         WHERE NOT EXISTS (SELECT 1 FROM user_role_assignments ura
                             JOIN role_definitions rd ON rd.id = ura.role_definition_id
                            WHERE rd.code = v.code AND ura.society_id = %s AND ura.status = 'active')""", (society_id,))
    roles = _one(cur, "SELECT array_agg(DISTINCT role) AS r FROM users WHERE society_id = %s", (society_id,))["r"]
    absent = [r for r in STAFF_LOGIN_ROLES if r not in roles]
    if missing["n"] or absent:
        ok = False
        print(f"  ⚠  RBAC: {missing['n']} role(s) unassigned; missing logins: {absent}")
    else:
        print("  ✓ RBAC: president, secretary, committee and accountant assigned; "
              "accountant / auditor / supervisor / staff logins exist")
    return ok


def seed_rbac_roles(cur, conn):
    """Phase 1 (D1=Option B) backfill — grant fine-grained role_definitions to the
    users that already exist from the legacy seeding.

    Convention (AOA bye-laws): the secretary and treasurer offices are required;
    until a formal committee election the society admin fills both. The master
    admin (is_master_admin, no society) becomes the platform_operator.

    Idempotent: skips users who already hold an active grant for the role.
    """
    # role_definition ids (robust to SERIAL ordering)
    rd = {}
    for code in ("platform_operator", "society_secretary", "treasurer"):
        row = _one(cur, "SELECT id FROM role_definitions WHERE code=%s AND scope=%s",
                   (code, "platform" if code == "platform_operator" else "society"))
        if row:
            rd[code] = row["id"]
    if not rd:
        print("  ⚠  role_definitions not seeded — skipping RBAC backfill")
        return

    inserted = 0

    # platform_operator -> is_master_admin users (no society)
    po = rd.get("platform_operator")
    if po:
        cur.execute(
            """INSERT INTO user_role_assignments (user_id, role_definition_id, society_id, source, status)
                  SELECT u.id, %s, NULL, 'aoa', 'active'
                  FROM users u
                  WHERE u.is_master_admin = TRUE AND u.society_id IS NULL
                    AND NOT EXISTS (
                        SELECT 1 FROM user_role_assignments ura
                        WHERE ura.user_id = u.id AND ura.role_definition_id = %s
                          AND ura.society_id IS NULL AND ura.status = 'active'
                          AND (ura.effective_to IS NULL OR ura.effective_to > NOW()))
                  ON CONFLICT (user_id, role_definition_id, society_id, entity_link, effective_from)
                  DO NOTHING""",
            (po, po),
        )
        inserted += cur.rowcount

    # society_secretary + treasurer -> society admins (admin + society_id set)
    ss = rd.get("society_secretary")
    tr = rd.get("treasurer")
    if ss:
        # The admin holds the secretary post only while it is vacant: once a Secretary is seated (seed_office_bearers
        # runs first) the office belongs to them.
        cur.execute(
            """ INSERT INTO user_role_assignments
                  (user_id, role_definition_id, society_id, source, status)
                SELECT u.id, %s, u.society_id, 'aoa', 'active'
                  FROM users u
                  WHERE u.role = 'admin' AND u.society_id IS NOT NULL
                    AND NOT EXISTS (
                          SELECT 1 FROM user_role_assignments ura
                           WHERE ura.role_definition_id = %s
                             AND ura.society_id = u.society_id AND ura.status = 'active'
                             AND (ura.effective_to IS NULL OR ura.effective_to > NOW())
                    )
                ON CONFLICT (user_id, role_definition_id, society_id, entity_link, effective_from)
                DO NOTHING""",
            (ss, ss),
        )
        inserted += cur.rowcount
    if tr:
        # Like the secretary post: the admin holds treasurer only while no Treasurer is seated.
        cur.execute(
            """ INSERT INTO user_role_assignments
                  (user_id, role_definition_id, society_id, source, status)
                SELECT u.id, %s, u.society_id, 'aoa', 'active'
                  FROM users u
                  WHERE u.role = 'admin' AND u.society_id IS NOT NULL
                    AND NOT EXISTS (
                          SELECT 1 FROM user_role_assignments ura
                           WHERE ura.role_definition_id = %s
                             AND ura.society_id = u.society_id AND ura.status = 'active'
                             AND (ura.effective_to IS NULL OR ura.effective_to > NOW())
                    )
                ON CONFLICT (user_id, role_definition_id, society_id, entity_link, effective_from)
                DO NOTHING""",
            (tr, tr),
        )
        inserted += cur.rowcount

    conn.commit()
    if inserted:
        print(f"  ✓ RBAC role backfill: {inserted} assignment(s) granted")
    else:
        print("  ✓ RBAC roles already backfilled — skipped")


# Declared opening arrears (Annex C) = the Sundry Debtors brought-forward balance. None of these flats holds an office:
# under bye-law 7 a flat in arrears cannot, and the president's flat C-101 used to be listed here with no receivables
# behind it, which contradicted the committee audit as soon as real bills existed.
OPENING_ARREARS_BY_FLAT = (
    {"flat_number": "A-101", "amount": "120000.00", "overdue_days": 60, "remarks": "Opening maintenance dues"},
    {"flat_number": "B-202", "amount": "110000.00", "overdue_days": 45, "remarks": "Opening maintenance dues"},
    {"flat_number": "A-202", "amount": "100000.00", "overdue_days": 30, "remarks": "Opening maintenance dues"},
)


def seed_historical_receivables(cur, conn, society_id: int):
    """Pending receivables of the HISTORICAL year: each arrears flat gets its twelve FY 2025-26 maintenance bills plus one
    row for earlier years, together equal to its declared Annex C arrears (so they sum to the Sundry Debtors brought-
    forward balance). They are already inside that balance, so nothing is posted to the ledger. Runs after the current-
    year scenarios so the seeded FIFO payments and interest run keep landing on FY 2026-27 bills."""
    if _one(cur, "SELECT 1 FROM receivables WHERE society_id=%s AND period_month < %s LIMIT 1", (society_id, SEED_FY_START)):
        print("  · Historical pending receivables already seeded — skipped.")
        return
    sdr = _one(cur, "SELECT id FROM accounts WHERE society_id=%s AND tab_name='SDrDig' ORDER BY id LIMIT 1", (society_id,))["id"]
    total = Decimal("0")
    for row in OPENING_ARREARS_BY_FLAT:
        apt = _one(cur, "SELECT id FROM apartments WHERE society_id=%s AND flat_number=%s", (society_id, row["flat_number"]))
        # The flat's regular monthly charge: its largest current-year maintenance bill (flats start billing in different months).
        cur_bill = _one(cur, """SELECT amount, acc_id, interest_acc_id FROM receivables
                                 WHERE society_id=%s AND entity_id=%s AND role='apartment' AND period_month >= %s
                                   AND charge_kind='common_expense' AND description LIKE 'Maintenance %%'
                                 ORDER BY amount DESC, period_month LIMIT 1""", (society_id, apt["id"], SEED_FY_START))
        monthly, declared = D(cur_bill["amount"]), D(row["amount"])
        earlier = declared - 12 * monthly
        if earlier <= 0:
            raise ValueError(f"{row['flat_number']}: declared arrears {declared} do not exceed twelve monthly bills")
        hist_year = SEED_FY_START.year - 1
        for k in range(12):
            m = date(hist_year + (3 + k) // 12, (3 + k) % 12 + 1, 1)        # Apr .. Mar
            cur.execute(
                """INSERT INTO receivables (society_id, entity_id, role, acc_id, interest_acc_id, description,
                       period_month, base_amount, interest_amount, interest_months_applied, amount, paid_amount,
                       paid_principal, due_date, status, charge_kind)
                   VALUES (%s,%s,'apartment',%s,%s,%s,%s,%s,0,0,%s,0,0,%s,'pending','common_expense')""",
                (society_id, apt["id"], cur_bill["acc_id"], cur_bill["interest_acc_id"],
                 f"Maintenance {m:%b-%Y}", m, monthly, monthly, m.replace(day=5)))
        cur.execute(
            """INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month, base_amount,
                   interest_amount, interest_months_applied, amount, paid_amount, paid_principal, due_date, status,
                   charge_kind)
               VALUES (%s,%s,'apartment',%s,%s,%s,%s,0,0,%s,0,0,%s,'pending','other')""",
            (society_id, apt["id"], sdr, f"Arrears brought forward from before Apr {hist_year}",
             date(hist_year, 3, 1), earlier, earlier, date(hist_year, 3, 31)))
        total += declared
    conn.commit()
    bf = D(BF_VALUES[1510])
    if total != bf:
        raise ValueError(f"historical receivables {total} do not equal the Sundry Debtors brought forward {bf}")
    print(f"  ✓ Historical pending receivables: {len(OPENING_ARREARS_BY_FLAT)} flat(s), FY {hist_year}-"
          f"{str(hist_year + 1)[2:]} bills + earlier years, total ₹{total:,.2f} = Sundry Debtors brought forward")


def seed_annex_c_for_society1(cur, conn, society_id: int) -> None:
    """Q2: Seed a sealed Annex C (opening financial position) for society 1,
    so the export gate can read declared arrears for the onboarding FY instead
    of returning cannot_verify.

    The arrears_by_flat total equals the Sundry Debtors BF (330,000) so the
    arrears_tie control passes: debtors_dr (330,000) == declared arrears.
    Idempotent: skips when a sealed Annex C already exists for this society/FY.
    """
    existing = _one(
        cur,
        "SELECT 1 FROM onboarding_annexes WHERE society_id=%s AND annex_code='C' AND status='sealed'",
        (society_id,))
    if existing:
        print("  · Sealed Annex C already exists for society 1 — skipped.")
        return

    arrears_by_flat = [dict(a) for a in OPENING_ARREARS_BY_FLAT]
    arrears_total = sum(money(a["amount"]) for a in arrears_by_flat)

    # Opening balances mirror BF_VALUES so the three Annex C controls pass.
    opening_balances = [
        {"acc_id": 1330, "name": "Cash-in-hand", "drcr": "Dr", "amount": "300000.00", "remarks": "Opening cash"},
        {"acc_id": 1311, "name": "SBI A/c - Society", "drcr": "Dr", "amount": "1000000.00", "remarks": "Opening bank"},
        {"acc_id": 1312, "name": "ICICI A/c - Society", "drcr": "Dr", "amount": "50000.00", "remarks": "Opening bank"},
        {"acc_id": 1120, "name": "Furniture", "drcr": "Dr", "amount": "10000.00", "remarks": "Opening furniture"},
        {"acc_id": 1200, "name": "Investments", "drcr": "Dr", "amount": "10000.00", "remarks": "Opening investments"},
        {"acc_id": 1510, "name": "Sundry Debtors (Digital)", "drcr": "Dr", "amount": "330000.00", "remarks": "Opening arrears"},
        {"acc_id": 3100, "name": "Capital Account", "drcr": "Cr", "amount": "1700000.00", "remarks": "Opening capital"},
    ]
    total_debits = sum(money(b["amount"]) for b in opening_balances if b["drcr"] == "Dr")
    total_credits = sum(money(b["amount"]) for b in opening_balances if b["drcr"] == "Cr")

    content = {
        "financial_year": 2026,
        "as_at_date": "2026-04-01",
        "opening_balances": opening_balances,
        "total_debits": str(total_debits),
        "total_credits": str(total_credits),
        "fund_balances": "0.00",
        "bank_and_deposit_balances": "1360000.00",
        "receivables_control": str(arrears_total),
        "arrears_by_flat": arrears_by_flat,
        "last_audited_statements_sha256": None,
        "ca_review": "none obtained",
        "ca_reviewed": False,
        "year_to_date_carry_ins": "not captured at setup; the CA to confirm TDS, GST and s.44AB carry-ins",
    }
    import hashlib as _hl, json as _json
    content_hash = _hl.sha256(_json.dumps(content, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()

    cur.execute(
        """INSERT INTO onboarding_annexes
           (society_id, annex_code, content, content_hash, status,
            controls_json, blocking, sealed_at, created_at, updated_at)
           VALUES (%s,'C',%s::jsonb,%s,'sealed',
                   '{}'::jsonb,FALSE,NOW(),NOW(),NOW())""",
        (society_id, _json.dumps(content, default=str), content_hash),
    )
    conn.commit()
    print(f"  ✓ Sealed Annex C for society 1 FY 2026 (arrears ₹{arrears_total})")


# ═════════════════════════════════════════════════════════════════════════════
# SUNRISE WITH HISTORY (opt-in: python3 database/seed.py --history)
# ═════════════════════════════════════════════════════════════════════════════
# Without --history Sunrise starts on its Brought Forward date (calc_start_date = 1 Apr 2026 = the FY 2026-27 opening
# balances). With --history its calculation start moves back to 1 Apr 2025 and the whole of FY 2025-26 arrives through
# the Historical Upload path: one SBI statement is staged, every line reviewed and assigned to a counter account, and
# fn_post_historical_journals posts them as balanced journals. The year is built so that income equals expenditure
# (no surplus to carry into Accumulated Surplus), which makes every FY 2025 opening balance equal the FY 2026 brought-
# forward balance and the tie-out (opening + movements = closing at the control date) exact for every account.

HISTORY_CALC_START = date(2025, 4, 1)
HISTORY_CONTROL = date(2026, 4, 1)               # Brought Forward control date: the end (exclusive) of the gap
HISTORY_FY = 2025
HISTORY_BANK_ACC = 1311                          # SBI, the society's primary bank account
# (txn_date, description, debit, credit, reference_no, counter tab_name)
SUNRISE_HISTORY_LINES = (
    (date(2025, 4, 8),   "Maintenance collected Apr-Jun",     None,     21000.00, "UTR2504081", "IncOther"),
    (date(2025, 5, 12),  "Plumber - overhead tank repair",    3500.00,  None,     "CHQ000412",  "RM"),
    (date(2025, 6, 20),  "Electricity bill - common areas",   6200.00,  None,     "CHQ000418",  "Elec"),
    (date(2025, 7, 5),   "Maintenance collected Jul-Sep",     None,     21000.00, "UTR2507051", "IncOther"),
    (date(2025, 8, 18),  "Terrace waterproofing",             42000.00, None,     "CHQ000425",  "RM"),
    (date(2025, 9, 2),   "Lift AMC annual",                   9800.00,  None,     "CHQ000431",  "RM"),
    (date(2025, 10, 6),  "Maintenance collected Oct-Dec",     None,     21000.00, "UTR2510061", "IncOther"),
    (date(2025, 10, 9),  "Bank charges and SMS alerts",       354.00,   None,     "BNKCHG1009", "Misc"),
    (date(2025, 11, 17), "Garden contractor",                 2750.00,  None,     "CHQ000440",  "Misc"),
    (date(2025, 12, 29), "Statutory audit fee",               13776.00, None,     "CHQ000447",  "Misc"),
    (date(2026, 1, 12),  "Maintenance collected Jan-Mar",     None,     21000.00, "UTR2601121", "IncOther"),
    (date(2026, 2, 25),  "Electricity bill - common areas",   6850.00,  None,     "CHQ000452",  "Elec"),
    (date(2026, 3, 30),  "Interest credited",                 None,     1230.00,  "INT2603301", "IncOther"),
)


def _history_line_hash(society_id, bank_acc_id, txn_date, signed_amount, reference_no, description) -> str:
    """Same digest as app.services.history_import_service.line_hash (test_history_import_seed pins the two together),
    so a re-upload of this statement is recognised as a duplicate instead of being staged twice."""
    raw = "|".join([
        str(society_id), str(bank_acc_id), txn_date.isoformat(), f"{D(signed_amount):.2f}",
        (reference_no or "").strip().lower(), " ".join(str(description or "").split()).lower(),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def history_net_surplus() -> Decimal:
    """Income minus expenditure of the staged year (0.00 by design)."""
    return sum((D(c or 0) - D(d or 0) for _d, _x, d, c, _r, _t in SUNRISE_HISTORY_LINES), Decimal("0"))


def seed_sunrise_history(cur, conn, society_id: int, admin_uid: int):
    """FY 2025-26 history for Sunrise via the Historical Upload path. Idempotent."""
    if _one(cur, "SELECT 1 FROM onboarding_history_batches WHERE society_id=%s LIMIT 1", (society_id,)):
        print("  · Sunrise history already staged — skipped.")
        return
    if history_net_surplus() != 0:
        raise ValueError("seed rule: the Sunrise history year must have income equal to expenditure")
    cur.execute("SELECT id, tab_name FROM accounts WHERE society_id=%s", (society_id,))
    tabs = {r["tab_name"]: r["id"] for r in cur.fetchall()}
    cur.execute("UPDATE societies SET calc_start_date=%s WHERE id=%s", (HISTORY_CALC_START, society_id))
    # Opening balances AT calc_start: the surplus is nil, so they equal the FY 2026 brought-forward rows.
    cur.execute(
        """INSERT INTO brought_forward (society_id, financial_year, acc_id, drcr_bf, bf_amount, is_auto_calculated, remarks)
           SELECT society_id, %s, acc_id, drcr_bf, bf_amount, FALSE, %s
             FROM brought_forward WHERE society_id=%s AND financial_year=%s
           ON CONFLICT ON CONSTRAINT uq_bf_society_fy_acc DO NOTHING""",
        (HISTORY_FY, f"Opening balance at calculation start {HISTORY_CALC_START}", society_id, BF_FY))
    opening = D(BF_VALUES[HISTORY_BANK_ACC])
    closing = opening + history_net_surplus()
    batch_id = str(_uuid.uuid4())
    cur.execute(
        """INSERT INTO onboarding_history_batches
           (society_id, batch_id, bank_acc_id, source, period_from, period_to, opening_balance, closing_balance,
            row_count, status, uploaded_by)
           VALUES (%s,%s,%s,'bank',%s,%s,%s,%s,%s,'reviewed',%s)""",
        (society_id, batch_id, HISTORY_BANK_ACC, HISTORY_CALC_START, HISTORY_CONTROL - timedelta(days=1), opening,
         closing, len(SUNRISE_HISTORY_LINES), admin_uid))
    running = opening
    for txn_date, desc, debit, credit, ref, tab in SUNRISE_HISTORY_LINES:
        if not (HISTORY_CALC_START <= txn_date < HISTORY_CONTROL):
            raise ValueError(f"seed rule: history line {desc!r} dated {txn_date} is outside the history gap")
        running += D(credit or 0) - D(debit or 0)
        if running < 0:
            raise ValueError(f"seed rule: history statement balance is {running:,.2f} on {txn_date}; never negative")
        cur.execute(
            """INSERT INTO bank_statement_lines
               (society_id, txn_date, description, debit, credit, reference_no, balance, batch_id, reconciled,
                bank_acc_id, counter_acc_id, review_status, source, onboarding_history, entry_type, line_hash,
                uploaded_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,FALSE,%s,%s,'assigned','bank',TRUE,'journal',%s,%s)""",
            (society_id, txn_date, desc, debit, credit, ref, running, batch_id, HISTORY_BANK_ACC, tabs[tab],
             _history_line_hash(society_id, HISTORY_BANK_ACC, txn_date, D(credit or 0) - D(debit or 0), ref, desc),
             admin_uid))
    cur.execute("SELECT fn_post_historical_journals(%s,%s) AS n", (society_id, admin_uid))
    posted = cur.fetchone()["n"]
    conn.commit()
    print(f"  ✓ History FY {HISTORY_FY}-{str(HISTORY_FY + 1)[2:]}: calc_start {HISTORY_CALC_START}, {posted} SBI line(s) "
          f"posted as journals (opening {opening:,.2f} -> closing {closing:,.2f} at {HISTORY_CONTROL})")


# ═════════════════════════════════════════════════════════════════════════════
# APPLE FARMS (opt-in: python3 database/seed.py --apple-farms)
# ═════════════════════════════════════════════════════════════════════════════
# A clean, ACTIVE society for trying receipts and expenses from nothing: every balance is zero as of the day the seed
# runs (calc_start_date = today, brought-forward rows all 0.00), and no transaction exists. The demo society (id 1) is
# deliberately NOT touched: its data and the audit rules above are about that dataset only. Because cash and bank both
# open at zero, money has to come IN before it can go out; that is the point of the exercise.

APPLE_FARMS_NAME = "Apple Farms"
APPLE_FARMS_STATE = "Uttar Pradesh"        # exact string: seed_society_legal_regime assigns UP_AOA_2010 only for this
APPLE_FARMS_REGIME = "UP_AOA_2010"
APPLE_FARMS_STAFF = (
    # (role, email, password, name)
    ("admin",      "admin@applefarms.com",      "AppleAdmin@2024", "Apple Farms Admin"),
    ("accountant", "accountant@applefarms.com", "AppleAcct@2024",  "Anita Rao"),
)
# The three signing offices log in under their office name (as president@srr.com etc. do for Sunrise). The flat still
# holds the office, so each is an apartment-owner login; the rest of the committee keeps owner{n}@applefarms.com.
# secretary@applefarms.com is also societies.secretary_email, so mail to the society reaches the real Secretary.
APPLE_FARMS_OFFICE_LOGINS = {
    "president": ("president@applefarms.com", "ApplePresident@2024"),
    "secretary": ("secretary@applefarms.com", "AppleSecretary@2024"),
    "treasurer": ("treasurer@applefarms.com", "AppleTreasurer@2024"),
}
# Every column of `societies`. Values that need a row created later (primary_bank_account_id, the *_by user ids,
# grievance officer, certificate file/hash, undivided_interest_basis) are filled further down in seed_apple_farms.
APPLE_FARMS_SOCIETY = {
    "PAN_number": "APPLF1234K", "TAN_number": "LKNA12345B", "gstin": "09APPLF1234K1Z5",
    "address": "Orchard Road, Lucknow, UP - 226001", "state": "Uttar Pradesh", "constitution": "AOA",
    "email": "office@applefarms.com", "phone": "9876544000",
    "secretary_name": "Arjun Nair", "secretary_phone": "9876501003",
    "secretary_email": APPLE_FARMS_OFFICE_LOGINS["secretary"][0],
    "plan": "Free", "gate_logic": "both", "duty_hrs": "8", "attendance_proof_mode": "off",
    "geofence_lat": 26.8467000, "geofence_lon": 80.9462000, "geofence_radius_m": 200,
    "registration_number": "APPLEFARMS1",
    "cash_limit_mode": "warn", "max_receipt_amount": 1000000,
    "upi_vpa": "applefarms@sbi", "upi_payee_name": "Apple Farms AOA",
    "onboarding_state": "active", "onboarding_phase": "complete",
    "esign_required": False, "signing_mode": "password",
    "stepup_review_required": False, "stepup_initial": True,
    "operator_name": "EstateHub LLP", "operator_address": "Agra, UP, India",
}

# 10 apartments: (flat, owner, size sq ft, mobile, alt_mobile, alt address, committee office).
# The committee is the 10 owners: the five single-seat offices plus five working-committee members.
APPLE_FARMS_APARTMENTS = (
    ("A-101", "Kabir Malhotra", 1000, "9876501001", "9876511001", "12 Civil Lines, Lucknow",        "president"),
    ("A-102", "Sunita Verma",   1100, "9876501002", "9876511002", "45 Hazratganj, Lucknow",        "vice_president"),
    ("A-103", "Arjun Nair",     1200, "9876501003", "9876511003", "7 Gomti Nagar, Lucknow",        "secretary"),
    ("A-104", "Farah Khan",      950, "9876501004", "9876511004", "23 Aliganj, Lucknow",           "joint_secretary"),
    ("B-201", "Rohit Srivastava",1300, "9876501005", "9876511005", "88 Indira Nagar, Lucknow",     "treasurer"),
    ("B-202", "Meera Iyer",     1050, "9876501006", "9876511006", "3 Mahanagar, Lucknow",          "working_committee_member"),
    ("B-203", "Vikram Chauhan", 1150, "9876501007", "9876511007", "19 Rajajipuram, Lucknow",       "working_committee_member"),
    ("B-204", "Pooja Agarwal",  1250, "9876501008", "9876511008", "54 Alambagh, Lucknow",          "working_committee_member"),
    ("C-301", "Imtiaz Ahmed",   1400, "9876501009", "9876511009", "31 Charbagh, Lucknow",          "working_committee_member"),
    ("C-302", "Neha Tripathi",  1000, "9876501010", "9876511010", "66 Faizabad Road, Lucknow",     "working_committee_member"),
)
# 10 vendors: (business, contact, service, mobile, PAN, GSTIN, rcm_category, payee_type, MSME udyam or None)
APPLE_FARMS_VENDORS = (
    ("Green Valley Gardens",  "Ramesh Gupta",   "Gardening",    "9876522001", "AAAPG1001A", "09AAAPG1001A1Z5", None, "individual", None),
    ("Spark Electricals",     "Imran Sheikh",   "Electrical",   "9876522002", "AAAFS1002B", "09AAAFS1002B1Z3", None, "firm",       "UDYAM-UP-12-0000102"),
    ("AquaFix Plumbing",      "Dinesh Yadav",   "Plumbing",     "9876522003", "AAAPY1003C", "09AAAPY1003C1Z1", None, "individual", None),
    ("ColorCoat Painters",    "Anil Rawat",     "Painting",     "9876522004", "AAAFC1004D", "09AAAFC1004D1Z9", None, "firm",       "UDYAM-UP-12-0000104"),
    ("LiftCare Services",     "Suresh Pandey",  "Lift AMC",     "9876522005", "AAACL1005E", "09AAACL1005E1Z7", None, "company",    None),
    ("CleanSweep Housekeeping","Rekha Devi",    "Housekeeping", "9876522006", "AAAFC1006F", "09AAAFC1006F1Z5", None, "firm",       "UDYAM-UP-12-0000106"),
    ("SafeGuard Fire Systems","Pankaj Mishra",  "Fire safety",  "9876522007", "AAACS1007G", "09AAACS1007G1Z3", None, "company",    None),
    ("Lex Advocates",         "Mohan Lal",      "Legal services", "9876522008", "AAAPM1008H", "09AAAPM1008H1Z1", "advocate", "individual", None),
    ("SwiftMove Transport",   "Gopal Sharma",   "Goods transport", "9876522009", "AAAHS1009J", "09AAAHS1009J1Z9", "gta", "huf",        None),
    ("Bright CCTV Solutions", "Tarun Bhatia",   "CCTV / security systems", "9876522010", "AAALB1010K", "09AAALB1010K1Z7", None, "llp", "UDYAM-UP-12-0000110"),
)
# 10 security guards: (name, mobile, shift, salary per shift, per-late-arrival penalty)
APPLE_FARMS_GUARDS = (
    ("Ramu Singh",    "9876533001", "morning", 120, 50), ("Shyam Lal",    "9876533002", "morning", 125, 50),
    ("Bhola Prasad",  "9876533003", "morning", 130, 50), ("Kishan Rawat", "9876533004", "evening", 125, 50),
    ("Mahesh Kumar",  "9876533005", "evening", 130, 50), ("Raju Thakur",  "9876533006", "evening", 120, 50),
    ("Jagdish Yadav", "9876533007", "night",   140, 75), ("Hari Om",       "9876533008", "night",   140, 75),
    ("Sanjay Dubey",  "9876533009", "night",   135, 75), ("Devendra Pal",  "9876533010", "morning", 125, 50),
)


APPLE_FARMS_EVENTS = [
    {"title": "Apple Blossom Festival", "date": str(date.today() + timedelta(days=30)), "time": "17:00:00",
     "venue": "Orchard Lawn", "open_to": "all", "account_id": 4230, "ticket_name": "Adult", "ticket_price": 200,
     "ticket_name2": "Child", "ticket_price2": 100,
     "description": "Annual festival with food stalls, music and a children's treasure hunt."},
    {"title": "Annual General Meeting", "date": str(date.today() + timedelta(days=45)), "time": "11:00:00",
     "venue": "Community Hall", "open_to": "all", "account_id": 4240, "ticket_name": "Adult", "ticket_price": 0,
     "ticket_name2": "Child", "ticket_price2": 0, "description": "Review of accounts and election of the committee."},
    {"title": "Yoga in the Orchard", "date": str(date.today() + timedelta(days=7)), "time": "06:30:00",
     "venue": "Orchard Lawn", "open_to": "all", "account_id": 4241, "ticket_name": "Adult", "ticket_price": 50,
     "ticket_name2": "Child", "ticket_price2": 0, "description": "Weekly morning yoga for residents."},
]
APPLE_FARMS_CONCERNS = [
    {"flat_number": "A-101", "type": "plumbing", "status": "assigned", "preferred_time": "10:00:00",
     "desc": "Kitchen tap leaking continuously.", "assign_role": "VND", "assign_name": "AquaFix Plumbing"},
    {"flat_number": "A-102", "type": "electrical", "status": "open", "preferred_time": "18:00:00",
     "desc": "Stair-landing light is out on the first floor."},
    {"flat_number": "B-201", "type": "security", "status": "assigned", "preferred_time": "21:00:00",
     "desc": "Gate left open after 10 pm twice this week.", "assign_role": "SEC", "assign_name": "Jagdish Yadav"},
    {"flat_number": "B-202", "type": "garbage", "status": "resolved", "preferred_time": "08:00:00",
     "desc": "Bins in Block B not cleared on Sunday."},
    {"flat_number": "C-301", "type": "elevator", "status": "open", "preferred_time": "09:30:00",
     "desc": "Lift makes a grinding noise between floors 2 and 3.", "assign_role": "VND", "assign_name": "LiftCare Services"},
]
# patrol points: (name, description, hour_start, hour_end, interval_min, lat offset, lon offset)
PATROL_POINTS = (
    ("Main Gate",           "Entry barrier and visitor desk",        0, 24, 120,  0.0000,  0.0000),
    ("Back Gate",           "Service entrance and delivery bay",     0, 24, 120,  0.0006,  0.0004),
    ("Block A Lobby",       "Ground-floor lobby and letter boxes",  20,  6,  90,  0.0003, -0.0003),
    ("Block B Lobby",       "Ground-floor lobby and stairwell",     20,  6,  90, -0.0003, -0.0002),
    ("Basement Parking",    "Parking levels and generator room",    20,  6,  60, -0.0005,  0.0003),
    ("Clubhouse and Pump Room", "Clubhouse, water pump and tank",  20,  6, 120,  0.0005,  0.0006),
)
PATROL_BASE_LATLON = {1: (27.176700, 78.008100), 2: (26.846700, 80.946200)}   # Agra, Lucknow


def _load_demo_files():
    import importlib.util
    spec = importlib.util.spec_from_file_location("demo_files", Path(__file__).with_name("demo_files.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def complete_master_data(cur, conn, sid: int, folder: str, admin_uid: int):
    """Fill every column that has a meaningful value for vendors, security staff, assets, concerns, events, committee
    seats and patrol locations. Idempotent and additive: it only writes where a column is empty. Columns that describe a
    state that does not exist stay NULL on purpose (disposal fields of an asset still in use, term_end / ended_* of an
    office still held, a vendor's Udyam number when it is not MSME-registered, rcm_category on a vendor whose expenses
    are not under reverse charge - a value there would tick RCM on every expense)."""
    import hashlib as _hl
    df = _load_demo_files()
    src_dir = REPO_ROOT / "demo_data" / folder
    dest = ASSET_ROOT / str(sid)
    dest.mkdir(parents=True, exist_ok=True)
    soc = _one(cur, "SELECT name, state FROM societies WHERE id=%s", (sid,))

    def stage(rel, maker):
        """Copy demo_data/<folder>/<rel> into the society's asset folder (generating a placeholder if absent)."""
        src = src_dir / rel
        if not src.is_file():
            try:
                maker(src)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠  could not generate {rel}: {e}")
                return None
        shutil.copyfile(src, dest / src.name)
        return src.name

    # Vendors: PAN / GSTIN / state / MSME where empty; reverse-charge category only for services that attract it.
    type_char = {"individual": "P", "firm": "F", "company": "C", "huf": "H", "llp": "F", "other": "A"}
    rcm_by_service = {"legal": "advocate", "advocate": "advocate", "insurance": "insurance", "transport": "gta",
                      "cartage": "gta", "recovery": "recovery"}
    cur.execute("SELECT * FROM vendors WHERE society_id=%s ORDER BY id", (sid,))
    for i, v in enumerate(cur.fetchall(), start=1):
        letters = (re.sub(r"[^A-Za-z]", "", v["business_name"]).upper() + "XXXX")[:3]
        pan = v["pan_number"] or (letters + type_char.get(v["payee_type"] or "other", "A")
                                  + (re.sub(r"[^A-Za-z]", "", v["name"] or "X").upper() + "X")[0] + f"{1000 + v['id']:04d}K")
        gstin = v["gstin"] or f"09{pan}1Z5"
        rcm = v["rcm_category"] or next((c for k, c in rcm_by_service.items()
                                         if k in (v["service_type"] or "").lower()), None)
        msme = v["msme_registered"] if v["msme_udyam_number"] else (v["id"] % 3 == 0)
        udyam = v["msme_udyam_number"] or (f"UDYAM-UP-12-{v['id']:07d}" if msme else None)
        cur.execute("""UPDATE vendors SET pan_number=%s, gstin=%s, state=COALESCE(NULLIF(state,''),%s), rcm_category=%s,
                              msme_registered=%s, msme_udyam_number=%s, updated_by=COALESCE(updated_by,%s),
                              updated_at=COALESCE(updated_at,created_at)
                        WHERE id=%s""", (pan, gstin, soc["state"], rcm, bool(msme), udyam, admin_uid, v["id"]))
    cur.execute("""UPDATE security_staff SET updated_by=COALESCE(updated_by,%s), updated_at=COALESCE(updated_at,created_at)
                    WHERE society_id=%s""", (admin_uid, sid))
    cur.execute("""UPDATE assets SET installation_date=COALESCE(installation_date, purchase_date + 3),
                          updated_at=COALESCE(updated_at, created_at) WHERE society_id=%s""", (sid,))

    # People, vendors and documents: an avatar and an ID proof per owner and guard, a logo, licence and contact photo per
    # vendor. Bare, collision-free file names; columns are re-pointed here because older seeds stored 'photos/x.jpg'
    # style paths that no file ever backed.
    cur.execute("SELECT id, flat_number, owner_name FROM apartments WHERE society_id=%s ORDER BY id", (sid,))
    for i, a in enumerate(cur.fetchall()):
        f = a["flat_number"]
        photo = stage(f"photos/owner_{f}.jpg", lambda path, a=a, i=i: df.avatar(a["owner_name"], path, i))
        proof = stage(f"id_proofs/idproof_owner_{f}.jpg",
                      lambda path, a=a: df.id_card(a["owner_name"], "AADHAAR", path))
        if photo and proof:
            cur.execute("UPDATE apartments SET owner_photo=%s, id_proof=%s WHERE id=%s", (photo, proof, a["id"]))
    cur.execute("SELECT id, business_name, name FROM vendors WHERE society_id=%s ORDER BY id", (sid,))
    for i, v in enumerate(cur.fetchall()):
        bs, ns = df.slug(v["business_name"]), df.slug(v["name"])
        logo = stage(f"logos/logo_{bs}.png", lambda path, v=v, i=i: df.vendor_logo(v["business_name"], path, i))
        lic = stage(f"licenses/license_{bs}.pdf", lambda path, v=v: df.license_pdf(v["business_name"], path))
        photo = stage(f"photos/vendor_{ns}.jpg", lambda path, v=v, i=i: df.avatar(v["name"], path, i + 1))
        if logo and lic and photo:
            cur.execute("UPDATE vendors SET logo=%s, license=%s, photo=%s WHERE id=%s", (logo, lic, photo, v["id"]))
    cur.execute("SELECT id, name FROM security_staff WHERE society_id=%s ORDER BY id", (sid,))
    for i, g in enumerate(cur.fetchall()):
        gs = df.slug(g["name"])
        photo = stage(f"photos/guard_{gs}.jpg", lambda path, g=g, i=i: df.avatar(g["name"], path, i + 2))
        proof = stage(f"id_proofs/idproof_guard_{gs}.jpg", lambda path, g=g: df.id_card(g["name"], "ID CARD", path))
        if photo and proof:
            cur.execute("UPDATE security_staff SET photo=%s, id_proof=%s WHERE id=%s", (photo, proof, g["id"]))

    # Events: a poster each.
    cur.execute("SELECT id, title, event_date, venue FROM events WHERE society_id=%s AND COALESCE(image,'')='' ORDER BY id", (sid,))
    posters = [(e["id"], stage(f"events/{df.slug(e['title'])}.png",
                               lambda path, e=e: df.event_poster(e["title"], e["event_date"], e["venue"] or "", path)))
               for e in cur.fetchall()]
    for eid, name in posters:
        if name:
            cur.execute("UPDATE events SET image=%s WHERE id=%s", (name, eid))

    # Concerns: a photo each; community-level ones are raised from the Secretary's flat; edits are stamped.
    cur.execute("""SELECT apartment_id FROM committee_offices WHERE society_id=%s AND office_code='secretary'
                      AND status='active' LIMIT 1""", (sid,))
    sec_apt = (cur.fetchone() or {}).get("apartment_id")
    cur.execute("""SELECT c.id, c.concern_type, c.apartment_id, a.flat_number FROM concerns c
                     LEFT JOIN apartments a ON a.id=c.apartment_id WHERE c.society_id=%s ORDER BY c.id""", (sid,))
    for n, c in enumerate(cur.fetchall(), start=1):
        flat = c["flat_number"] or "common area"
        name = stage(f"concerns/concern_{n}.jpg",
                     lambda path, c=c, flat=flat, n=n: df.concern_photo(c["concern_type"], flat, path, n))
        cur.execute("""UPDATE concerns SET image=COALESCE(NULLIF(image,''),%s), apartment_id=COALESCE(apartment_id,%s),
                              updated_by=COALESCE(updated_by,%s), updated_at=COALESCE(updated_at,created_at)
                        WHERE id=%s""", (name, sec_apt, admin_uid, c["id"]))

    # Committee: the resolution that appointed them, with its SHA-256.
    ref = OFFICE_RESOLUTION_REF
    minutes = stage("minutes/gbm_resolution.pdf", lambda path: df.minutes_pdf(soc["name"], ref, path))
    if minutes:
        digest = _hl.sha256((dest / minutes).read_bytes()).hexdigest()
        cur.execute("""UPDATE committee_offices SET evidence_file=COALESCE(NULLIF(evidence_file,''),%s),
                              evidence_hash=COALESCE(NULLIF(evidence_hash,''),%s),
                              resolution_ref=COALESCE(NULLIF(resolution_ref,''),%s)
                        WHERE society_id=%s AND status='active'""", (minutes, digest, ref, sid))

    # Patrol points + a night's scans by the guards.
    if not _one(cur, "SELECT 1 FROM patrol_locations WHERE society_id=%s LIMIT 1", (sid,)):
        lat0, lon0 = PATROL_BASE_LATLON.get(sid, PATROL_BASE_LATLON[1])
        ids = []
        for name, desc, h0, h1, every, dlat, dlon in PATROL_POINTS:
            r = _one(cur, """INSERT INTO patrol_locations (society_id, location_name, description, qr_payload, qr_version,
                                  schedule_start, schedule_end, scan_interval, active, latitude, longitude, nfc_enabled)
                             VALUES (%s,%s,%s,%s,1,%s,%s,%s,TRUE,%s,%s,%s) RETURNING id""",
                     (sid, name, desc, f"tmp-{_uuid.uuid4()}", f"{h0 % 24:02d}:00", f"{h1 % 24:02d}:00", every,
                      round(lat0 + dlat, 6), round(lon0 + dlon, 6), name.endswith("Gate")))
            cur.execute("UPDATE patrol_locations SET qr_payload=%s WHERE id=%s", (f"{sid}-PTL-{r['id']}", r["id"]))
            ids.append(r["id"])
        cur.execute("SELECT id FROM users WHERE society_id=%s AND role='security' ORDER BY id", (sid,))
        guards = [g["id"] for g in cur.fetchall()]
        day = SEED_CUTOFF_DATE if sid == SOCIETY_ID else date.today()
        if guards:
            for k, loc in enumerate(ids):
                for rnd in range(3):
                    cur.execute("""INSERT INTO patrol_scans (society_id, location_id, security_user_id, scanned_at, notes)
                                   VALUES (%s,%s,%s,%s,%s)""",
                                (sid, loc, guards[(k + rnd) % len(guards)],
                                 datetime(day.year, day.month, day.day, 21 + rnd, 5 * k), "All clear"))
    conn.commit()
    print(f"  ✓ Master data completed for society {sid}: vendors, staff, assets, events, concerns, committee, patrol")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def seed_apple_farms(cur, conn) -> int:
    """Create 'Apple Farms' (UP_AOA_2010): active, zero opening balances today, with every master-data field filled for
    10 apartments, 10 vendors, 10 security guards and a 10-member committee (5 single-seat offices + 5 working
    members, all apartment owners). Idempotent: an existing society of that name is left exactly as it is."""
    existing = _one(cur, "SELECT id FROM societies WHERE name = %s", (APPLE_FARMS_NAME,))
    if existing:
        print(f"  · {APPLE_FARMS_NAME} already exists (id={existing['id']}) — skipped.")
        return existing["id"]
    today = date.today()
    fy = today.year if today.month >= 4 else today.year - 1        # financial year, by its START year

    clash = _one(cur, "SELECT name FROM societies WHERE id = %s", (APPLE_FARMS_ID,))
    if clash:
        raise SystemExit(f"Society id={APPLE_FARMS_ID} is already '{clash['name']}'; Apple Farms must be society "
                         f"{APPLE_FARMS_ID}. Reset the database and seed again.")
    soc_cols = {"id": APPLE_FARMS_ID, "name": APPLE_FARMS_NAME, **APPLE_FARMS_SOCIETY,
                "plan_validity": today + timedelta(days=365), "calc_start_date": today,
                "stepup_password_hash": _seed_signing_secret("Setup@2024")}
    sid = _one(
        cur,
        f"INSERT INTO societies ({', '.join(soc_cols)}) VALUES ({', '.join(['%s'] * len(soc_cols))}) RETURNING id",
        tuple(soc_cols.values()),
    )["id"]
    cur.execute("SELECT setval(pg_get_serial_sequence('societies','id'), (SELECT COALESCE(MAX(id),1) FROM societies))")
    conn.commit()
    _seed_signing_keys(conn, sid)
    n = seed_accounts(cur, conn, sid)
    print(f"  ✓ {APPLE_FARMS_NAME} created (id={sid}), calc_start {today}, FY {fy}-{str(fy + 1)[2:]}; {n} accounts")

    # Zero brought-forward rows for every account that can carry one, so the BF screens list them at 0.00.
    cur.execute("SELECT id, drcr_account FROM accounts WHERE society_id=%s AND has_bf = TRUE ORDER BY id", (sid,))
    for a in cur.fetchall():
        cur.execute(
            """INSERT INTO brought_forward (society_id, financial_year, acc_id, drcr_bf, bf_amount,
                                            is_auto_calculated, remarks)
               VALUES (%s,%s,%s,%s,0,FALSE,%s) ON CONFLICT ON CONSTRAINT uq_bf_society_fy_acc DO NOTHING""",
            (sid, fy, a["id"], a["drcr_account"] or "Dr", f"Zero opening balance for FY {fy}"))
    conn.commit()
    seed_primary_bank_account(cur, conn, sid)

    def add_user(role, email, password, name, linked_id=None, user_type=None):
        return _one(
            cur,
            """INSERT INTO users (society_id,email,password_hash,role,login_method,name,linked_id,user_type)
               VALUES (%s,%s,%s,%s,'password',%s,%s,%s)
               ON CONFLICT (email) DO UPDATE SET name = EXCLUDED.name RETURNING id""",
            (sid, email, generate_password_hash(password), role, name, linked_id, user_type))["id"]

    # Admin first (everything else is granted by the admin), then the accountant.
    admin_uid = None
    for role, email, password, name in APPLE_FARMS_STAFF:
        uid = add_user(role, email, password, name)
        if role == "admin":
            admin_uid = uid
        else:
            _grant_role(cur, uid, role, sid, admin_uid)
    conn.commit()

    # Apartments + owner logins + committee seats.
    logins = []
    seated = 0
    owner_email = {}            # apartment index -> that owner's login email
    for i, (flat, owner, size, mobile, alt_mobile, alt_addr, office) in enumerate(APPLE_FARMS_APARTMENTS, start=1):
        apt_id = _one(
            cur,
            """INSERT INTO apartments (society_id,flat_number,owner_name,owner_photo,id_proof,mobile,alt_mobile,
                                       alt_address,apartment_size,apt_calc_start_date,active)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE)
               ON CONFLICT (society_id,flat_number) DO UPDATE SET owner_name = EXCLUDED.owner_name RETURNING id""",
            (sid, flat, owner, f"photos/owner_{flat}.jpg", f"id_proofs/owner_{flat}.jpg", mobile, alt_mobile,
             alt_addr, size, today))["id"]
        email, password = APPLE_FARMS_OFFICE_LOGINS.get(office, (f"owner{i}@applefarms.com", f"AppleOwner{i}@2024"))
        owner_email[i] = email
        uid = add_user("apartment", email, password, owner, apt_id, "owner")
        conn.commit()
        cur.execute("SELECT fn_appoint_office_bearer(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (sid, apt_id, office, owner, uid, today, None, OFFICE_RESOLUTION_REF, None, admin_uid))
        seated += 1
        _grant_role(cur, uid, _OFFICE_RBAC[office], sid, admin_uid)
        cur.execute("UPDATE committee_offices SET email=%s, phone=%s WHERE society_id=%s AND user_id=%s "
                    "AND office_code=%s AND status='active'", (email, mobile, sid, uid, office))
        conn.commit()
        logins.append(("apartment", email, password, f"{flat} {office}"))

    # Vendors + logins, every column filled.
    for i, (biz, contact, service, mobile, pan, gstin, rcm, payee, udyam) in enumerate(APPLE_FARMS_VENDORS, start=1):
        slug = _slug(biz)
        ven_id = _one(
            cur,
            """INSERT INTO vendors (society_id,business_name,logo,license,name,photo,service_type,mobile,
                                    service_description,active,pan_number,gstin,rcm_category,state,payee_type,
                                    msme_registered,msme_udyam_number)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (sid, biz, f"logos/{slug}.png", f"licenses/{slug}.pdf", contact, f"photos/{_slug(contact)}.jpg", service,
             mobile, f"{service} services for the society, billed monthly", pan, gstin, rcm, APPLE_FARMS_STATE,
             payee, udyam is not None, udyam))["id"]
        email, password = f"vendor{i}@applefarms.com", f"AppleVendor{i}@2024"
        add_user("vendor", email, password, contact, ven_id)
        logins.append(("vendor", email, password, biz))
    conn.commit()

    # Security guards + logins.
    for i, (name, mobile, shift, salary, penalty) in enumerate(APPLE_FARMS_GUARDS, start=1):
        g_id = _one(
            cur,
            """INSERT INTO security_staff (society_id,name,photo,id_proof,mobile,joining_date,shift,salary_per_shift,
                                           ptl_penalty,active)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE) RETURNING id""",
            (sid, name, f"photos/{_slug(name)}.jpg", f"id_proofs/{_slug(name)}.jpg", mobile, today, shift, salary,
             penalty))["id"]
        email, password = f"guard{i}@applefarms.com", f"AppleGuard{i}@2024"
        add_user("security", email, password, name, g_id)
        logins.append(("security", email, password, f"{shift} shift"))
    conn.commit()

    # Society branding and committee signatures from demo_data/Apple_Farms (people, vendor and document media are
    # produced for every society by complete_master_data below).
    src_dir = REPO_ROOT / "demo_data" / "Apple_Farms"   # SEED_SOCIETIES["apple_farms"]["folder"]
    dest = ASSET_ROOT / str(sid)
    dest.mkdir(parents=True, exist_ok=True)
    def put(rel):
        shutil.copyfile(src_dir / rel, dest / Path(rel).name)
        return Path(rel).name
    for col, rel in (("logo", "apple_farms_logo.png"), ("login_background", "apple_farms_bk.webp"),
                     ("payment_qr", "apple_farms_qr.png"), ("secretary_sign", "secretary_signature.png")):
        cur.execute(f"UPDATE societies SET {col} = %s WHERE id = %s", (put(rel), sid))
    wcm = 0
    for i, (flat, owner, *_r, office) in enumerate(APPLE_FARMS_APARTMENTS, start=1):
        if office == "working_committee_member":
            wcm += 1
            sig = put(f"signatures/committee_{wcm}.png")
        else:
            sig = put(f"signatures/{office}.png")
        cur.execute("UPDATE committee_offices SET signature_image=%s WHERE society_id=%s AND user_id="
                    "(SELECT id FROM users WHERE email=%s) AND status='active'", (sig, sid, owner_email[i]))
    conn.commit()

    seed_events_and_concerns(cur, conn, sid, admin_uid, events=APPLE_FARMS_EVENTS, concerns=APPLE_FARMS_CONCERNS)

    cur.execute("SELECT fn_backfill_undivided_interest(%s)", (sid,))
    # Billing basis from today: 3.00 per sq ft per month for flats, due on the 5th.
    cur.execute(
        """INSERT INTO apt_charges_fines_basis (society_id, apt_id, start_date, end_date, apt_maintenance_rate,
               apt_maintenance_amount, apt_due_day, apt_interest_pct, apt_status, apt_sinking_fund_rate,
               apt_repair_fund_rate, charges_interest)
           VALUES (%s,NULL,%s,NULL,3.0,0,5,NULL,TRUE,0.25,0.25,TRUE)""", (sid, today))
    cur.execute(
        """INSERT INTO ven_charges_fines_basis (society_id, ven_id, start_date, end_date, vendor_1day, vendor_7day,
               vendor_1mth, ven_status) VALUES (%s,NULL,%s,NULL,100,500,2000,TRUE)""", (sid, today))
    conn.commit()
    seed_compliance_settings(cur, conn, sid)
    seed_tds_section_rates(cur, conn, sid)
    seed_account_statutory_mappings(cur, conn, sid)
    seed_society_created_by(cur, conn, sid, admin_uid)
    complete_master_data(cur, conn, sid, "Apple_Farms", admin_uid)

    # The societies columns that need rows created above. DEMO DATA ONLY: the CA-rate and operator confirmations stand
    # in for what a real society does itself, and the certificate is a placeholder PDF hashed the way an uploaded one is.
    gro = _one(cur, """SELECT holder_name, email, phone FROM committee_offices
                        WHERE society_id=%s AND status='active' AND office_code='working_committee_member'
                        ORDER BY id LIMIT 1""", (sid,))
    cert = (b"%PDF-1.4\n% DEMO SEED - NOT A REGISTRATION CERTIFICATE. Replace with the real document.\n"
            b"1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%EOF\n")
    (dest / "registration_certificate.pdf").write_bytes(cert)
    cur.execute(
        """UPDATE societies SET ca_rates_confirmed_at = NOW(), ca_rates_confirmed_by = %s,
                  operator_confirmed_at = NOW(), operator_confirmed_by = %s,
                  grievance_officer_name = %s, grievance_officer_email = %s, grievance_officer_phone = %s,
                  registration_certificate_file = %s, registration_certificate_hash = %s
            WHERE id = %s""",
        (admin_uid, admin_uid, gro["holder_name"], gro["email"], gro["phone"],
         "registration_certificate.pdf", hashlib.sha256(cert).hexdigest(), sid))
    conn.commit()
    empty = [c for c, v in _one(cur, "SELECT * FROM societies WHERE id=%s", (sid,)).items() if v is None]
    print(f"  ✓ societies row complete; columns still NULL: {empty or 'none'}")
    seed_fill_optional_columns(cur, conn, sid, admin_uid)
    # No ledger anchor yet: an empty ledger has nothing to anchor (the app anchors once entries exist).
    reg = _one(cur, "SELECT regime_code FROM society_legal_regime WHERE society_id=%s", (sid,))
    print(f"  ✓ {APPLE_FARMS_NAME}: regime {reg['regime_code'] if reg else 'NONE'}; {len(APPLE_FARMS_APARTMENTS)} apartments, "
          f"{len(APPLE_FARMS_VENDORS)} vendors, {len(APPLE_FARMS_GUARDS)} guards, {seated} committee seats; "
          f"all balances 0.00 as of {today}; no transactions yet")
    for role, email, password, name in APPLE_FARMS_STAFF:
        print(f"    {role:10} {email}  /  {password}")
    for office, (email, password) in APPLE_FARMS_OFFICE_LOGINS.items():
        print(f"    {office:10} {email}  /  {password}")
    print("    (other owners owner{n}@, vendor1-10@, guard1-10@applefarms.com; passwords AppleOwner{n}@2024 / AppleVendor{n}@2024 / AppleGuard{n}@2024)")
    return sid


def _run_seed_unguarded(conn):
    _validate_seed_constants()
    cur = conn.cursor()
    print()
    print("  ┌─────────────────────────────────────────────────────────┐")
    print("  │        Seeding EstateHub demo data (seed.py)         │")
    print("  │        ⚠  BLOCK-COA — requires migration 001 + 002       │")
    print("  └─────────────────────────────────────────────────────────┘")

    seed_legal_reference(cur, conn)     # no-op after migrate.py / reset_database.py; keeps seed.py runnable alone
    society_id = seed_society(cur, conn)
    n = seed_accounts(cur, conn, society_id)
    print(f"  ✓ Accounts: {n} created (skipped existing)")

    seed_master_admin(cur, conn)
    users = seed_users(cur, conn, society_id)
    seed_office_bearers(cur, conn, society_id, users, users["admin@srr.com"]["user_id"])
    seed_rbac_roles(cur, conn)
    seed_images(cur, conn, society_id, users)
    seed_grievance_officer(cur, conn, society_id, users)
    seed_error_case_arrears(cur, conn, society_id, users)
    cur.execute("SELECT fn_backfill_undivided_interest(%s)", (society_id,))   # Act s.5(2): area share until the Declaration % is entered
    conn.commit()

    admin_uid = users["admin@srr.com"]["user_id"]
    apt1_id = users["owner1@srr.com"]["linked_id"]
    apt2_id = users["owner3@srr.com"]["linked_id"]
    security_uid_1 = users["guard1@srr.com"]["user_id"]
    security_lid_1 = users["guard1@srr.com"]["linked_id"]
    security_uid_2 = users["guard2@srr.com"]["user_id"]
    security_lid_2 = users["guard2@srr.com"]["linked_id"]

    seed_brought_forward(cur, conn, society_id, admin_uid)
    if HISTORY_MODE:
        seed_sunrise_history(cur, conn, society_id, admin_uid)
    seed_annex_c_for_society1(cur, conn, society_id)
    seed_primary_bank_account(cur, conn, society_id)
    seed_compliance_settings(cur, conn, society_id)
    seed_tds_section_rates(cur, conn, society_id)
    seed_kpi_rule_links(cur, conn)
    seed_state_compliance_thresholds(cur, conn)
    seed_decision_types(cur, conn)
    seed_statutory_head_catalog(cur, conn)
    seed_account_statutory_mappings(cur, conn, society_id)
    seed_gst_rates(cur, conn)
    seed_demo_adviser_confirmations(cur, conn, society_id)
    seed_society_created_by(cur, conn, society_id, admin_uid)
    seed_admin_created_by(cur, conn, admin_uid)

    seed_events_and_concerns(cur, conn, society_id, admin_uid)

    seed_apt_charge_histories(cur, conn, society_id, {"A-101": apt1_id, "B-202": apt2_id},
                              admin_uid)

    seed_security_roster_and_attendance(cur, conn, society_id, [
        {"user_id": security_uid_1, "linked_id": security_lid_1, "shift": "morning"},
        {"user_id": security_uid_2, "linked_id": security_lid_2, "shift": "night"},
    ], admin_uid)

    seed_simple_assets(cur, conn, society_id, admin_uid)
    seed_instruments_depreciation(cur, conn, society_id, admin_uid)

    seed_deposits(cur, conn, society_id, admin_uid)
    seed_asset_disposals(cur, conn, society_id, admin_uid)

    seed_receipts_and_salary(cur, conn, society_id, admin_uid, security_uid_1, apt1_id, users)
    seed_advance_credit_demo(cur, conn, society_id, apt2_id, admin_uid)
    seed_inter_bank_transfers(cur, conn, society_id, admin_uid)
    seed_expense_permutations(cur, conn, society_id, admin_uid)
    seed_receivable_scenarios(cur, conn, society_id, users)
    seed_historical_receivables(cur, conn, society_id)

    seed_polls(cur, conn, society_id, admin_uid, users)
    complete_master_data(cur, conn, society_id, "Sunrise", admin_uid)

    seed_up_aoa_compliance_data(cur, conn, society_id, admin_uid, apt1_id, apt2_id)
    normalise_bank_leg_narrations(cur, conn, society_id)
    seed_bank_statements(cur, conn, society_id, admin_uid)
    seed_fill_optional_columns(cur, conn, society_id, admin_uid)

    print()
    print("  Seed rule audit:")
    if not audit_seed_invariants(cur, society_id):
        raise RuntimeError("Seed invariant audit failed; refusing to report a successful seed.")

    W = 74
    print()
    print("  ┌" + "─" * W + "┐")
    print("  │" + "  Seed complete!  Login credentials:".ljust(W) + "│")
    print("  ├" + "─" * W + "┤")
    print("  │" + f"  {'master':<12}: {MASTER['email']:<40} {MASTER['password']:<16}".ljust(W) + "│")
    for u in USERS:
        tag = u.get("office") or u.get("user_type") or u["role"]
        tag = {"working_committee_member": "committee"}.get(tag, tag)
        print("  │" + f"  {tag:<12}: {u['email']:<40} {u['password']:<16}".ljust(W) + "│")
    print("  └" + "─" * W + "┘")


def normalise_bank_leg_narrations(cur, conn, society_id: int) -> int:
    """Non-cash bank legs read "Amount Paid - ..." / "Amount Received - ...", never "Cash paid/received - ...".

    A bank, UPI, cheque or card leg is not cash. fn_resolve_bank_leg returns NULL for mode 'cash' (Cash-in-Hand is
    derived, never posted), so every leg that carries these prefixes is a non-cash one. The SQL posting functions
    now write the new wording; this step re-words rows posted by an older estatehub.sql so a re-seed against a
    database that still has the old functions installed is consistent. Runs inside run_seed's guard suspension.
    """
    cur.execute(
        """UPDATE transactions
              SET acc_particulars = CASE
                    WHEN acc_particulars ILIKE 'Cash paid - %%'     THEN 'Amount Paid - '     || substr(acc_particulars, 13)
                    WHEN acc_particulars ILIKE 'Cash received - %%' THEN 'Amount Received - ' || substr(acc_particulars, 17)
                  END
            WHERE society_id = %s
              AND mode <> 'cash'
              AND (acc_particulars ILIKE 'Cash paid - %%' OR acc_particulars ILIKE 'Cash received - %%')""",
        (society_id,))
    n = cur.rowcount
    conn.commit()
    print(f"  ✓ Narration: {n} non-cash bank leg(s) re-worded to 'Amount Paid/Received - ...'")
    return n


def seed_up_aoa_compliance_data(cur, conn, society_id, admin_uid, apt1_id, apt2_id):
    """Seed additional UP AOA compliance data: entrance fees, cashbook signatures,
    tenant records, deposits with investment types, and borrowing approvals."""

    # ── Entrance fees + share capital (bye-laws 4, 5) ────────────────────────────
    # First two owners already admitted; mark their entrance fee and share capital as paid.
    # The names are those of the flats' actual owners in USERS (they were previously two unrelated names).
    _owner = {u["email"]: u["name"] for u in USERS}
    for apt_id, owner_name in [(apt1_id, _owner["owner1@srr.com"]),
                               (apt2_id, _owner["owner3@srr.com"])]:
        cur.execute(
            """INSERT INTO owner_admissions (society_id, apartment_id, admission_date, owner_name,
               entrance_fee, entrance_fee_paid, share_count, share_face_value, share_paid, created_by)
               VALUES (%s, %s, %s, %s, 1000, TRUE, 1, 100, TRUE, %s)
               ON CONFLICT (society_id, apartment_id) DO UPDATE SET
               entrance_fee_paid = EXCLUDED.entrance_fee_paid,
               share_paid = EXCLUDED.share_paid""",
            (society_id, apt_id, date(2026, 4, 1), owner_name, admin_uid))
    print("  ✓ Owner admissions (entrance fee + share capital) seeded")

    # ── Daily cashbook signatures (bye-law 23(f)) ───────────────────────────────
    # Sign the last 5 days of the seed period.
    for i in range(5):
        d = SEED_CUTOFF_DATE - timedelta(days=i)
        cur.execute(
            """INSERT INTO cashbook_signatures (society_id, day, signed_by, signed_at, created_by)
               VALUES (%s, %s, 'Secretary + Board', NOW(), %s)
               ON CONFLICT (society_id, day) DO UPDATE SET
               signed_by = EXCLUDED.signed_by, signed_at = EXCLUDED.signed_at""",
            (society_id, d, admin_uid))
    print("  ✓ Cashbook signatures seeded for last 5 days")

    # ── Tenant records (s.18(2) joint liability) ────────────────────────────────
    cur.execute(
        """INSERT INTO tenants (society_id, apartment_id, tenant_name, tenant_mobile, tenancy_start, is_active, created_by)
           VALUES (%s, %s, 'Arjun Verma', '9876543210', %s, TRUE, %s)
           ON CONFLICT (society_id, apartment_id, tenant_name) DO UPDATE SET
           tenant_mobile = EXCLUDED.tenant_mobile, is_active = TRUE""",
        (society_id, apt1_id, date(2026, 6, 1), admin_uid))
    print("  ✓ Tenant records (s.18(2) joint liability) seeded")

    # ── Deposits with institution_type (bye-law 45) ─────────────────────────────
    # Update existing deposits to have institution_type
    cur.execute(
        "UPDATE deposits SET institution_type = 'coop_bank' WHERE society_id = %s AND institution_type IS NULL",
        (society_id,))
    print("  ✓ Deposit institution types seeded (coop_bank)")

    # ── Borrowing approval tracking (bye-law 44(d)) ─────────────────────────────
    cur.execute(
        """INSERT INTO borrowing_approvals (society_id, loan_source, principal, purpose, ca_approval_ref, ca_approved_on, created_by)
           VALUES (%s, 'bank_loan', 500000, 'corridor repair fund', 'CA/UP/2026-01', %s, %s)
           ON CONFLICT (society_id, loan_source, principal) DO UPDATE SET
           ca_approval_ref = EXCLUDED.ca_approval_ref,
           ca_approved_on = EXCLUDED.ca_approved_on""",
        (society_id, date(2026, 7, 1), admin_uid))
    print("  ✓ Borrowing approval (CA-approved) seeded")

    conn.commit()


_LEDGER_GUARD_TRIGGER = "trg_transactions_immutable"


def _ledger_guard_installed(cur) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = %s "
                "AND tgrelid = 'transactions'::regclass) AS ok", (_LEDGER_GUARD_TRIGGER,))
    return bool(_row_value(cur.fetchone()))


def _row_value(row):
    if row is None:
        return None
    return row["ok"] if hasattr(row, "keys") else row[0]


def run_seed(conn):
    """Seed the demo society, then close `conn` (callers rely on that).

    ER.md A-01 froze posted ledger lines, but several seed steps legitimately
    re-date postings after the SQL posting functions stamp CURRENT_DATE on them
    (_redate_receivable_accruals / _redate_postings_since). Demo data only: the
    immutability trigger is suspended for the seed run, then restored and the
    society's hash chain rebuilt so fn_verify_ledger_chain() is clean. The
    restore is in `finally`, so a failed seed cannot leave the guard switched
    off. Production data never goes through here.
    """
    cur = conn.cursor()
    suspended = _ledger_guard_installed(cur)
    if suspended:
        cur.execute(f"ALTER TABLE transactions DISABLE TRIGGER {_LEDGER_GUARD_TRIGGER}")
        conn.commit()
    seeded = False
    try:
        _run_seed_unguarded(conn)
        seeded = True
    finally:
        try:
            conn.rollback()
            if suspended:
                cur = conn.cursor()
                cur.execute(f"ALTER TABLE transactions ENABLE TRIGGER {_LEDGER_GUARD_TRIGGER}")
                cur.execute("SELECT fn_rebuild_ledger_chain(NULL, TRUE)")
                conn.commit()
            if seeded:
                _seed_ledger_anchor(conn, SOCIETY_ID)
        finally:
            conn.close()


# Societies the seed can create, chosen with --society (default: all of them). Each society's images/documents live in
# demo_data/<folder>/. "sunrise" is built by run_seed() (society 1); the others have a seeder function. Sunrise is also
# where the global reference data (roles, legal regimes, rules) is installed, so when it is NOT selected
# _seed_global_reference() makes sure that data is present and another society can be seeded on its own.
# "history": the society has a prior-financial-year seeder (--history).
DEMO_DATA_DIR = REPO_ROOT / "demo_data"
SEED_SOCIETIES = {
    "sunrise":      {"label": "Sunrise Residency (society 1; FY 2025-26 history with --history)", "folder": "Sunrise",
                     "seeder": None, "id": SOCIETY_ID, "history": True},
    "apple_farms":  {"label": "Apple Farms: active, zero balances today, UP_AOA_2010", "folder": "Apple_Farms",
                     "seeder": seed_apple_farms, "id": APPLE_FARMS_ID, "history": False},
}


def _parse_society_choice(raw) -> list:
    """['apple_farms'] / ['sunrise,apple_farms'] / ['all'] -> validated society keys in seeding order.
    Raises SystemExit on typos."""
    allowed = list(SEED_SOCIETIES)
    keys = []
    for item in raw or []:
        for k in (x.strip().lower().replace("-", "_") for x in item.split(",") if x.strip()):
            if k == "all":
                keys += allowed
            elif k in allowed:
                keys.append(k)
            else:
                raise SystemExit(f"Unknown society '{k}'. Choose from: {', '.join(allowed)}, all (see --list-societies).")
    return [k for k in allowed if k in keys]


def _parse_history_choice(raw, selected) -> list:
    """--history: None -> no history; bare --history -> every selected society that has history data; names -> those,
    validated. Only societies with a history seeder (SEED_SOCIETIES[k]["history"]) can take it."""
    if raw is None:
        return []
    capable = [k for k, v in SEED_SOCIETIES.items() if v["history"]]
    if not raw:
        chosen = [k for k in selected if k in capable]
        if not chosen:
            raise SystemExit(f"--history: none of the selected societies has history data (only {', '.join(capable)}).")
        return chosen
    chosen = _parse_society_choice(raw)
    bad = [k for k in chosen if k not in capable]
    if bad:
        raise SystemExit(f"--history: no history data is defined for {', '.join(bad)} (only {', '.join(capable)}).")
    absent = [k for k in chosen if k not in selected]
    if absent:
        raise SystemExit(f"--history {', '.join(absent)}: that society is not being seeded; add it to --society.")
    return chosen


def _check_demo_files(keys):
    """Every selected society's demo_data folder must exist before anything is written."""
    for k in keys:
        folder = SEED_SOCIETIES[k]["folder"]
        if folder and not (DEMO_DATA_DIR / folder).is_dir():
            raise SystemExit(f"demo_data/{folder}/ is missing - the files for '{k}' must be present there.")


def _seed_global_reference(conn):
    """The platform-wide reference data run_seed() installs alongside Sunrise (legal catalogue, master admin, RBAC
    roles, KPI links, state thresholds, decision types, statutory heads). Every step is idempotent, so this is safe on
    a database that already has it. Used when Sunrise is not being seeded, so that another society can be seeded
    alone. seed_gst_rates is left out on purpose: it writes a row for society 1."""
    cur = conn.cursor()
    seed_legal_reference(cur, conn)
    seed_master_admin(cur, conn)
    seed_rbac_roles(cur, conn)
    seed_kpi_rule_links(cur, conn)
    seed_state_compliance_thresholds(cur, conn)
    seed_decision_types(cur, conn)
    seed_statutory_head_catalog(cur, conn)
    conn.commit()
    print("  ✓ Global reference data present (Sunrise not selected)")


def _society_tables(cur) -> list:
    """Every base table in `public` that carries a society_id column."""
    cur.execute("""SELECT c.table_name FROM information_schema.columns c
                     JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                    WHERE c.table_schema = 'public' AND c.column_name = 'society_id' AND t.table_type = 'BASE TABLE'
                    ORDER BY c.table_name""")
    return [r["table_name"] for r in cur.fetchall()]


def _wipe_society(conn, sid: int):
    """Delete society `sid` and every row that belongs to it, in ONE transaction: it all goes or nothing does.

    Tables are found from the schema (every table with a society_id column), so a new table is covered without editing
    this function. User triggers (the immutable-ledger and source guards) are switched off on those tables for the
    delete only; foreign-key actions still run. Tables that a foreign key blocks are retried after the ones that
    depend on them. Demo data only: this deletes ledger rows and audit events too."""
    from psycopg2 import errors as pg_errors
    cur = conn.cursor()
    tables = _society_tables(cur)
    touched = tables + ["societies"]
    # Only tables that actually carry a user trigger need the ALTER (each ALTER takes a table lock that a running app
    # can block), so lock as little as possible.
    cur.execute("""SELECT DISTINCT c.relname FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND NOT g.tgisinternal AND c.relname = ANY(%s)""", (touched,))
    guarded = sorted(r["relname"] for r in cur.fetchall())
    try:
        cur.execute("SET LOCAL lock_timeout = '45s'")
        for t in guarded:
            cur.execute(f'ALTER TABLE "{t}" DISABLE TRIGGER USER')
        # societies.primary_bank_account_id -> accounts, and accounts -> societies: break the loop before deleting.
        cur.execute("UPDATE societies SET primary_bank_account_id = NULL WHERE id = %s", (sid,))
        pending = list(tables)
        while pending:
            stuck = []
            for t in pending:
                cur.execute("SAVEPOINT wipe")
                try:
                    cur.execute(f'DELETE FROM "{t}" WHERE society_id = %s', (sid,))
                    cur.execute("RELEASE SAVEPOINT wipe")
                except (pg_errors.ForeignKeyViolation, pg_errors.NotNullViolation):
                    # NotNull: a composite ON DELETE SET NULL key (e.g. bank_statement_lines -> accounts) would also
                    # null its society_id; the child table is deleted first on the retry.
                    cur.execute("ROLLBACK TO SAVEPOINT wipe")
                    stuck.append(t)
            if len(stuck) == len(pending):
                raise RuntimeError(f"could not delete society {sid}: a foreign key still blocks {', '.join(stuck)}")
            pending = stuck
        cur.execute("DELETE FROM societies WHERE id = %s", (sid,))
        for t in guarded:
            cur.execute(f'ALTER TABLE "{t}" ENABLE TRIGGER USER')
        conn.commit()
    except pg_errors.LockNotAvailable:
        conn.rollback()
        _report_lock_blockers(conn)
        raise SystemExit("Nothing was deleted. Stop the app / close those sessions (or wait for them to finish) and re-run.")
    except Exception:
        conn.rollback()         # DDL is transactional in PostgreSQL: the triggers come back exactly as they were
        raise


def _report_lock_blockers(conn):
    """Print the other sessions on this database (the likely holders of the lock the wipe was waiting for)."""
    cur = conn.cursor()
    cur.execute("""SELECT pid, usename, COALESCE(NULLIF(application_name, ''), '-') AS app, state,
                          COALESCE(now() - xact_start, interval '0') AS xact_age, LEFT(query, 70) AS query
                     FROM pg_stat_activity
                    WHERE datname = current_database() AND pid <> pg_backend_pid()
                      AND (xact_start IS NOT NULL OR state <> 'idle')
                    ORDER BY xact_start NULLS LAST""")
    rows = cur.fetchall()
    print("\n  ✗ Timed out waiting for a table lock. Other sessions that are in a transaction or busy:")
    for r in rows:
        print(f"    pid {r['pid']:>6}  {r['usename']}  app={r['app']}  {r['state']}  open {str(r['xact_age']).split('.')[0]}  {r['query']!r}")
    if not rows:
        print("    (none visible - another user's session may be hidden from this login)")
    print("  An 'idle in transaction' session with a long age is usually a stuck earlier run. To end one yourself:\n"
          "      SELECT pg_terminate_backend(<pid>);")
    conn.rollback()


def _overwrite_societies(conn, selected, assume_yes: bool):
    """--overwrite: delete each selected society that already exists (after one confirmation) so the seed rebuilds it."""
    cur = conn.cursor()
    ids = [SEED_SOCIETIES[k]["id"] for k in selected]
    cur.execute("SELECT id, name FROM societies WHERE id = ANY(%s) ORDER BY id", (ids,))
    found = cur.fetchall()
    if not found:
        print("  · --overwrite: none of the selected societies exists yet — nothing to delete.")
        return
    print(f"\n  ⚠  --overwrite will DELETE these societies and ALL their data on {describe_target()}:")
    for r in found:
        print(f"       society {r['id']}: {r['name']}")
    if not assume_yes:
        if not sys.stdin.isatty():
            raise SystemExit("--overwrite deletes data: pass --yes to confirm when not running from a terminal.")
        if input("  Type OVERWRITE to continue: ").strip() != "OVERWRITE":
            raise SystemExit("Cancelled — nothing was deleted.")
    for r in found:
        _wipe_society(conn, r["id"])
        print(f"  ✓ Society {r['id']} ({r['name']}) deleted")


def _ask(prompt: str, default: str = "") -> str:
    ans = input(f"  {prompt}{f' [{default}]' if default else ''}: ").strip()
    return ans or default


def _prompt_choices(args):
    """-i/--interactive: ask which societies to seed, whether to overwrite, and whether to add history."""
    print("\n  Societies:")
    keys = list(SEED_SOCIETIES)
    for n, k in enumerate(keys, start=1):
        print(f"    {n}) {k:12} {SEED_SOCIETIES[k]['label']}")
    raw = _ask("Seed which? numbers or names, comma-separated, or 'all'", "all")
    chosen = [keys[int(x) - 1] if x.isdigit() and 0 < int(x) <= len(keys) else x
              for x in (s.strip() for s in raw.split(",")) if x]
    args.society = [",".join(chosen)]
    args.overwrite = _ask("Overwrite them if they already exist? (deletes their data) y/N", "n").lower().startswith("y")
    capable = [k for k in _parse_society_choice(args.society) if SEED_SOCIETIES[k]["history"]]
    if capable and _ask(f"Add prior-year history for {', '.join(capable)}? y/N", "n").lower().startswith("y"):
        args.history = []


def write_demo_bank_files(keys):
    """Bank statements built from each seeded society's own ledger, for the Reconciliation upload."""
    df = _load_demo_files()
    conn = get_conn()
    try:
        cur = conn.cursor()
        n = 0
        if "sunrise" in keys:
            fy_next = date(SEED_FY + 1, 4, 1)
            n += df.export_bank_statements(
                cur, SOCIETY_ID, SOCIETY["name"], "Sunrise", [(1311, "SBI", "SBI-00001311"), (1312, "ICICI", "ICICI-00001312")],
                [(f"FY{SEED_FY}-{str(SEED_FY + 1)[2:]}", SEED_FY_START, fy_next)], lambda a, d: _bf_amount(a))
            if HISTORY_MODE:
                n += df.export_bank_statements(
                    cur, SOCIETY_ID, SOCIETY["name"], "Sunrise", [(1311, "SBI", "SBI-00001311")],
                    [(f"FY{HISTORY_FY}-{str(HISTORY_FY + 1)[2:]}", HISTORY_CALC_START, HISTORY_CONTROL)],
                    lambda a, d: _bf_amount(a))
        if "apple_farms" in keys:
            t = date.today()
            y = t.year if t.month >= 4 else t.year - 1
            n += df.export_bank_statements(
                cur, APPLE_FARMS_ID, APPLE_FARMS_NAME, "Apple_Farms", [(1311, "SBI", "SBI-00002311")],
                [(f"FY{y}-{str(y + 1)[2:]}", date(y, 4, 1), date(y + 1, 4, 1))], lambda a, d: 0)
        print(f"  ✓ Wrote {n} bank statement file pair(s) (xlsx + pdf) under demo_data/<society>/bank_statements/")
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="EstateHub demo data seed")
    parser.add_argument("--society", action="append", metavar="NAME[,NAME]",
                        help="seed ONLY these societies: " + ", ".join(SEED_SOCIETIES) + ", or all (default: all)")
    parser.add_argument("--overwrite", action="store_true",
                        help="first DELETE each selected society that already exists (all its data), then seed it afresh")
    parser.add_argument("--yes", "-y", action="store_true", help="do not ask before --overwrite deletes anything")
    parser.add_argument("--history", nargs="*", metavar="NAME",
                        help="add prior-year history. Bare --history = every selected society that has it (only "
                             "sunrise: FY 2025-26, calc start 1-Apr-2025, a bank statement posted through Historical "
                             "Upload; without it Sunrise starts at its 1-Apr-2026 brought-forward date)")
    parser.add_argument("--interactive", "-i", action="store_true",
                        help="ask which societies, whether to overwrite and whether to add history")
    parser.add_argument("--write-demo-files", action="store_true",
                        help="after seeding, (re)write the generated bank statements (xlsx + pdf) into demo_data/")
    parser.add_argument("--list-societies", action="store_true", help="list the seedable societies and exit")
    parser.add_argument("--apple-farms", action="store_true", help="also seed Apple Farms (same as adding apple_farms to --society)")
    args = parser.parse_args()
    if args.list_societies:
        for k, v in SEED_SOCIETIES.items():
            where = f"demo_data/{v['folder']}/" if v["folder"] else "(no files)"
            hist = "history" if v["history"] else ""
            print(f"  {k:13} id={v['id']}  {where:26} {hist:8} {v['label']}")
        return
    if args.interactive:
        _prompt_choices(args)
    # Default: every society. --society names exactly the ones to seed (sunrise is no longer implied).
    selected = _parse_society_choice(args.society) if args.society else list(SEED_SOCIETIES)
    if args.apple_farms and "apple_farms" not in selected:
        selected = _parse_society_choice([",".join([*selected, "apple_farms"])])
    history = _parse_history_choice(args.history, selected)
    global HISTORY_MODE
    HISTORY_MODE = "sunrise" in history
    _check_demo_files(selected)
    print(f"  Seeding: {', '.join(selected)}" + (f"  | overwrite" if args.overwrite else "")
          + (f"  | history: {', '.join(history)}" if history else ""))
    conn = get_conn()
    print(f"  ✓ Connected to {describe_target()}")
    if args.overwrite:
        _overwrite_societies(conn, selected, args.yes)
    if "sunrise" in selected:
        run_seed(conn)                  # closes `conn`
    else:
        try:
            _seed_global_reference(conn)
        finally:
            conn.close()
    for k in selected:
        seeder = SEED_SOCIETIES[k]["seeder"]
        if not seeder:
            continue
        conn = get_conn()
        try:
            seeder(conn.cursor(), conn)
        finally:
            conn.close()
    if args.write_demo_files:
        write_demo_bank_files(selected)


if __name__ == "__main__":
    main()
