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
  vacant or declared absent); while the principal is present the deputy is an ordinary committee member.
  The society's own admin login (no seat of its own) is EQUIVALENT to the President once a President is seated: it has
  every power of the President, and counts as the same seat (never as a second signee next to the President).
  A maker never checks their own entry, whatever else they hold.

The table is the specification; callers ask `may_check()` / `checkers_for()`. Nothing here is wired into a callback or a
database function yet: see KNOWN_DIVERGENCES for where today's enforcement differs from this table.
"""
from __future__ import annotations

from dataclasses import dataclass, field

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
    signees: int = 1            # how many distinct checkers must sign; 0 = no checker (posts at once)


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
class Actor:
    """Who is acting. `function` is the working role (owner, accountant, supervisor, ...); `offices` are the committee
    seats held TODAY (committee_service.serving_office_codes). A person may be an owner AND hold offices."""
    user_id: int | None
    function: str | None = None
    offices: frozenset = field(default_factory=frozenset)
    society_admin: bool = False   # the society's own admin login: holds no seat, equals the President once seated

    def __post_init__(self):
        object.__setattr__(self, "offices", frozenset(self.offices or ()) & ALL_OFFICES)


# ── deputies ─────────────────────────────────────────────────────────────────
def effective_offices(offices, absent=frozenset()) -> frozenset:
    """Seats this person may act under today: their own, plus the principal's seat for a deputy whose principal is
    absent. `absent` = offices whose holder is absent or whose seat is vacant."""
    held = frozenset(offices or ()) & ALL_OFFICES
    out = set(held)
    for deputy, principal in DEPUTY_OF.items():
        if deputy in held and principal in absent and principal not in held:
            out.add(principal)
    return frozenset(out)


def _eff(actor: Actor, absent=frozenset(), president_seated: bool = True) -> frozenset:
    eff = effective_offices(actor.offices, absent)
    if actor.society_admin and president_seated and not actor.offices:
        eff = eff | {PRESIDENT}
    return eff


def is_core(actor: Actor, absent=frozenset(), president_seated: bool = True) -> bool:
    return bool(_eff(actor, absent, president_seated) & CORE_OFFICES)


# ── the table ────────────────────────────────────────────────────────────────
def _maker_class(maker: Actor, domain: str = NON_FINANCIAL) -> str | None:
    if maker.function in (OWNER, VENDOR, SECURITY, STAFF, ACCOUNTANT, SUPERVISOR, SYSTEM):
        return maker.function
    # An officer acting AS the office (no other function) is a Core maker.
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


def _satisfies(checker: Actor, wanted: frozenset, absent) -> bool:
    eff = _eff(checker, absent)
    for w in wanted:
        if w == CORE and eff & CORE_OFFICES:
            return True
        if w in ALL_OFFICES and w in eff:
            return True
        if w in (ACCOUNTANT, SUPERVISOR) and checker.function == w:
            return True
    return False


def checkers_for(domain: str, activity: str, action: str, maker: Actor) -> frozenset:
    """The checker classes the table names for this maker (empty when the table has no rule: deny, and see
    KNOWN_DIVERGENCES)."""
    rule = rule_for(domain, activity, action, maker)
    return rule.checkers if rule else frozenset()


def may_check(domain: str, activity: str, action: str, maker: Actor, checker: Actor, *,
              absent=frozenset(), primary_available: bool = True) -> bool:
    """May `checker` verify what `maker` made?

    A maker never checks their own entry. When the table's checker is the Accountant or Supervisor and nobody holds
    that role (`primary_available` False), the superior (Treasurer / Core for the Accountant's work, Secretary / Core
    for the Supervisor's) may check instead: escalation goes UP, never sideways."""
    if maker.user_id is not None and maker.user_id == checker.user_id:
        return False
    rule = rule_for(domain, activity, action, maker)
    if rule is None or rule.signees == 0:      # unlisted: deny; no-checker rows: there is nobody to check
        return False
    if rule.signees > 1:
        # the maker's own seat can never sign for them, even from a second login (the admin login of a President)
        if _eff(maker, absent) & _eff(checker, absent) & CORE_OFFICES:
            return False
    if _satisfies(checker, rule.checkers, absent):
        return True
    if not primary_available:
        for fn, boss in SUBORDINATE_TO.items():
            if fn in rule.checkers and _satisfies(checker, frozenset({boss, CORE}), absent):
                return True
    return False


def needs_checker(domain: str, activity: str, action: str, maker: Actor) -> bool | None:
    """False for the rows the spec marks 'Checker: None' (System postings; an officer's own receipt creation: the
    entry posts at once, with the audit trail). None when the table has no row for this maker (deny)."""
    rule = rule_for(domain, activity, action, maker)
    return None if rule is None else rule.signees > 0


def signoff_complete(domain: str, activity: str, action: str, maker: Actor, signers, *,
                     absent=frozenset(), primary_available: bool = True) -> bool:
    """True when enough DISTINCT checkers have signed. For the two-signee rule (President / Secretary / Treasurer as
    maker) the signers must hold two different Core seats, neither the maker's: the President's login and the admin
    login are one seat and count once."""
    rule = rule_for(domain, activity, action, maker)
    if rule is None:
        return False
    if rule.signees == 0:
        return True
    valid = [s for s in signers if may_check(domain, activity, action, maker, s,
                                             absent=absent, primary_available=primary_available)]
    if rule.signees <= 1:
        return bool(valid)
    seats: set = set()
    for signer in valid:           # one seat per signer; the President and the admin login share the President's seat
        for office in sorted(_eff(signer, absent) & CORE_OFFICES):
            if office not in seats:
                seats.add(office)
                break
    return len(seats) >= rule.signees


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
    "fn_receipt_verifier_error / fn_verify_expense accept only users.role admin or accountant as the checker: a Treasurer "
    "or Core officer acting in the Admin portal passes only because the session role is 'admin'; there is no check "
    "that the checker is the table's class for that maker.",
    "No row of the table is enforced: System postings (dues, salaries) and an officer's own receipt creation should post "
    "with no checker, but fn_verify_receipt / fn_verify_expense still demand an admin or accountant.",
    "No reversal path checks a maker/checker pair: receipts and expenses are cancelled through loaders.delete_entity "
    "and nothing requires a second person (finance.reverse is held only by the treasurer and is not enforced there).",
    "Vice President and Joint Secretary seats confer plain committee_member; no code gives them the principal's "
    "powers while the principal is absent.",
    "Non-financial activities have no maker/checker step at all (Supervisor, Accountant and two-signee Core rules are "
    "not enforced anywhere yet).",
    "Polls have open_to no_dues|all_members only: there is no committee-only audience for Board / Working "
    "Committee polls.",
    "portals.resolve_portal always opens the Owner portal first (Owner is the 'safe default'); the spec wants a core "
    "officer to land on the Admin portal.",
)
