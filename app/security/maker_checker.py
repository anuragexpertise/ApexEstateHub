# app/security/maker_checker.py
"""
Maker / checker policy for EstateHub (UP_AOA_2010 default), as ONE reviewed table. Pure: no database, no Flask.

Who may CHECK (verify / approve) what somebody else MADE:

  FINANCIAL (receipt / expense, creation / reversal)
      receipts: Owner / Security -> Accountant or Core; Accountant -> Treasurer or Core;
                President / Secretary / Treasurer -> none on creation, two other Core seats on reversal;
                System -> none
      expenses: Security / Supervisor -> Accountant; Accountant -> Treasurer or Core;
                President / Secretary / Treasurer -> two other Core seats (create and reverse); System -> none
  NON-FINANCIAL (any other activity)
      maker Owner / Vendor / Security / Staff -> checker Supervisor
      maker Supervisor                         -> checker Secretary or Core
      maker Accountant                         -> checker Treasurer or Core
      maker President / Secretary / Treasurer  -> TWO other Core officers must sign (distinct seats)

  Core = any of President, Secretary, Treasurer (the three statutory offices).
  Accountant is subordinate to the Treasurer and Supervisor to the Secretary: when the primary checker is not
  available (nobody holds the role) the work escalates to the superior, never sideways and never to the maker.
  Vice-President acts as President, and Joint Secretary as Secretary, ONLY while the principal is absent (seat
  vacant, declared absent or on leave); while the principal is present the deputy is an ordinary committee member.
  A person who is absent (on leave) holds no seat at all until back: they cannot sign for themselves.
  The society's own admin login (no seat of its own) is EQUIVALENT to the President once a President is seated: it has
  every power of the President, and counts as the same seat (never as a second signee next to the President).
  A maker never checks their own entry, whatever else they hold.

Completions of the spec (all pure, all tested):
  * amount escalation   - a financial expense, or any financial reversal, above the society's threshold needs
                          `policy.min_signers` distinct Core seats whoever made it (expense_approval ladder).
  * zero-signee rules   - 'no checker' is an explicit row (signees 0), not a silent denial.
  * same-flat conflict  - nobody checks an entry for their own flat or from their own household.
  * quorum              - `signee_seats_available()` says whether enough Core seats exist; when not, the caller must
                          take the ratification path (general body within 90 days), never sign the maker's own seat.
  * absence             - `absent_offices()` = vacant seats plus declared absences; deputies stand in only then.
  * reversal            - `reversal_error()` / `reversal_kind()`: a confirmed entry is reversed by a CONTRA entry that
                          links the original and carries a reason; a pending one is voided; nothing is deleted.
  * staleness           - `is_stale()`: an approval request left unactioned escalates after `STALE_DAYS`.
  * segregation         - `sod_conflicts()`: one person may not create the vendor, approve the bill and release the pay.

The table is the specification; callers ask `may_check()` / `evaluate()`. app/services/maker_checker_service.py builds
the Actors from the database and database/estatehub.sql (fn_mc_*) enforces the same rules next to the data.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

# ── actors ───────────────────────────────────────────────────────────────────
OWNER, VENDOR, SECURITY, STAFF = "owner", "vendor", "security", "staff"
ACCOUNTANT, SUPERVISOR, SYSTEM = "accountant", "supervisor", "system"
# Offices (committee_offices.office_code)
PRESIDENT, VICE_PRESIDENT = "president", "vice_president"
SECRETARY, JOINT_SECRETARY = "secretary", "joint_secretary"
TREASURER, WORKING_MEMBER = "treasurer", "working_committee_member"

CORE_OFFICES = frozenset({PRESIDENT, SECRETARY, TREASURER})
ALL_OFFICES = frozenset({PRESIDENT, VICE_PRESIDENT, SECRETARY, JOINT_SECRETARY, TREASURER, WORKING_MEMBER})
# deputy office -> the office it stands in for while that office is absent
DEPUTY_OF = {VICE_PRESIDENT: PRESIDENT, JOINT_SECRETARY: SECRETARY}
# subordinate function -> the office it answers to (the escalation path)
SUBORDINATE_TO = {ACCOUNTANT: TREASURER, SUPERVISOR: SECRETARY}

FINANCIAL, NON_FINANCIAL = "financial", "non_financial"
RECEIPT, EXPENSE, ANY = "receipt", "expense", "any"
CREATE, REVERSE = "create", "reverse"

# Checker classes used in the table.
CORE = "core"  # any of President / Secretary / Treasurer


@dataclass(frozen=True)
class Rule:
    domain: str                 # FINANCIAL | NON_FINANCIAL
    activity: str               # RECEIPT | EXPENSE | ANY
    action: str                 # CREATE | REVERSE | ANY
    makers: frozenset
    checkers: frozenset         # function names (ACCOUNTANT, SUPERVISOR), offices, or CORE
    signees: int = 1            # how many distinct checkers must sign


CORE_MAKER = "core_officer"   # President / Secretary / Treasurer acting as the office (Actor.function None)


def _r(domain, activity, action, makers, checkers, signees=1) -> Rule:
    return Rule(domain, activity, action, frozenset(makers), frozenset(checkers), signees)


_BOTH = (CREATE, REVERSE)
NONE = ()   # no checker: posts at once (signees=0)
RULES: tuple[Rule, ...] = tuple(
    # ── receipts ──
    # front line (parking, breakage / other fines, event tickets): the Accountant or any Core officer checks
    [_r(FINANCIAL, RECEIPT, a, (OWNER, SECURITY), (ACCOUNTANT, CORE)) for a in _BOTH]
    # the Accountant's own receipts (e.g. NOC issued): Treasurer or Core checks
    + [_r(FINANCIAL, RECEIPT, a, (ACCOUNTANT,), (TREASURER, CORE)) for a in _BOTH]
    # an officer's receipts (e.g. fines): creation needs no checker, reversal needs two other Core seats
    + [_r(FINANCIAL, RECEIPT, CREATE, (CORE_MAKER,), NONE, signees=0),
       _r(FINANCIAL, RECEIPT, REVERSE, (CORE_MAKER,), (CORE,), signees=2)]
    # programmed by the application (e.g. maintenance dues): no checker
    + [_r(FINANCIAL, RECEIPT, a, (SYSTEM,), NONE, signees=0) for a in _BOTH]
    # ── expenses ──
    + [_r(FINANCIAL, EXPENSE, a, (SECURITY, SUPERVISOR), (ACCOUNTANT,)) for a in _BOTH]
    + [_r(FINANCIAL, EXPENSE, a, (ACCOUNTANT,), (TREASURER, CORE)) for a in _BOTH]
    # an officer's expenses (buying assets, deposits): two other Core seats
    + [_r(FINANCIAL, EXPENSE, a, (CORE_MAKER,), (CORE,), signees=2) for a in _BOTH]
    # programmed by the application (salaries, admin callbacks): no checker
    + [_r(FINANCIAL, EXPENSE, a, (SYSTEM,), NONE, signees=0) for a in _BOTH]
    # ── non-financial ──
    + [_r(NON_FINANCIAL, ANY, ANY, (OWNER, VENDOR, SECURITY, STAFF), (SUPERVISOR,)),
       _r(NON_FINANCIAL, ANY, ANY, (SUPERVISOR,), (SECRETARY, CORE)),
       _r(NON_FINANCIAL, ANY, ANY, (ACCOUNTANT,), (TREASURER, CORE)),
       _r(NON_FINANCIAL, ANY, ANY, (CORE_MAKER,), (CORE,), signees=2)]
)


@dataclass(frozen=True)
class Policy:
    """The society's expense_approval_policy: above `threshold` the work needs `min_signers` distinct Core seats."""
    threshold: Decimal = Decimal(20000)
    min_signers: int = 2


@dataclass(frozen=True)
class Actor:
    """Who is acting. `function` is the working role (owner, accountant, supervisor, ...); `offices` are the committee
    seats held TODAY (committee_service.serving_office_codes). A person may be an owner AND hold offices."""
    user_id: int | None
    function: str | None = None
    offices: frozenset = field(default_factory=frozenset)
    society_admin: bool = False   # the society's own admin login: holds no seat, equals the President once seated
    apartment_id: int | None = None   # the flat this login belongs to (conflict of interest: same flat never checks)
    on_leave: frozenset = field(default_factory=frozenset)   # held seats this person has on leave: they cannot sign for them

    def __post_init__(self):
        object.__setattr__(self, "offices", frozenset(self.offices or ()) & ALL_OFFICES)
        object.__setattr__(self, "on_leave", frozenset(self.on_leave or ()) & self.offices)


# ── deputies ─────────────────────────────────────────────────────────────────
def effective_offices(offices, absent=frozenset(), on_leave=frozenset()) -> frozenset:
    """Seats this person may act under today: their own, EXCEPT a seat they have on leave or whose office is declared
    absent (an absent person cannot sign), plus the principal's seat for a deputy who is in office himself while the
    principal is absent. `absent` = offices whose holder is absent or whose seat is vacant."""
    held = frozenset(offices or ()) & ALL_OFFICES
    active = held - frozenset(on_leave or ()) - frozenset(absent or ())
    out = set(active)
    for deputy, principal in DEPUTY_OF.items():
        if deputy in active and principal in absent and principal not in active:
            out.add(principal)
    return frozenset(out)


def _eff(actor: Actor, absent=frozenset(), president_seated: bool = True) -> frozenset:
    eff = effective_offices(actor.offices, absent, actor.on_leave)
    if actor.society_admin and president_seated and not actor.offices and PRESIDENT not in absent:
        eff = eff | {PRESIDENT}
    return eff


def is_core(actor: Actor, absent=frozenset(), president_seated: bool = True) -> bool:
    return bool(_eff(actor, absent, president_seated) & CORE_OFFICES)


# ── the table ────────────────────────────────────────────────────────────────
def _maker_class(maker: Actor, domain: str = NON_FINANCIAL) -> str | None:
    if maker.function in (OWNER, VENDOR, SECURITY, STAFF, ACCOUNTANT, SUPERVISOR, SYSTEM):
        return maker.function
    # An officer acting AS the office (no other function) is a Core maker, in both tables.
    if maker.function is None and _eff(maker) & CORE_OFFICES:
        return CORE_MAKER
    return None


def rule_for(domain: str, activity: str, action: str, maker: Actor) -> Rule | None:
    mc = _maker_class(maker, domain)
    for rule in RULES:
        if (rule.domain == domain and rule.activity in (activity, ANY) and rule.action in (action, ANY)
                and mc in rule.makers):
            return rule
    return None


def effective_rule(domain: str, activity: str, action: str, maker: Actor, amount=None,
                   policy: Policy | None = None) -> Rule | None:
    """The table's row, tightened by the amount ladder: a financial expense, or any financial reversal, above the
    society's threshold needs `policy.min_signers` distinct Core seats, whoever made it. Rows that already ask for
    that many signees, and rows with no checker at all (System), are left alone: an automatic posting is
    pre-authorised by the rule that schedules it."""
    rule = rule_for(domain, activity, action, maker)
    if rule is None or domain != FINANCIAL or amount is None or policy is None:
        return rule
    if _maker_class(maker, domain) == SYSTEM:
        return rule
    if (activity == EXPENSE or action == REVERSE) and Decimal(str(amount)) > Decimal(str(policy.threshold)):
        need = max(rule.signees, int(policy.min_signers))
        if need > rule.signees or rule.checkers != frozenset({CORE}):
            return replace(rule, checkers=frozenset({CORE}), signees=need)
    return rule


def _satisfies(checker: Actor, wanted: frozenset, absent, president_seated: bool = True) -> bool:
    eff = _eff(checker, absent, president_seated)
    for w in wanted:
        if w == CORE and eff & CORE_OFFICES:
            return True
        if w in ALL_OFFICES and w in eff:
            return True
        if w in (ACCOUNTANT, SUPERVISOR) and checker.function == w:
            return True
    return False


def checkers_for(domain: str, activity: str, action: str, maker: Actor) -> frozenset:
    """The checker classes the table names for this maker (empty for a 'no checker' row AND when the table has no
    rule at all; `needs_checker()` tells the two apart)."""
    rule = rule_for(domain, activity, action, maker)
    return rule.checkers if rule else frozenset()


def needs_checker(domain: str, activity: str, action: str, maker: Actor, amount=None,
                  policy: Policy | None = None) -> bool | None:
    """True: somebody must check. False: the table says NO checker (posts at once). None: no rule (deny)."""
    rule = effective_rule(domain, activity, action, maker, amount, policy)
    return None if rule is None else rule.signees > 0


def may_check(domain: str, activity: str, action: str, maker: Actor, checker: Actor, *,
              absent=frozenset(), primary_available: bool = True, amount=None, policy: Policy | None = None,
              subject_apartment_id: int | None = None, president_seated: bool = True,
              stale: bool = False) -> bool:
    """May `checker` verify what `maker` made?

    A maker never checks their own entry, nor does anybody from the maker's flat, nor from the flat the entry is for.
    When the table's checker is the Accountant or Supervisor and nobody holds that role (`primary_available` False),
    the superior (Treasurer / Core for the Accountant's work, Secretary / Core for the Supervisor's) may check
    instead: escalation goes UP, never sideways. A 'no checker' row has no checker: nobody may 'check' it."""
    if maker.user_id is not None and maker.user_id == checker.user_id:
        return False
    if checker.apartment_id is not None and checker.apartment_id in (maker.apartment_id, subject_apartment_id):
        return False
    rule = effective_rule(domain, activity, action, maker, amount, policy)
    if rule is None or rule.signees == 0:
        return False
    if rule.signees > 1:
        # the maker's own seat can never sign for them, even from a second login (the admin login of a President)
        if _eff(maker, absent, president_seated) & _eff(checker, absent, president_seated) & CORE_OFFICES:
            return False
    if _satisfies(checker, rule.checkers, absent, president_seated):
        return True
    if stale and _eff(checker, absent, president_seated) & CORE_OFFICES:
        # a request left unactioned for STALE_DAYS widens UP to any Core seat (never sideways, never to the maker's
        # own flat or seat - those were refused above). Mirrors fn_mc_reversal_check_error.
        return True
    if not primary_available:
        for fn, boss in SUBORDINATE_TO.items():
            if fn in rule.checkers and _satisfies(checker, frozenset({boss, CORE}), absent, president_seated):
                return True
    return False


def _distinct_seats(valid, absent, president_seated=True) -> int:
    """How many different Core seats these (already valid) signers fill. One person counts once, however many
    offices they hold; the President's login and the society admin login are one seat."""
    seats: set = set()
    people: set = set()
    for signer in valid:
        if signer.user_id is not None and signer.user_id in people:
            continue
        for office in sorted(_eff(signer, absent, president_seated) & CORE_OFFICES):
            if office not in seats:
                seats.add(office)
                if signer.user_id is not None:
                    people.add(signer.user_id)
                break
    return len(seats)


def signoff_complete(domain: str, activity: str, action: str, maker: Actor, signers, *,
                     absent=frozenset(), primary_available: bool = True, amount=None,
                     policy: Policy | None = None, subject_apartment_id: int | None = None,
                     president_seated: bool = True) -> bool:
    """True when enough DISTINCT checkers have signed (always True for a 'no checker' row). For the two-signee rule
    (an officer as maker, or an amount above the ladder) the signers must hold two different Core seats, neither the
    maker's."""
    rule = effective_rule(domain, activity, action, maker, amount, policy)
    if rule is None:
        return False
    if rule.signees == 0:
        return True
    valid = [s for s in signers if may_check(domain, activity, action, maker, s, absent=absent,
                                             primary_available=primary_available, amount=amount, policy=policy,
                                             subject_apartment_id=subject_apartment_id,
                                             president_seated=president_seated)]
    if rule.signees <= 1:
        return bool(valid)
    return _distinct_seats(valid, absent, president_seated) >= rule.signees


# ── one verdict for the callers ──────────────────────────────────────────────
AUTO, PENDING, APPROVED, DENIED = "auto", "pending", "approved", "denied"


@dataclass(frozen=True)
class Verdict:
    state: str                      # AUTO (no checker) | PENDING | APPROVED | DENIED (no rule)
    needed: int                     # distinct checkers the row asks for
    have: int                       # distinct valid checkers so far
    checkers: frozenset             # checker classes the row names
    reason: str = ""


def evaluate(domain: str, activity: str, action: str, maker: Actor, signers=(), *, absent=frozenset(),
             primary_available: bool = True, amount=None, policy: Policy | None = None,
             subject_apartment_id: int | None = None, president_seated: bool = True) -> Verdict:
    """Where does this entry stand? The one call the service and the tests use."""
    rule = effective_rule(domain, activity, action, maker, amount, policy)
    if rule is None:
        return Verdict(DENIED, 0, 0, frozenset(), "the maker/checker table has no row for this maker and activity")
    if rule.signees == 0:
        return Verdict(AUTO, 0, 0, rule.checkers, "no checker is required")
    kw = dict(absent=absent, primary_available=primary_available, amount=amount, policy=policy,
              subject_apartment_id=subject_apartment_id, president_seated=president_seated)
    valid = [s for s in signers if may_check(domain, activity, action, maker, s, **kw)]
    have = _distinct_seats(valid, absent, president_seated) if rule.signees > 1 else (1 if valid else 0)
    if have >= rule.signees:
        return Verdict(APPROVED, rule.signees, have, rule.checkers)
    why = (f"{rule.signees} different Core seats must sign; {have} so far" if rule.signees > 1
           else "a checker has not yet verified this")
    return Verdict(PENDING, rule.signees, have, rule.checkers, why)


# ── quorum, absence, staleness ───────────────────────────────────────────────
def signee_seats_available(maker: Actor, seated, *, absent=frozenset(), needed: int = 2,
                           president_seated: bool = True) -> bool:
    """Are there enough Core seats, other than the maker's, to give `needed` signatures? A deputy standing in for an
    absent principal fills the principal's seat. When this is False the caller must take the ratification path
    (general body within 90 days): the maker's own seat may never be borrowed."""
    seated = frozenset(seated or ()) & ALL_OFFICES
    seats = set(seated & CORE_OFFICES) - set(absent)           # a principal who is absent cannot sign
    seats |= {pr for dep, pr in DEPUTY_OF.items() if dep in seated and dep not in absent and pr in absent}
    seats -= _eff(maker, absent, president_seated) & CORE_OFFICES
    return len(seats) >= needed


def absent_offices(seated, declared=(), asof: date | None = None) -> frozenset:
    """Offices whose holder cannot act today: the seat is vacant, or a declared absence (office, start, end) covers
    `asof` (end None = until further notice). Deputies stand in only for these."""
    asof = asof or date.today()
    seated = frozenset(seated or ()) & ALL_OFFICES
    out = set(ALL_OFFICES - seated)
    for office, start, end in declared or ():
        if office in ALL_OFFICES and (start is None or start <= asof) and (end is None or end >= asof):
            out.add(office)
    return frozenset(out)


STALE_DAYS = 7


def is_stale(requested_at: datetime, now: datetime, max_days: int = STALE_DAYS) -> bool:
    """An approval request nobody actioned for `max_days`: it escalates up (never sideways) and is flagged."""
    return now - requested_at > timedelta(days=max_days)


# ── reversal: contra entry, never a delete ───────────────────────────────────
MIN_REASON = 10


def reversal_kind(status: str) -> str | None:
    """'void' for a pending entry (nothing was posted), 'contra' for a confirmed one (a dated reversal journal that
    links the original), None when it cannot be reversed."""
    return {"pending": "void", "confirmed": "contra"}.get(status)


def reversal_error(*, status: str, reason: str = "", reconciled: bool = False, fy_locked: bool = False,
                   already_reversed: bool = False) -> str | None:
    if status == "cancelled" or already_reversed:
        return "this entry is already reversed"
    if reversal_kind(status) is None:
        return f"a {status} entry cannot be reversed"
    if len((reason or "").strip()) < MIN_REASON:
        return f"give a reason of at least {MIN_REASON} characters"
    if reconciled:
        return "it is matched to a bank statement line: undo the bank reconciliation first"
    if status == "confirmed" and fy_locked:
        return "today's period is locked: a reversal journal cannot be dated in it"
    return None


# ── segregation of duties (vendor -> bill -> payment) ────────────────────────
SOD_STEPS = ("vendor_create", "invoice_approve", "payment_release")


def sod_conflicts(user_by_step, strict: bool = False) -> list[str]:
    """One person must not run the whole procure-to-pay chain. Default: nobody does all three steps; strict: nobody
    does any two (for societies large enough to staff it)."""
    by_user: dict = {}
    for step in SOD_STEPS:
        uid = (user_by_step or {}).get(step)
        if uid is not None:
            by_user.setdefault(uid, []).append(step)
    limit = 2 if strict else 3
    return [f"user {uid} performs {', '.join(steps)}" for uid, steps in by_user.items() if len(steps) >= limit]


# ── committee polls and the Admin portal ─────────────────────────────────────
def may_vote_committee_poll(actor: Actor) -> bool:
    """Board-meeting / Working-Committee polls are open to every sitting committee member (any of the six seats)."""
    return bool(actor.offices)


def landing_portal(offices) -> str:
    """Portal a login opens on after sign-in: a core officer (President / Secretary / Treasurer) lands on the Admin
    portal, reached AS their office; everybody else (including VP / JS / working members, whose Admin access is a
    deputy's, not a seat's own) lands on the Owner portal. The society admin login that onboarded the society has no
    seat of its own: it is not an office, and the President takes over once seated."""
    return "admin" if frozenset(offices or ()) & CORE_OFFICES else "owner"


def acting_title(offices, absent=frozenset()) -> str | None:
    """The title shown in the Admin portal: highest effective seat, President first."""
    eff = effective_offices(offices, absent)
    for code in (PRESIDENT, SECRETARY, TREASURER, VICE_PRESIDENT, JOINT_SECRETARY, WORKING_MEMBER):
        if code in eff:
            return code
    return None


# Where today's enforcement differs from the table above (verified against the code in this commit).
KNOWN_DIVERGENCES = (
    # ── now enforced (fn_mc_* in database/estatehub.sql; app/services/maker_checker_service.py) ──
    # FINANCIAL receipts and expenses: checker class, several Core seats, deputies for an absent principal, nobody from
    # the maker's flat, and reversal only through an approved request (trigger trg_mc_reversal_required). The list
    # screen asks for a reason (form_reverse_entry) and the checker signs in To Do with a password
    # (maker_checker_service.approve_reversal). A request older than STALE_DAYS widens to any Core seat
    # (fn_mc_reversal_check_error) and a daily scheduler job flags it (fn_mc_flag_stale_reversals).
    # Non-financial checks: engine in SQL (mc_checks, fn_mc_check_open / fn_mc_check_decide), surfaced in To Do; closing a
    # concern asks for one (loaders.close_concern). Committee-only polls (polls.open_to = 'committee') are enforced when
    # voting and counting and hidden from non-members (fn_poll_visible_to). Core officers land on the Admin portal.
    # A checker's signature needs a one-use password proof the database consumes (mc_signature_proofs). The To Do card
    # is on the Accountant and Supervisor dashboards. Vendor enrol / bill approval / payment release are recorded by
    # triggers (sod_step_log) and one person doing all three for a vendor is flagged (SOD_CONFLICT).
    # ── still different from the table ──
    "Only concern closure asks for a non-financial check. Other activities (publishing a notice, changing a rule, ...) "
    "are not wired in yet: the engine, task and executor hook (run_approved_check) are ready for them.",
    "Payables, fund withdrawals, asset / deposit disposals and event tickets keep their own approval rules "
    "(expense_approval, fund_withdrawal_approval, asset_doc_reversal) on purpose.",
    "The password itself is verified by the application (werkzeug hash); the database cannot check it. What the database "
    "now enforces is that a signature needs a fresh, one-use proof recorded for that checker and subject. Anyone who "
    "can run arbitrary SQL as the application role can still write a proof.",
    "The SoD rule is per vendor chain: enrolment, bill approval (expense confirmed, or signed on the above-threshold "
    "approval ladder) and payment release (payable verified). The log covers vendor bills and payments only: an "
    "expense that is not for a vendor (salary, utility) has no chain, and an approval given outside those tables, "
    "such as a Managing Committee resolution reference, is not logged.",
    "DELIBERATE: a committee poll counts one vote per FLAT, so two members from one flat share a vote (the voter is warned of \
a possible conflict of interest), and the society's admin login can see such a poll but cannot vote in it.",
    "DELIBERATE: a Vice-President / Joint Secretary acting for a principal on leave does not get the Admin-first landing \
(preferred_portal counts President, Secretary and Treasurer seats only); they choose the Admin portal themselves.",
    "In office / On leave (avatar menu, committee_absences.source = 'self') stops an absent member signing, checking or voting AS A "
"COMMITTEE MEMBER: maker-checker (fn_mc_effective_offices / Actor.on_leave), the signature panel (document_signing.serving_offices, "
"plus the trg_doc_signature_absent backstop) and Working Committee (WC) polls (fn_cast_vote; the quorum base counts only members in "
"office). It never touches ownership: the same person still votes in a GBM ALL / GBM No Due poll. An absent member can still SEE a "
"WC poll, and a vote cast before the leave began stays counted. Leave is by calendar day (India time); a leave switched on and off "
"the same day leaves no record.",
)
