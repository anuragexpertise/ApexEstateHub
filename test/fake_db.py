# test/fake_db.py
"""
Stateful in-memory fake for `database.db_manager.db`.

Every service / loader in the app calls `db._execute(sql, params, ...)`.
This fake:
  * Stores rows in plain Python dicts keyed by table name.
  * Routes INSERT / SELECT / UPDATE / DELETE by parsing SQL keywords.
  * Simulates the most-used PostgreSQL stored procedures so higher-level
    service functions can be exercised without a live database.
  * Supports named params (:name) and positional (%s) styles.
  * Returns rows in the same shape psycopg2 RealDictCursor would
    (flat dicts, no nested tuples).
"""

from __future__ import annotations

import re
import hashlib
from datetime import datetime, date, timedelta
from typing import Any


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_pyformat(sql: str, params):
    """Mirror db_manager._to_pyformat so callers can use :name style."""
    if params is None:
        return sql, None
    if isinstance(params, dict):
        converted = re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)", r"%(\1)s", sql)
        return converted, params
    return sql, params


def _norm(v):
    """Normalise a value for comparison."""
    if isinstance(v, str):
        return v.strip().lower()
    return v


def _qkey(alias: str, col: str) -> str:
    """Qualified key for a joined row. Several of the tables authorization joins
    have their own `id`, and a flat dict cannot tell them apart."""
    return f"__{alias}__{col}"


_QUALIFY_RE = re.compile(r"\b(\w+)\.(\w+)\b")


def _qualify(clause: str) -> str:
    """Rewrite `alias.col` to `_alias__col` so the existing WHERE matcher can
    resolve joined columns without knowing about aliases."""
    return _QUALIFY_RE.sub(lambda m: _qkey(m.group(1), m.group(2)), clause)


# ---------------------------------------------------------------------------
# Core fake DB
# ---------------------------------------------------------------------------

class FakeDB:
    _instance = None

    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self._seq = {}
        self._calls: list[tuple] = []
        self._setup_schema()

    # ------------------------------------------------------------------
    # Singleton access
    # ------------------------------------------------------------------

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ------------------------------------------------------------------
    # Schema bootstrap
    # ------------------------------------------------------------------

    def _setup_schema(self):
        self.tables = {
            "societies": [],
            "users": [],
            "apartments": [],
            "vendors": [],
            "security_staff": [],
            "accounts": [],
            "transactions": [],
            "receipts": [],
            "expenses": [],
            "payables": [],
            "receivables": [],
            "concerns": [],
            "concerns_assigns": [],
            "polls": [],
            "poll_ballots": [],
            "poll_participation": [],
            "events": [],
            "alert_channels": [],
            "alert_subscriptions": [],
            "alert_events": [],
            "visitors": [],
            "gate_access": [],
            "notifications": [],
            "patrol_locations": [],
            "patrol_scans": [],
            "event_tickets": [],
            "event_ticket_items": [],
            "assets": [],
            "brought_forward": [],
            "security_roster": [],
            "tds_section_rates": [],
            "fy_closures": [],
            # RBAC foundation tables
            "role_definitions": [],
            "permissions": [],
            "role_permissions": [],
            "user_role_assignments": [],
            "delegations": [],
            "societies_memberships": [],
            # D2 transition logs
            "concern_transitions": [],
            "poll_transitions": [],
            "poll_eligibility_snapshot": [],
            "channel_event_transitions": [],
            "society_legal_regime": [],
            "legal_regime_profiles": [],
        }
        self._seed_rbac_reference_data()

    # The RBAC vocabulary + default grants, mirroring the seed blocks in
    # database/estatehub.sql (role_definitions / permissions /
    # role_permissions). workflow_service.authorize() denies by default when
    # role_definitions is empty — a database that has not been provisioned is
    # one whose authorization cannot be evaluated — so the fake DB must carry
    # the same reference rows a real one does, otherwise every authorization
    # test would pass for the wrong reason (an open gate) or fail for the wrong
    # one (a missing catalogue). Individual user_role_assignments are the test's
    # own business: granting one is exactly what it is trying to test.
    _RBAC_PERMISSIONS = [
        ("concern", "assign"), ("concern", "resolve"),
        ("poll", "declare_results"),
        ("finance", "receipt.view_own"), ("finance", "payment.approve"),
        ("finance", "period.close"),
        ("enrollment", "import"), ("role", "grant"),
        ("visitor", "approve"),
    ]
    _RBAC_ROLE_DEFINITIONS = [
        ("platform_operator", "platform"), ("society_secretary", "society"),
        ("treasurer", "society"), ("committee_member", "society"),
        ("accountant", "society"), ("resident_owner", "society"),
        ("resident_tenant", "society"), ("vendor_contact", "society"),
        ("security_staff", "society"),
    ]
    # (role_code, resource, action, min_amount) — the grants estatehub.sql seeds.
    _RBAC_GRANTS = [
        ("platform_operator", "role", "grant", None),
        ("platform_operator", "finance", "period.close", None),
        ("society_secretary", "concern", "assign", None),
        ("society_secretary", "concern", "resolve", None),
        ("society_secretary", "poll", "declare_results", None),
        ("society_secretary", "finance", "payment.approve", None),
        ("society_secretary", "role", "grant", None),
        ("society_secretary", "enrollment", "import", None),
        ("treasurer", "finance", "receipt.view_own", None),
        ("treasurer", "finance", "period.close", None),
        ("treasurer", "finance", "payment.approve", None),
        ("accountant", "finance", "receipt.view_own", None),
        ("accountant", "finance", "payment.approve", 5000),
        ("committee_member", "poll", "declare_results", None),
        ("resident_owner", "finance", "receipt.view_own", None),
        ("resident_tenant", "finance", "receipt.view_own", None),
    ]

    def _seed_rbac_reference_data(self):
        perm_id, rd_id, rp_id = {}, {}, 1
        for i, (resource, action) in enumerate(self._RBAC_PERMISSIONS, start=1):
            perm_id[(resource, action)] = i
            self.tables["permissions"].append(
                {"id": i, "resource": resource, "action": action})
        for i, (code, scope) in enumerate(self._RBAC_ROLE_DEFINITIONS, start=1):
            rd_id[code] = i
            self.tables["role_definitions"].append(
                {"id": i, "code": code, "scope": scope})
        for code, resource, action, min_amount in self._RBAC_GRANTS:
            self.tables["role_permissions"].append({
                "id": rp_id,
                "role_definition_id": rd_id[code],
                "permission_id": perm_id[(resource, action)],
                "scope_society_id": None,
                "min_amount": min_amount,
                "approval_threshold": None,
            })
            rp_id += 1
        # Start every id counter past whatever the reference rows consumed, so a
        # later INSERT ... RETURNING id cannot collide with a seeded id.
        self._seq = {
            t: max((r.get("id", 0) for r in rows), default=0) + 1
            for t, rows in self.tables.items()
        }

    def reset(self):
        self._setup_schema()

    # ------------------------------------------------------------------
    # Public execute (mirrors DatabaseManager.execute)
    # ------------------------------------------------------------------

    def execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self._calls.append((sql, params, fetch_one))
        sql = sql.strip()
        sql_upper = sql.upper()

        # Positional-style (%s) — pass through to handler
        converted_sql, converted_params = _to_pyformat(sql, params)

        try:
            # --- CALL / SELECT * FROM fn_ -----------------------------
            # Must come BEFORE the generic SELECT check because stored-proc
            # calls look like "SELECT * FROM fn_*(...)".
            if "FN_" in sql_upper or sql_upper.startswith("CALL"):
                return self._handle_function(sql, converted_params, fetch_one, fetch_all)

            # --- INSERT ... RETURNING ----------------------------------
            if sql_upper.startswith("INSERT"):
                return self._handle_insert(converted_sql, converted_params, fetch_one)

            # --- UPDATE ... RETURNING ----------------------------------
            if sql_upper.startswith("UPDATE"):
                return self._handle_update(converted_sql, converted_params, fetch_one)

            # --- DELETE ------------------------------------------------
            if sql_upper.startswith("DELETE"):
                return self._handle_delete(converted_sql, converted_params)

            # --- SELECT ------------------------------------------------
            if sql_upper.startswith("SELECT"):
                return self._handle_select(converted_sql, converted_params, fetch_one, fetch_all)

            # Fallback
            return None

        except Exception as e:
            raise e

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        return self.execute(sql, params, fetch_one=fetch_one, fetch_all=fetch_all)

    def _conn(self):
        """Stand-in for DatabaseManager._conn(): a transaction whose cursor runs statements through execute().
        Commits on a clean exit; on any exception every table is restored to its state at entry, like a rollback."""
        import contextlib
        import copy

        fake = self

        class _Cursor:
            def __init__(self):
                self._last = None

            def execute(self, sql, params=None):
                self._last = fake.execute(sql, params, fetch_one=True)

            def fetchone(self):
                return self._last

        class _Conn:
            def cursor(self):
                return _Cursor()

        @contextlib.contextmanager
        def _tx():
            snapshot = copy.deepcopy(fake.tables)
            try:
                yield _Conn()
            except BaseException:
                fake.tables = snapshot
                raise

        return _tx()

    # ------------------------------------------------------------------
    # SQL handlers
    # ------------------------------------------------------------------

    def _table_from_sql(self, sql: str) -> str | None:
        m = re.search(r"INTO\s+(\w+)", sql, re.IGNORECASE)
        if m:
            return m.group(1).lower()
        m = re.search(r"FROM\s+(\w+)", sql, re.IGNORECASE)
        if m:
            return m.group(1).lower()
        m = re.search(r"UPDATE\s+(\w+)", sql, re.IGNORECASE)
        if m:
            return m.group(1).lower()
        return None

    def _dict_params(self, params):
        if params is None:
            return {}
        if isinstance(params, dict):
            return params
        if isinstance(params, (list, tuple)):
            return {f"p{i}": v for i, v in enumerate(params)}
        return {}

    def _match_single(self, row: dict, part: str, p: dict, pctr: int) -> tuple[bool, int]:
        """Evaluate a single condition (no AND/OR). Returns (matched, new_pctr)."""
        part = part.strip()
        if not part:
            return True, pctr
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s*=\s*(?:%\(\w+\)s|%s)\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            idx = pctr + part.count("%s") - 1
            val = self._resolve_param(col, part, p, index=idx)
            if str(row.get(col)).lower() != str(val).lower():
                return False, pctr
            return True, pctr + part.count("%s")
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s*ILIKE\s*(?:%\(\w+\)s|%s)\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            idx = pctr + part.count("%s") - 1
            val = self._resolve_param(col, part, p, index=idx)
            pattern = str(val).replace("%", "")
            if pattern not in str(row.get(col, "")):
                return False, pctr
            return True, pctr + part.count("%s")
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s+IS\s+NULL\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            if row.get(col) is not None:
                return False, pctr
            return True, pctr
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s+IS\s+NOT\s+NULL\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            if row.get(col) is None:
                return False, pctr
            return True, pctr
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s*!=\s*(?:%\(\w+\)s|%s)\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            idx = pctr + part.count("%s") - 1
            val = self._resolve_param(col, part, p, index=idx)
            if str(row.get(col)).lower() == str(val).lower():
                return False, pctr
            return True, pctr + part.count("%s")
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s*(>=|<=|>|<)\s*(?:%\(\w+\)s|%s)\)?", part, re.IGNORECASE)
        if m:
            col, op = m.group(1), m.group(2)
            idx = pctr + part.count("%s") - 1
            val = self._resolve_param(col, part, p, index=idx)
            rv = row.get(col)
            try:
                rv_f = float(rv) if rv is not None else 0
                val_f = float(val)
                if op == ">" and not (rv_f > val_f):
                    return False, pctr
                if op == ">=" and not (rv_f >= val_f):
                    return False, pctr
                if op == "<" and not (rv_f < val_f):
                    return False, pctr
                if op == "<=" and not (rv_f <= val_f):
                    return False, pctr
            except (TypeError, ValueError):
                pass
            return True, pctr + part.count("%s")
        m = re.match(r"\(?(?:\w+\.)?(\w+)\s*=\s*ANY\s*\(%s\)\)?", part, re.IGNORECASE)
        if m:
            col = m.group(1)
            val = self._resolve_param(col, part, p)
            if isinstance(val, (list, tuple)):
                # Compare by value, not by type: Postgres id columns come back
                # as int while a caller may pass a list of str (or Decimal),
                # and Postgres coerces. Stringifying only the right-hand side
                # made every int row miss, silently returning no rows.
                if str(row.get(col)) not in [str(x) for x in val]:
                    return False, pctr
                return True, pctr + part.count("%s")
            return True, pctr + part.count("%s")
        return True, pctr + part.count("%s")

    def _match_where(self, row: dict, where_clause: str, params, param_offset=0) -> bool:
        """Very naive WHERE matcher — handles =, ILIKE, IS NULL, IS NOT NULL, IN, AND, OR."""
        p = self._dict_params(params)
        if not where_clause:
            return True
        wc = where_clause.strip()
        if wc.upper().startswith("WHERE"):
            wc = wc[4:].strip()
        # Split by top-level AND
        and_parts = re.split(r"\bAND\b", wc, flags=re.IGNORECASE)
        global_pctr = param_offset
        for and_part in and_parts:
            and_part = and_part.strip()
            if not and_part:
                continue
            # Check if this AND part contains OR
            if re.search(r"\bOR\b", and_part, flags=re.IGNORECASE):
                or_parts = re.split(r"\bOR\b", and_part, flags=re.IGNORECASE)
                or_matched = False
                or_pctr = global_pctr
                for or_part in or_parts:
                    matched, or_pctr = self._match_single(row, or_part, p, or_pctr)
                    if matched:
                        or_matched = True
                        break
                if not or_matched:
                    return False
                global_pctr = or_pctr
            else:
                matched, global_pctr = self._match_single(row, and_part, p, global_pctr)
                if not matched:
                    return False
        return True

    def _resolve_param(self, col, part, params, index=0):
        """Resolve a %s or %(name)s parameter from the params dict/tuple."""
        if isinstance(params, dict):
            # Try exact column name first
            for key in (col, col.lower()):
                if key in params:
                    return params[key]
            # Try to extract name from %(name)s style
            m = re.search(r"%\((\w+)\)s", part)
            if m:
                key = m.group(1)
                if key in params:
                    return params[key]
            # Try :name style
            for key in (f":{col}", f":{col.lower()}"):
                if key in params:
                    return params[key]
            # Try p0, p1, ... style (from _dict_params conversion)
            pkey = f"p{index}"
            if pkey in params:
                return params[pkey]
            # Fallback: first value
            if params:
                return list(params.values())[0]
            return None
        if isinstance(params, (list, tuple)):
            if 0 <= index < len(params):
                return params[index]
            if params:
                return params[0]
            return None
        return None
        if isinstance(params, (list, tuple)):
            if 0 <= index < len(params):
                return params[index]
            return None
        return None

    def _handle_select(self, sql, params, fetch_one, fetch_all):
        # Authorization runs through a 4-table join (policy._query_grants:
        # user_role_assignments -> role_definitions -> role_permissions ->
        # permissions). Single-table parsing below cannot express that, and
        # used to hand back un-joined rows that happened to have the right
        # table name — so the grants query looked "empty but answered". Only
        # JOIN queries take the new path; every other query keeps exactly the
        # code it had.
        if re.search(r"\bJOIN\b", sql, re.IGNORECASE):
            return self._handle_join_select(sql, params, fetch_one, fetch_all)
        table = self._table_from_sql(sql)
        if not table or table not in self.tables:
            return None if fetch_one else []
        # Split WHERE / ORDER / LIMIT / OFFSET
        m = re.match(
            r"SELECT\s+.+?\s+FROM\s+" + table + r"(.*)",
            sql, re.IGNORECASE | re.DOTALL,
        )
        rest = m.group(1) if m else ""
        where_m = re.search(r"WHERE\s+(.+?)(?:\s+ORDER|\s+LIMIT|\s+OFFSET|$)", rest, re.IGNORECASE | re.DOTALL)
        where = where_m.group(1).strip() if where_m else ""
        rows = [r for r in self.tables[table] if self._match_where(r, where, params)]
        # ORDER
        order_m = re.search(r"ORDER\s+BY\s+(?:\w+\.)?(\w+)(?:\s+(ASC|DESC))?", rest, re.IGNORECASE)
        if order_m:
            col = order_m.group(1).lower()
            direction = (order_m.group(2) or "ASC").upper()
            rows.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=(direction == "DESC"))
        # LIMIT / OFFSET
        limit_m = re.search(r"LIMIT\s+(\d+)", rest, re.IGNORECASE)
        offset_m = re.search(r"OFFSET\s+(\d+)", rest, re.IGNORECASE)
        limit = int(limit_m.group(1)) if limit_m else None
        offset = int(offset_m.group(1)) if offset_m else 0
        if limit is not None:
            rows = rows[offset:offset + limit]
        if fetch_one:
            return rows[0] if rows else None
        return rows if fetch_all else rows

    def _handle_join_select(self, sql, params, fetch_one, fetch_all):
        """Equi-join support: `FROM a [alias] JOIN b ON a.x = b.y [JOIN c ON ...]`.

        Deliberately limited to inner equi-joins, which is all the authorization
        queries need. Every column is stored under BOTH a qualified key
        (`_alias_col`) and its bare name, because several of the joined tables
        have an `id` and Postgres distinguishes `rd.id` from `rp.id` while a flat
        dict cannot — without the qualified copy a later join would silently
        compare a column against the wrong table's value.
        """
        jt = r"(?:(?:LEFT|RIGHT|FULL|INNER|OUTER|CROSS)\s+)?"
        join_re = re.compile(
            rf"\bJOIN\s+(\w+)(?:\s+(?:AS\s+)?(\w+))?\s+ON\s+(.+?)"
            rf"(?=\s+{jt}JOIN\b|\s+WHERE\b|\s+ORDER\b|\s+GROUP\b"
            rf"|\s+LIMIT\b|\s+OFFSET\b|$)",
            re.IGNORECASE | re.DOTALL,
        )
        kinds = re.findall(
            rf"\b((?:(?:LEFT|RIGHT|FULL|INNER|OUTER|CROSS)\s+)?)JOIN\s+\w+",
            sql, re.IGNORECASE,
        )
        joins = [
            ((kinds[i].strip().upper() or "INNER") if i < len(kinds) else "INNER",
             table, alias or table, on)
            for i, (table, alias, on) in enumerate(join_re.findall(sql))
        ]
        base_m = re.search(r"\bFROM\s+(\w+)(?:\s+(?:AS\s+)?(\w+))?", sql, re.IGNORECASE)
        sel_m = re.match(r"\s*SELECT\s+(.+?)\s+FROM\b", sql, re.IGNORECASE | re.DOTALL)
        if not base_m:
            return None if fetch_one else []
        base_table, base_alias = base_m.group(1), base_m.group(2) or base_m.group(1)

        def absorb(base_row, source_row, alias):
            """Merge one source row into a row, recording every column twice:
            qualified (`_alias_col`) so two tables' `id` stay distinguishable,
            and bare so the SELECT projection can find it."""
            out = dict(base_row)
            for k, v in source_row.items():
                out[_qkey(alias, k)] = v
                out[k] = v          # bare name, last table wins (SELECT-list order)
            return out

        merged = [absorb({}, rrow, base_alias)
                  for rrow in self.tables.get(base_table, [])]
        for kind, table, alias, on_clause in joins:
            on_q = _qualify(on_clause)
            right_cols = ([c for rrow in self.tables.get(table, []) for c in rrow]
                          or None)
            out = []
            for row in merged:
                hit = False
                for rrow in self.tables.get(table, []):
                    merged_row = absorb(row, rrow, alias)
                    if self._join_matches(merged_row, on_q):
                        out.append(merged_row)
                        hit = True
                if not hit and kind in ("LEFT", "FULL"):
                    # LEFT JOIN keeps the left row with right columns NULL —
                    # dropping it would hide, e.g., a channel with no apartment.
                    out.append({**row, **{c: None for c in (right_cols or [])}})
            merged = out

        where_m = re.search(
            r"\bWHERE\s+(.+?)(?:\s+ORDER\b|\s+LIMIT\b|\s+OFFSET\b|$)",
            sql, re.IGNORECASE | re.DOTALL,
        )
        where = _qualify(where_m.group(1)) if where_m else ""
        rows = [r for r in merged if self._match_where(r, where, params)]

        limit_m = re.search(r"\bLIMIT\s+(\d+)", sql, re.IGNORECASE)
        if limit_m:
            rows = rows[:int(limit_m.group(1))]
        rows = [self._project_join_row(r, sel_m.group(1) if sel_m else None) for r in rows]
        if fetch_one:
            return rows[0] if rows else None
        return rows if fetch_all else rows

    def _project_join_row(self, row: dict, select_list: str | None) -> dict:
        """Reduce a merged row to the columns the SELECT actually asked for.

        Without this, policy._query_grants would look for `role_code` /
        `role_scope` — which exist only as `AS` aliases in the SELECT list, never
        as columns — and every caller would see a missing key.
        """
        if not select_list:
            return {k: v for k, v in row.items() if not k.startswith("__")}
        out = {}
        for item in select_list.split(","):
            item = item.strip()
            if not item:
                continue
            as_m = re.search(r"\s+AS\s+(\w+)\s*$", item, re.IGNORECASE)
            expr, name = (item[:as_m.start()], as_m.group(1)) if as_m else (item, None)
            star_m = re.match(r"^(\w+)\.\*$", expr)          # `ac.*` — expand
            if star_m:
                prefix = _qkey(star_m.group(1), "")
                for k, v in row.items():
                    if k.startswith(prefix):
                        out[k[len(prefix):]] = v
                continue
            if expr == "*":
                out.update({k: v for k, v in row.items() if not k.startswith("__")})
                continue
            qualified = re.findall(r"(\w+)\.(\w+)", expr)
            if qualified:
                alias, col = qualified[-1]
                out[name or col] = row.get(_qkey(alias, col), row.get(col))
            else:
                col = expr.split()[0].strip()
                out[name or col] = row.get(col)
        return out

    def _join_matches(self, row: dict, on_clause: str) -> bool:
        """True when every term in an ON clause holds for the qualified row.

        Handles `a.x = b.y` and `a.x = 'literal'`; NULL on either side never
        matches, as in SQL. Anything richer is treated as a non-match rather
        than silently passing.
        """
        terms = [t for t in re.split(r"\bAND\b", on_clause, flags=re.IGNORECASE) if t.strip()]
        if not terms:
            return True
        for term in terms:
            eq = re.match(
                r"^\s*(?:(\w+)\.)?(\w+)\s*=\s*(.+?)\s*$", term, re.IGNORECASE
            )
            if not eq:
                return False   # anything richer than an equality is not supported
            l_alias, l_col, rhs = eq.groups()
            lv = row.get(_qkey(l_alias, l_col)) if l_alias else row.get(l_col)
            lit = re.match(r"^'([^']*)'$", rhs.strip())
            if lit:                                   # `u.role = 'apartment'`
                rv = lit.group(1)
            else:
                rq = re.match(r"^(?:(\w+)\.)?(\w+)$", rhs.strip(), re.IGNORECASE)
                if not rq:
                    return False
                r_alias, r_col = rq.groups()
                rv = row.get(_qkey(r_alias, r_col)) if r_alias else row.get(r_col)
            if lv is None or rv is None or str(lv) != str(rv):
                return False
        return True

    def _handle_insert(self, sql, params, fetch_one):
        table = self._table_from_sql(sql)
        if not table or table not in self.tables:
            return None
        cols_m = re.search(r"INSERT\s+INTO\s+\w+\s*\(([^)]+)\)", sql, re.IGNORECASE)
        if not cols_m:
            return None
        cols = [c.strip().strip('"') for c in cols_m.group(1).split(",")]

        vals_m = re.search(r"VALUES\s*\(", sql, re.IGNORECASE)
        if not vals_m:
            return None
        rest = sql[vals_m.end():]
        depth = 1
        raw_vals = []
        for ch in rest:
            if ch == "(":
                depth += 1
                raw_vals.append(ch)
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
                raw_vals.append(ch)
            else:
                raw_vals.append(ch)
        raw_vals = "".join(raw_vals)

        val_strs = []
        depth = 0
        cur = ""
        for ch in raw_vals:
            if ch == "(":
                depth += 1
                cur += ch
            elif ch == ")":
                depth -= 1
                cur += ch
            elif ch == "," and depth == 0:
                val_strs.append(cur.strip())
                cur = ""
            else:
                cur += ch
        if cur.strip():
            val_strs.append(cur.strip())

        row: dict = {}
        for idx, (col, vstr) in enumerate(zip(cols, val_strs)):
            row[col] = self._eval_value(vstr, params, index=idx)
        if "id" not in row:
            row["id"] = self._next_id(table)
        self.tables[table].append(dict(row))
        if fetch_one or "RETURNING" in sql.upper():
            return dict(row)
        return None

    def _handle_update(self, sql, params, fetch_one):
        table = self._table_from_sql(sql)
        if not table or table not in self.tables:
            return None
        m = re.search(r"SET\s+(.+?)(?:\s+WHERE|$)", sql, re.IGNORECASE | re.DOTALL)
        set_clause = m.group(1).strip() if m else ""
        m = re.search(r"WHERE\s+(.+?)(?:\s+RETURNING|$)", sql, re.IGNORECASE | re.DOTALL)
        where = m.group(1).strip() if m else ""
        assignments = []
        for assign in re.split(r",\s*(?=\w+\s*[=!])", set_clause):
            assign = assign.strip()
            if "=" in assign:
                col, _, vstr = assign.partition("=")
                assignments.append((col.strip(), vstr.strip()))
        # Offset for WHERE positional params: count %s in SET clause
        set_pctr = set_clause.count("%s")
        updated_rows = []
        for row in self.tables[table]:
            if self._match_where(row, where, params, param_offset=set_pctr):
                for col, vstr in assignments:
                    row[col] = self._eval_value(vstr, params, index=0)
                updated_rows.append(dict(row))
        if fetch_one or "RETURNING" in sql.upper():
            return updated_rows[0] if updated_rows else None
        return None

    def _handle_delete(self, sql, params):
        table = self._table_from_sql(sql)
        if not table or table not in self.tables:
            return None
        m = re.search(r"WHERE\s+(.+)$", sql, re.IGNORECASE | re.DOTALL)
        where = m.group(1).strip() if m else ""
        self.tables[table] = [r for r in self.tables[table] if not self._match_where(r, where, params)]
        return None

    # ------------------------------------------------------------------
    # Stored-procedure simulation
    # ------------------------------------------------------------------

    def _handle_function(self, sql, params, fetch_one, fetch_all):
        p = self._dict_params(params)
        func_m = re.search(r"FN_([A-Z0-9_]+)", sql, re.IGNORECASE)
        if not func_m:
            return None
        fname = func_m.group(1).upper()

        handler = getattr(self, f"_fn_{fname.lower()}", None)
        if handler:
            result = handler(p, fetch_one, fetch_all)
            if fetch_all and result is None:
                return []
            return result

        return None

    # ------------------------------------------------------------------
    # Value evaluator
    # ------------------------------------------------------------------

    def _eval_value(self, vstr: str, params, index=0) -> Any:
        vstr = vstr.strip()
        if vstr.upper() == "NULL":
            return None
        if vstr.upper() == "TRUE":
            return True
        if vstr.upper() == "FALSE":
            return False
        if vstr.upper() == "NOW()":
            return datetime.utcnow()
        if vstr.upper() == "CURRENT_DATE":
            return date.today()
        if vstr.startswith("'") and vstr.endswith("'"):
            return vstr[1:-1]
        if vstr.startswith("%s") or re.match(r"^%\(",vstr):
            return self._resolve_param("", vstr, params, index=index)
        # numeric
        try:
            if "." in vstr:
                return float(vstr)
            return int(vstr)
        except ValueError:
            pass
        # COALESCE, EXTRACT, etc — very simplified
        if vstr.upper().startswith("COALESCE"):
            return self._eval_value(vstr.split(",", 1)[1].strip().rstrip(")"), params, index=index)
        return vstr

    def _next_id(self, table: str) -> int:
        nid = self._seq.get(table, 1)
        self._seq[table] = nid + 1
        return nid

    # ------------------------------------------------------------------
    # Simulated stored procedures
    # ------------------------------------------------------------------

    def _fn_societies_list(self, p, fetch_one, fetch_all):
        rows = list(self.tables.get("societies", []))
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_apartments_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("apartments", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_vendors_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("vendors", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_security_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("security_staff", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_events_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("events", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_polls_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("polls", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_concern_assignments(self, p, fetch_one, fetch_all):
        cid = p.get("p0") or p.get("concern_id")
        rows = [r for r in self.tables.get("concerns_assigns", []) if r.get("concern_id") == cid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_accounts_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("accounts", []) if r.get("society_id") == sid]
        # Filter out root (id=1) which now has drcr_account=None
        rows = [r for r in rows if r.get("drcr_account") is not None]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_gate_logs_named(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("gate_access", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_receipts_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("receipts", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_expenses_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("expenses", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_cashbook_paired_v3(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("transactions", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_receivables_named(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("receivables", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_payables_named(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("payables", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_asset_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id") or p.get("sid")
        rows = [r for r in self.tables.get("assets", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_evaluate_gate_pass(self, p, fetch_one, fetch_all):
        role = p.get("p0") or p.get("role")
        entity_id = p.get("p1") or p.get("entity_id")
        # Look up user/entity
        if role == "apartment":
            apt = next((r for r in self.tables.get("apartments", []) if r.get("id") == entity_id), None)
            if apt and apt.get("active") is False:
                return {"passed": False, "reason": "Apartment deactivated", "amount_due": 0}
            return {"passed": True, "reason": "Access granted", "amount_due": 0}
        if role == "vendor":
            vnd = next((r for r in self.tables.get("vendors", []) if r.get("id") == entity_id), None)
            if vnd and vnd.get("active") is False:
                return {"passed": False, "reason": "Vendor deactivated", "amount_due": 0}
            return {"passed": True, "reason": "Access granted", "amount_due": 0}
        if role == "security":
            sec = next((r for r in self.tables.get("security_staff", []) if r.get("id") == entity_id), None)
            if sec and sec.get("active") is False:
                return {"passed": False, "reason": "Security deactivated", "amount_due": 0}
            return {"passed": True, "reason": "Access granted", "amount_due": 0}
        return {"passed": False, "reason": "Unknown role", "amount_due": 0}

    def _fn_fy_closing_report(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        if fy is None:
            return [] if fetch_all else None
        fy_start = f"{int(fy)}-04-01"
        fy_end = f"{int(fy) + 1}-03-31"
        # Cr-positive net movement per account this FY (mirrors the real
        # fn_fy_closing_report's per-account leaf closing). The report returns
        # ONE ROW PER ACCOUNT in the chart — accounts with no activity this FY
        # still appear with a zero closing, exactly like the live function — so
        # each fund is its own row, never folded into a single total.
        movements: dict[int, float] = {}
        for t in self.tables.get("transactions", []):
            if (t.get("society_id") != sid or t.get("status") != "paid"
                    or not (fy_start <= (t.get("trx_date") or "") <= fy_end)):
                continue
            acc = t.get("acc_id")
            amt = float(t.get("amount", 0) or 0)
            side = t.get("entry_side")
            if side == "Cr":
                movements[acc] = movements.get(acc, 0.0) + amt
            elif side == "Dr":
                movements[acc] = movements.get(acc, 0.0) - amt
        rows = []
        for acc in self.tables.get("accounts", []):
            if acc.get("society_id") != sid or acc.get("drcr_account") is None:
                continue
            own = movements.get(acc.get("id"), 0.0)
            # display_side: Cr-natured total shows as Cr, negative as Dr,
            # matching the real fn_fy_closing_report's leaf convention.
            if acc.get("drcr_account") == "Cr":
                display_side = "Cr" if own >= 0 else "Dr"
            else:
                display_side = "Dr" if own >= 0 else "Cr"
            rows.append({
                "account_id": acc.get("id"),
                "account_name": acc.get("name"),
                "tab_name": acc.get("tab_name"),
                "parent_account_id": acc.get("parent_account_id"),
                "drcr_account": acc.get("drcr_account"),
                "has_bf": acc.get("has_bf", False),
                "own_movement": own,
                "own_closing": own,
                "display_side": display_side,
                "display_amount": abs(own),
                "depth": 0,
                "sort_path": "",
                # Statutory metadata (mocked for UP AOA demo society)
                "statutory_head_code": self._get_mock_statutory_head(acc.get("id")),
                "statutory_head_label": self._get_mock_statutory_label(acc.get("id")),
                "statutory_statement_section": self._get_mock_statutory_section(acc.get("drcr_account")),
                "statutory_display_order": self._get_mock_statutory_order(acc.get("id")),
            })
        if fetch_all:
            return rows
        return rows[0] if rows else None

    # ── Statutory reserve appropriation (FY close) ───────────────────────
    # The fake mirrors the real functions' CONTRACT — the same output columns,
    # the same blocker/note split, the same idempotency on a second call —
    # so a test written against the fake is testing the behaviour the card and
    # the SQL agree on, not a convenient stub. It is not a re-implementation of
    # the ledger math: the surplus comes from _fn_fy_closing_report, which is
    # already the fake's single source of truth for FY figures.

    def _resolve_reserve_account(self, society_id):
        """Mirror fn_resolve_reserve_account: the RESERVE_FUND-mapped Cr account
        that is not a statutorily-locked / corpus / sinking fund, lowest id
        first; fall back to a name match on '%reserve fund%'."""
        def _rank(rows):
            return sorted(rows, key=lambda a: (
                bool(float(a.get("statutory_lock_pct") or 0) > 0),
                "corpus" in (a.get("name") or "").lower(),
                "sinking" in (a.get("name") or "").lower(),
                a.get("id") or 0,
            ))
        cr_accounts = [
            a for a in self.tables.get("accounts", [])
            if a.get("society_id") == society_id and a.get("drcr_account") == "Cr"
        ]
        mapped = [a for a in cr_accounts
                  if self._get_mock_statutory_head(a.get("id")) == "RESERVE_FUND"]
        if mapped:
            return _rank(mapped)[0]
        fallback = [a for a in cr_accounts
                    if "reserve fund" in (a.get("name") or "").lower()]
        return _rank(fallback)[0] if fallback else None

    def _resolve_surplus_appropriation_account(self, society_id):
        """Mirror fn_resolve_surplus_appropriation_account: resolves the
        appropriation contra account for this fake's society."""
        for a in self.tables.get("accounts", []):
            if a.get("society_id") == society_id and a.get("tab_name") == "InExp":
                return a
        return None

    def _fy_close_figures(self, society_id, fy):
        """(surplus, books_balanced) for an FY, from _fn_fy_closing_report.

        Surplus is the Cr-positive net of every account on a P&L tab, which is
        what the real fn_fy_close_preview sums. The real function matches P&L
        *descendants* of the Inc/Exp tabs via sort_path; the fake's accounts are
        flat, so it matches on the tab itself. 'IncExp' is included because
        that is the P&L accumulator tab in the real chart of accounts, and the
        appropriation's debit leg lives there too.

        Balance is the double-entry identity — total Dr postings must equal
        total Cr postings for the year — checked on the transactions
        themselves, because an account's drcr_account is its normal nature,
        not a per-posting side (a Dr-natured Cash account is very often the Cr
        side of a receipt).
        """
        rows = self._fn_fy_closing_report(
            {"p0": society_id, "p1": fy}, fetch_one=False, fetch_all=True) or []
        inexp_ids = {r["account_id"] for r in rows
                     if r.get("tab_name") in ("Inc", "Exp", "IncExp")}
        surplus = sum(float(r.get("own_closing") or 0)
                      for r in rows if r.get("account_id") in inexp_ids)

        fy_start = f"{int(fy)}-04-01"
        fy_end = f"{int(fy) + 1}-03-31"
        dr_total = cr_total = 0.0
        for t in self.tables.get("transactions", []):
            if (t.get("society_id") != society_id or t.get("status") != "paid"
                    or not (fy_start <= (t.get("trx_date") or "") <= fy_end)):
                continue
            amt = float(t.get("amount") or 0)
            if t.get("entry_side") == "Dr":
                dr_total += amt
            elif t.get("entry_side") == "Cr":
                cr_total += amt
        return surplus, abs(dr_total - cr_total) <= 0.01

    def _fn_trial_balance_check(self, p, fetch_one, fetch_all):
        """fn_trial_balance_check(society, fy): the same Dr = Cr test the close preview uses, so the export/close
        gate (icai_statements.export_gate) can run against the fake instead of reading 'unbalanced' from None."""
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        _, balanced = self._fy_close_figures(sid, int(fy))
        row = {"total_dr": 0.0, "total_cr": 0.0, "diff": 0.0 if balanced else 1.0, "balanced": bool(balanced)}
        return [row] if fetch_all else row

    def _fn_fy_lock_preview(self, p, fetch_one, fetch_all):
        """fn_fy_lock_preview(society, fy): already_locked mirrors a fy_locks row; nothing blocks a lock here."""
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        locked = any(r.get("society_id") == sid and r.get("financial_year") == int(fy)
                     for r in self.tables.get("fy_locks", []))
        row = {"already_locked": locked, "can_lock": not locked, "blockers": ""}
        return [row] if fetch_all else row

    def _fn_fy_close_preview(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        try:
            pct = min(max(float(p.get("p2") or p.get("reserve_pct") or 25.0), 0), 100)
        except (TypeError, ValueError):
            pct = 25.0

        surplus, balanced = self._fy_close_figures(sid, int(fy))
        transfer = round(max(surplus, 0.0) * pct / 100, 2)
        reserve = self._resolve_reserve_account(sid)
        contra = self._resolve_surplus_appropriation_account(sid)

        closure = next(
            (c for c in self.tables.get("fy_closures", [])
             if c.get("society_id") == sid and c.get("financial_year") == int(fy)),
            None)
        already = closure is not None and closure.get("status") != "reversed"

        blockers, notes = "", ""
        if not balanced:
            blockers += "Books do not balance. Fix the ledger before closing. "
        if already:
            blockers += f"FY {fy} is already closed ({closure.get('status')}). "
        if surplus <= 0 and not closure:
            notes += (f"FY {fy} has no net surplus (₹{surplus:,.2f}), so there is "
                      "nothing to appropriate. ")
        if transfer > 0 and reserve is None:
            blockers += "No Reserve Fund account could be resolved. "
        if transfer > 0 and contra is None:
            blockers += "No Income Expenditure A/c (tab_name 'InExp') found. "

        return {
            "fy": int(fy),
            "already_closed": already,
            "closure_status": (closure or {}).get("status"),
            "closure_date": (closure or {}).get("closed_at"),
            "books_balanced": balanced,
            "imbalance_amount": 0.0 if balanced else 1.0,
            "surplus": round(surplus, 2),
            "reserve_pct": pct,
            "proposed_transfer": transfer,
            "reserve_acc_id": (reserve or {}).get("id"),
            "reserve_acc_name": (reserve or {}).get("name"),
            "contra_acc_id": (contra or {}).get("id"),
            # A deficit year is still closeable: the close posts no journal
            # and records status 'no_surplus'. Gating on the transfer amount
            # would mean such a year could never be closed at all.
            "can_close": (blockers == ""),
            "blockers": blockers or None,
            "notes": notes or None,
        }

    def _fn_fy_close_reserve_appropriation(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = int(p.get("p1") or p.get("fy"))
        try:
            pct = min(max(float(p.get("p2") or p.get("reserve_pct") or 25.0), 0), 100)
        except (TypeError, ValueError):
            pct = 25.0
        created_by = p.get("p3") or p.get("created_by")

        existing = next(
            (c for c in self.tables.get("fy_closures", [])
             if c.get("society_id") == sid and c.get("financial_year") == fy
             and c.get("status") != "reversed"),
            None)
        if existing:
            return {
                "status": "already_closed",
                "financial_year": fy,
                "surplus": existing.get("surplus", 0.0),
                "reserve_pct": existing.get("reserve_pct", pct),
                "reserve_transferred": existing.get("reserve_transferred", 0.0),
                "reserve_acc_id": existing.get("reserve_acc_id"),
                "reserve_acc_name": existing.get("reserve_acc_name"),
                "journal_id": existing.get("journal_id"),
            }

        surplus, balanced = self._fy_close_figures(sid, fy)
        if not balanced:
            return {
                "status": "blocked_unbalanced",
                "financial_year": fy, "surplus": round(surplus, 2),
                "reserve_pct": pct, "reserve_transferred": 0,
                "reserve_acc_id": None, "reserve_acc_name": None,
                "journal_id": None,
            }

        transfer = round(max(surplus, 0.0) * pct / 100, 2)
        reserve = self._resolve_reserve_account(sid)
        contra = self._resolve_surplus_appropriation_account(sid)
        if transfer > 0 and (reserve is None or contra is None):
            return {
                "status": "blocked_no_accounts",
                "financial_year": fy, "surplus": round(surplus, 2),
                "reserve_pct": pct, "reserve_transferred": 0,
                "reserve_acc_id": (reserve or {}).get("id"),
                "reserve_acc_name": (reserve or {}).get("name"),
                "journal_id": None,
            }

        journal_id = None
        if transfer > 0:
            journal_id = self._next_id("transactions")
            for acc_id, side, particulars in (
                (contra["id"], "Dr",
                 f"Statutory reserve appropriation: {pct:.2f}% of FY {fy} net surplus"),
                (reserve["id"], "Cr",
                 f"Transfer from Income & Expenditure A/c — statutory reserve appropriation (FY {fy})"),
            ):
                self.tables["transactions"].append({
                    "id": self._next_id("transactions"), "society_id": sid,
                    "journal_id": journal_id, "acc_id": acc_id, "entry_side": side,
                    "trx_date": f"{fy + 1}-03-31", "amount": transfer,
                    "acc_particulars": particulars, "mode": "journal",
                    "status": "paid", "source_table": "fy_close", "source_id": None,
                    "created_by": created_by,
                })

        self.tables["fy_closures"].append({
            "id": self._next_id("fy_closures"), "society_id": sid,
            "financial_year": fy, "surplus": round(surplus, 2),
            "reserve_pct": pct, "reserve_transferred": transfer,
            "reserve_acc_id": (reserve or {}).get("id"),
            "reserve_acc_name": (reserve or {}).get("name"),
            "contra_acc_id": (contra or {}).get("id"),
            "journal_id": journal_id,
            "status": "closed" if transfer > 0 else "no_surplus",
            "closed_by": created_by, "closed_at": "2026-04-01",
        })
        return {
            "status": "closed" if transfer > 0 else "no_surplus",
            "financial_year": fy, "surplus": round(surplus, 2),
            "reserve_pct": pct, "reserve_transferred": transfer,
            "reserve_acc_id": (reserve or {}).get("id"),
            "reserve_acc_name": (reserve or {}).get("name"),
            "journal_id": journal_id,
        }

    def _fn_gst_summary_fy(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        if fy is None:
            return [] if fetch_all else None
        fy_start = f"{int(fy)}-04-01"
        fy_end = f"{int(fy) + 1}-03-31"

        cgst_acc = None
        sgst_acc = None
        for acc in self.tables.get("accounts", []):
            if acc.get("society_id") != sid:
                continue
            name = (acc.get("name") or "").upper()
            if "CGST" in name:
                cgst_acc = acc.get("id")
            if "SGST" in name:
                sgst_acc = acc.get("id")

        bill_groups: dict = {}
        for r in self.tables.get("receivables", []):
            if r.get("society_id") != sid:
                continue
            pm = r.get("period_month") or ""
            if not (fy_start <= pm <= fy_end):
                continue
            bg = r.get("bill_group_id")
            if not bg:
                continue
            key = (pm, bg)
            if key not in bill_groups:
                bill_groups[key] = {
                    "maint_amount": 0.0,
                    "fund_amount": 0.0,
                    "has_gst": False,
                }
            desc = (r.get("description") or "").lower()
            base = float(r.get("base_amount", 0) or 0)
            if desc.startswith("maintenance"):
                bill_groups[key]["maint_amount"] += base
            elif desc.startswith("sinking fund") or desc.startswith("repair fund"):
                bill_groups[key]["fund_amount"] += base
            if "cgst" in desc or "sgst" in desc:
                bill_groups[key]["has_gst"] = True

        monthly: dict = {}
        for (pm, _bg), vals in bill_groups.items():
            entry = monthly.setdefault(pm, {
                "taxable_value": 0.0,
                "fund_amount": 0.0,
                "exempt_maint": 0.0,
                "gst_bills": 0,
                "exempt_bills": 0,
            })
            if vals["has_gst"]:
                entry["taxable_value"] += vals["maint_amount"]
                entry["fund_amount"] += vals["fund_amount"]
                entry["gst_bills"] += 1
            else:
                entry["exempt_maint"] += vals["maint_amount"] + vals["fund_amount"]
                entry["exempt_bills"] += 1

        txn_monthly: dict = {}
        for t in self.tables.get("transactions", []):
            if t.get("society_id") != sid or t.get("entry_side") != "Cr":
                continue
            trx_date = t.get("trx_date") or ""
            if not (fy_start <= trx_date <= fy_end):
                continue
            acc = t.get("acc_id")
            if acc not in (cgst_acc, sgst_acc):
                continue
            pm = trx_date[:7] + "-01"
            if pm not in txn_monthly:
                txn_monthly[pm] = {"cgst_collected": 0.0, "sgst_collected": 0.0}
            if acc == cgst_acc:
                txn_monthly[pm]["cgst_collected"] += float(t.get("amount", 0) or 0)
            else:
                txn_monthly[pm]["sgst_collected"] += float(t.get("amount", 0) or 0)

        all_months = sorted(set(list(monthly.keys()) + list(txn_monthly.keys())))
        rows = []
        for pm in all_months:
            mr = monthly.get(pm, {})
            mt = txn_monthly.get(pm, {})
            rows.append({
                "period_month": pm,
                "taxable_value": mr.get("taxable_value", 0.0),
                "cgst_collected": mt.get("cgst_collected", 0.0),
                "sgst_collected": mt.get("sgst_collected", 0.0),
                "exempt_value": mr.get("fund_amount", 0.0) + mr.get("exempt_maint", 0.0),
                "total_bills_gst_applicable": mr.get("gst_bills", 0),
                "total_bills_exempt": mr.get("exempt_bills", 0),
            })
        if fetch_all:
            return rows
        return rows[0] if rows else None

    def _fn_account_ledger_fy(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        acc_id = p.get("p1") or p.get("account_id")
        fy = p.get("p2") or p.get("fy")
        fy_start = f"{fy}-04-01"
        fy_end = f"{fy + 1}-03-31"
        txs = [r for r in self.tables.get("transactions", [])
               if r.get("society_id") == sid and r.get("acc_id") == acc_id
               and fy_start <= (r.get("trx_date") or "") <= fy_end]
        return txs if fetch_all else (txs[0] if txs else None)

    def _fn_trial_balance(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        accounts = [r for r in self.tables.get("accounts", []) if r.get("society_id") == sid]
        rows = []
        for a in accounts:
            txs = [r for r in self.tables.get("transactions", [])
                   if r.get("society_id") == sid and r.get("acc_id") == a.get("id")]
            dr = sum(float(r.get("amount", 0)) for r in txs if r.get("entry_side") == "Dr")
            cr = sum(float(r.get("amount", 0)) for r in txs if r.get("entry_side") == "Cr")
            rows.append({
                "account_name": a.get("name", ""),
                "dr_total": dr,
                "cr_total": cr,
                "balance": dr - cr,
            })
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_balance_sheet(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = p.get("p1") or p.get("fy")
        accounts = [r for r in self.tables.get("accounts", []) if r.get("society_id") == sid]
        dr_rows, cr_rows = [], []
        for a in accounts:
            drcr = a.get("drcr_account")
            if drcr is None:
                # Root or unmapped account — skip in fake balance sheet
                continue
            txs = [r for r in self.tables.get("transactions", [])
                   if r.get("society_id") == sid and r.get("acc_id") == a.get("id")]
            dr = sum(float(r.get("amount", 0)) for r in txs if r.get("entry_side") == "Dr")
            cr = sum(float(r.get("amount", 0)) for r in txs if r.get("entry_side") == "Cr")
            if drcr == "Dr":
                amount = dr - cr
            else:
                amount = cr - dr
            row = {"account_name": a.get("name", ""), "amount": amount}
            if drcr == "Dr":
                dr_rows.append(row)
            else:
                cr_rows.append(row)
        return {"dr_side": dr_rows, "cr_side": cr_rows,
                "total_dr": sum(r["amount"] for r in dr_rows),
                "total_cr": sum(r["amount"] for r in cr_rows)}

    # ── Statutory metadata helpers (mock for UP AOA demo) ─────────────────
    def _get_mock_statutory_head(self, account_id):
        """Mock UP AOA statutory head mapping for demo accounts."""
        mapping = {
            101: "IFMS_CORPUS",
            102: "RESERVE_FUND",
            103: "RESERVE_FUND",
            41: "TAX_PAYABLE",
            42: "TAX_PAYABLE",
            43: "TAX_PAYABLE",
            44: "TAX_PAYABLE",
            45: "TAX_PAYABLE",
            9: "SUNDRY_CREDITORS",
            3: "LOANS_TAKEN",
            26: "STAFF_BENEFITS_PAYABLE",
            28: "TAX_PAYABLE",
            2: "CAPITAL_ACCOUNT",
            5: "FIXED_ASSETS",
            6: "FIXED_ASSETS",
            61: "FIXED_ASSETS",
            62: "INVESTMENTS",
            63: "CASH_BANK",
            631: "CASH_BANK",
            634: "OTHER_ASSETS",
            6311: "CASH_BANK",
            6312: "CASH_BANK",
            632: "DEPOSITS_ASSETS",
            633: "CASH_BANK",
            64: "FIXED_ASSETS",
            65: "FIXED_ASSETS",
            66: "FIXED_ASSETS",
            67: "FIXED_ASSETS",
            7: "LOANS_GIVEN",
            8: "SUNDRY_DEBTORS",
            81: "SUNDRY_DEBTORS",
            82: "SUNDRY_DEBTORS",
            2311: "MAINTENANCE_INCOME",
            211: "INTEREST_INCOME",
            2111: "INTEREST_INCOME",
            2112: "OTHER_INCOME",
            213: "COMMON_PROFITS",
            212: "OTHER_INCOME",
            2312: "REPAIR_MAINTENANCE_EXP",
            2313: "ADMIN_EXPENSES",
            2314: "REPAIR_MAINTENANCE_EXP",
            2315: "ADMIN_EXPENSES",
            2316: "ADMIN_EXPENSES",
            2320: "REPAIR_MAINTENANCE_EXP",
            2321: "REPAIR_MAINTENANCE_EXP",
            2322: "REPAIR_MAINTENANCE_EXP",
            2323: "FINANCE_COSTS",
            235: "STAFF_EXPENSES",
            236: "ADMIN_EXPENSES",
            237: "REPAIR_MAINTENANCE_EXP",
            238: "REPAIR_MAINTENANCE_EXP",
            239: "REPAIR_MAINTENANCE_EXP",
            2310: "REPAIR_MAINTENANCE_EXP",
            24: "OTHER_EXPENSES",
            25: "OTHER_EXPENSES",
            231: "DEPRECIATION_EXP",
            2317: "OTHER_INCOME",
            2318: "MAINTENANCE_INCOME",
            2319: "OTHER_INCOME",
            29: "FINANCE_COSTS",
            # Test scenario G accounts
            633: "CASH_BANK",
            6311: "CASH_BANK",
            2: "CAPITAL_ACCOUNT",
            2311: "MAINTENANCE_INCOME",
            # Seeded equity/fund accounts (real UP_AOA_2010 ids, see
            # database/seed.py). 3220 and 3230 deliberately share the
            # RESERVE_FUND head — resolving between them is the job of
            # accounts.statutory_lock_pct, not of the head mapping.
            3210: "IFMS_CORPUS",
            3220: "RESERVE_FUND",
            3230: "RESERVE_FUND",
            # Scenario I fund ids
            201: "RESERVE_FUND",
            202: "RESERVE_FUND",
            203: "IFMS_CORPUS",
        }
        return mapping.get(account_id, "UNMAPPED")

    def _get_mock_statutory_label(self, account_id):
        """Mock UP AOA statutory head label for demo accounts."""
        head_labels = {
            "IFMS_CORPUS": "Interest-Free Maintenance Security Corpus",
            "RESERVE_FUND": "Reserve Fund (Common Profits Nucleus)",
            "TAX_PAYABLE": "Taxes Payable (GST/TDS/Property Tax)",
            "SUNDRY_CREDITORS": "Sundry Creditors",
            "LOANS_TAKEN": "Loans & Advances Taken",
            "STAFF_BENEFITS_PAYABLE": "Staff Benefits Payable (PF/Gratuity)",
            "CAPITAL_ACCOUNT": "Capital Account / Share Capital",
            "FIXED_ASSETS": "Fixed Assets (Immovable + Movable)",
            "INVESTMENTS": "Investments",
            "CASH_BANK": "Cash & Bank Balances",
            "OTHER_ASSETS": "Other Assets",
            "DEPOSITS_ASSETS": "Deposits (Asset Side)",
            "SUNDRY_DEBTORS": "Sundry Debtors (Maintenance Receivable)",
            "LOANS_GIVEN": "Loans & Advances Given",
            "MAINTENANCE_INCOME": "Maintenance Charges / Assessments",
            "INTEREST_INCOME": "Interest Income",
            "OTHER_INCOME": "Other Income",
            "COMMON_PROFITS": "Common Profits (Commercial/Common Area Income)",
            "REPAIR_MAINTENANCE_EXP": "Repair & Maintenance Expenses",
            "STAFF_EXPENSES": "Staff Salaries & Benefits",
            "ADMIN_EXPENSES": "Administrative Expenses",
            "FINANCE_COSTS": "Finance Costs / Interest",
            "DEPRECIATION_EXP": "Depreciation",
            "OTHER_EXPENSES": "Other Expenses",
        }
        head_code = self._get_mock_statutory_head(account_id)
        return head_labels.get(head_code, head_code)

    def _get_mock_statutory_section(self, drcr_account):
        """Determine statement section from drcr_account."""
        if drcr_account == "Dr":
            return "Assets"
        elif drcr_account == "Cr":
            return "Liabilities"
        return "Equity"

    def _get_mock_statutory_order(self, account_id):
        """Mock display order for statutory heads."""
        order_map = {
            "IFMS_CORPUS": 10, "RESERVE_FUND": 20, "COMMON_EXPENSES_PAYABLE": 30,
            "SUNDRY_CREDITORS": 40, "LOANS_TAKEN": 50, "STAFF_BENEFITS_PAYABLE": 60,
            "TAX_PAYABLE": 70, "OTHER_LIABILITIES": 80,
            "CAPITAL_ACCOUNT": 10, "ACCUMULATED_SURPLUS": 20, "CURRENT_YEAR_SURPLUS": 30,
            "FIXED_ASSETS": 10, "INVESTMENTS": 20, "CASH_BANK": 30,
            "SUNDRY_DEBTORS": 40, "LOANS_GIVEN": 50, "DEPOSITS_ASSETS": 60, "OTHER_ASSETS": 70,
            "MAINTENANCE_INCOME": 10, "COMMON_PROFITS": 20, "INTEREST_INCOME": 30, "OTHER_INCOME": 40,
            "REPAIR_MAINTENANCE_EXP": 10, "STAFF_EXPENSES": 20, "ADMIN_EXPENSES": 30,
            "FINANCE_COSTS": 40, "DEPRECIATION_EXP": 50, "OTHER_EXPENSES": 60,
        }
        head_code = self._get_mock_statutory_head(account_id)
        return order_map.get(head_code, 999)

    def _fn_create_poll(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        title = p.get("p1") or p.get("title", "Poll")
        new_id = self._next_id("polls")
        self.tables["polls"].append({
            "id": new_id, "society_id": sid, "title": title,
            "status": "open", "created_at": datetime.utcnow().isoformat(),
        })
        return {"poll_id": new_id}

    def _fn_edit_poll(self, p, fetch_one, fetch_all):
        pid = p.get("p0") or p.get("poll_id")
        row = next((r for r in self.tables.get("polls", []) if r.get("id") == pid), None)
        if row:
            return {"ok": True}
        return {"ok": False}

    def _fn_save_receipt(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        acc_id = p.get("p1") or p.get("acc_id")
        particulars = p.get("p2") or p.get("particulars", "")
        amt = float(p.get("p3") or p.get("amount", 0))
        entity_id = p.get("p4") or p.get("entity_id")
        role = p.get("p5") or p.get("role", "other")
        mode = p.get("p6") or p.get("mode", "cash")
        receipt_date = p.get("p7") or p.get("receipt_date") or date.today().isoformat()
        user_id = p.get("p8") or p.get("user_id")
        # R4 (separation of duties): EVERY receipt starts pending, whoever creates it; a different person confirms.
        status = "pending"
        new_id = self._next_id("receipts")
        row = {
            "id": new_id, "society_id": sid, "acc_id": acc_id, "particulars": particulars,
            "amount": amt, "entity_id": entity_id, "role": role, "mode": mode,
            "receipt_date": receipt_date, "user_id": user_id, "status": status,
        }
        self.tables["receipts"].append(dict(row))
        return {"receipt_id": new_id, "status": status}

    def _fn_verify_receipt(self, p, fetch_one, fetch_all):
        rid = p.get("p0") or p.get("receipt_id")
        row = next((r for r in self.tables.get("receipts", []) if r.get("id") == rid), None)
        if not row:
            return {"msg": "error: receipt not found"}
        if row.get("status") == "confirmed":
            return {"msg": "already confirmed"}
        row["status"] = "confirmed"
        row["confirmed_by"] = p.get("p1") or p.get("confirmed_by")
        row["confirmed_at"] = datetime.utcnow().isoformat()
        # Post to transactions
        tid = self._next_id("transactions")
        self.tables["transactions"].append({
            "id": tid, "society_id": row.get("society_id"), "acc_id": row.get("acc_id"),
            "amount": float(row.get("amount", 0)), "mode": row.get("mode", "cash"),
            "status": "paid", "trx_date": row.get("receipt_date"),
            "particulars": row.get("particulars"), "entry_side": "Cr",
            "receipt_id": rid,
        })
        return {"msg": "verified", "receipt_number": f"RCPT-{rid}-{tid}"}

    def _fn_save_expense(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        acc_id = p.get("p1") or p.get("acc_id")
        particulars = p.get("p2") or p.get("particulars", "")
        amt = float(p.get("p3") or p.get("amount", 0))
        user_id = p.get("p8") or p.get("user_id")
        rcm_applicable = p.get("p14") or p.get("rcm_applicable", False)
        rcm_category = p.get("p15") or p.get("rcm_category") or None
        user = next((u for u in self.tables.get("users", []) if u.get("id") == user_id), None)
        status = "confirmed" if (user and user.get("role") == "admin") else "pending"
        new_id = self._next_id("expenses")
        row = {
            "id": new_id, "society_id": sid, "acc_id": acc_id, "particulars": particulars,
            "amount": amt, "user_id": user_id, "status": status,
            "rcm_applicable": rcm_applicable, "rcm_category": rcm_category,
        }
        self.tables["expenses"].append(dict(row))
        if status == "confirmed" and rcm_applicable:
            self._fn_post_rcm_liability(None, None, None)
            rate = 5.0 if rcm_category == "gta" else 18.0
            cgst = round(amt * (rate / 2) / 100.0, 2)
            sgst = round(amt * (rate / 2) / 100.0, 2)
            # itc_eligible=True by default here (mirrors _fn_compute_rcm_liability's
            # fake, which is gated on the stubbed turnover being above threshold) —
            # so the Dr leg goes to Input Tax Credit (RCM), acc 634, not the
            # expense account.
            if cgst > 0:
                tid = self._next_id("transactions")
                self.tables["transactions"].append({
                    "id": tid, "society_id": sid, "acc_id": 634, "entity_id": None,
                    "amount": cgst, "mode": "journal", "status": "paid",
                    "trx_date": date.today().isoformat(),
                    "particulars": f"RCM CGST — {particulars}",
                    "entry_side": "Dr", "source_table": "expenses", "source_id": new_id,
                    "journal_id": 9999,
                })
                tid = self._next_id("transactions")
                self.tables["transactions"].append({
                    "id": tid, "society_id": sid, "acc_id": 43, "entity_id": None,
                    "amount": cgst, "mode": "journal", "status": "paid",
                    "trx_date": date.today().isoformat(),
                    "particulars": f"CGST Payable (RCM) — {particulars}",
                    "entry_side": "Cr", "source_table": "expenses", "source_id": new_id,
                    "journal_id": 9999,
                })
            if sgst > 0:
                tid = self._next_id("transactions")
                self.tables["transactions"].append({
                    "id": tid, "society_id": sid, "acc_id": 634, "entity_id": None,
                    "amount": sgst, "mode": "journal", "status": "paid",
                    "trx_date": date.today().isoformat(),
                    "particulars": f"RCM SGST — {particulars}",
                    "entry_side": "Dr", "source_table": "expenses", "source_id": new_id,
                    "journal_id": 9999,
                })
                tid = self._next_id("transactions")
                self.tables["transactions"].append({
                    "id": tid, "society_id": sid, "acc_id": 44, "entity_id": None,
                    "amount": sgst, "mode": "journal", "status": "paid",
                    "trx_date": date.today().isoformat(),
                    "particulars": f"SGST Payable (RCM) — {particulars}",
                    "entry_side": "Cr", "source_table": "expenses", "source_id": new_id,
                    "journal_id": 9999,
                })
        return {"expense_id": new_id, "status": status}

    def _fn_verify_expense(self, p, fetch_one, fetch_all):
        eid = p.get("p0") or p.get("expense_id")
        row = next((r for r in self.tables.get("expenses", []) if r.get("id") == eid), None)
        if not row:
            return {"msg": "error: expense not found"}
        if row.get("status") == "confirmed":
            return {"msg": "already confirmed"}
        row["status"] = "confirmed"
        row["confirmed_by"] = p.get("p1") or p.get("confirmed_by")
        tid = self._next_id("transactions")
        self.tables["transactions"].append({
            "id": tid, "society_id": row.get("society_id"), "acc_id": row.get("acc_id"),
            "amount": float(row.get("amount", 0)), "mode": "cash", "status": "paid",
            "trx_date": date.today().isoformat(), "particulars": row.get("particulars"),
            "entry_side": "Dr",
        })
        # RCM: mirrors _fn_save_expense's RCM branch — expenses confirmed via
        # this (pending-expense confirm) path previously never triggered RCM
        # liability posting at all.
        if row.get("rcm_applicable"):
            sid = row.get("society_id")
            acc_id = row.get("acc_id")
            particulars = row.get("particulars")
            amt = float(row.get("amount", 0))
            rcm_category = row.get("rcm_category")
            rate = 5.0 if rcm_category == "gta" else 18.0
            cgst = round(amt * (rate / 2) / 100.0, 2)
            sgst = round(amt * (rate / 2) / 100.0, 2)
            if cgst > 0:
                for side, acc, label in (("Dr", 634, f"RCM CGST — {particulars}"),
                                          ("Cr", 43, f"CGST Payable (RCM) — {particulars}")):
                    tid = self._next_id("transactions")
                    self.tables["transactions"].append({
                        "id": tid, "society_id": sid, "acc_id": acc, "entity_id": None,
                        "amount": cgst, "mode": "journal", "status": "paid",
                        "trx_date": date.today().isoformat(), "particulars": label,
                        "entry_side": side, "source_table": "expenses", "source_id": eid,
                        "journal_id": 9998,
                    })
            if sgst > 0:
                for side, acc, label in (("Dr", 634, f"RCM SGST — {particulars}"),
                                          ("Cr", 44, f"SGST Payable (RCM) — {particulars}")):
                    tid = self._next_id("transactions")
                    self.tables["transactions"].append({
                        "id": tid, "society_id": sid, "acc_id": acc, "entity_id": None,
                        "amount": sgst, "mode": "journal", "status": "paid",
                        "trx_date": date.today().isoformat(), "particulars": label,
                        "entry_side": side, "source_table": "expenses", "source_id": eid,
                        "journal_id": 9998,
                    })
        return {"msg": "verified"}

    def _fn_current_financial_year(self, p, fetch_one, fetch_all):
        today = date.today()
        fy = today.year - 1 if today.month < 4 else today.year
        return {"current_fy": fy}

    def _fn_sync_concern_status(self, p, fetch_one, fetch_all):
        cid = p.get("p0") or p.get("concern_id")
        assigns = [r for r in self.tables.get("concerns_assigns", []) if r.get("concern_id") == cid]
        if not assigns:
            return {"status": "open"}
        statuses = [r.get("status") for r in assigns]
        if all(s == "closed" for s in statuses):
            return {"status": "closed"}
        if all(s in ("resolved", "closed") for s in statuses):
            return {"status": "resolved"}
        if any(s in ("assigned", "accepted", "bid_submitted") for s in statuses):
            return {"status": "assigned"}
        if any(s == "invited" for s in statuses):
            return {"status": "open"}
        return {"status": "open"}

    def _fn_check_noc_eligibility(self, p, fetch_one, fetch_all):
        apt_id = p.get("p0") or p.get("apartment_id")
        return {"eligible": True, "reason": "", "outstanding": 0}

    def _fn_apt_charges_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        apt_id = p.get("p1") or p.get("apartment_id")
        rows = [r for r in self.tables.get("payables", [])
                if r.get("society_id") == sid and r.get("apartment_id") == apt_id]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_ven_charges_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        ven_id = p.get("p1") or p.get("vendor_id")
        rows = [r for r in self.tables.get("payables", [])
                if r.get("society_id") == sid and r.get("vendor_id") == ven_id]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_security_list(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        rows = [r for r in self.tables.get("security_staff", []) if r.get("society_id") == sid]
        return rows if fetch_all else (rows[0] if rows else None)

    def _fn_resolve_bank_leg(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        for acc in self.tables.get("accounts", []):
            if acc.get("society_id") == sid and "Bank" in (acc.get("name") or ""):
                return acc.get("id", 633)
        return 633

    def _fn_resolve_tds_account(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        for acc in self.tables.get("accounts", []):
            if acc.get("society_id") == sid and (acc.get("name") or "").upper().find("TDS") >= 0:
                return acc.get("id")
        return None

    def _fn_resolve_gst_accounts(self, p, fetch_one, fetch_all):
        return {"cgst_acc_id": 401, "sgst_acc_id": 402}

    def _fn_resolve_rcm_gst_accounts(self, p, fetch_one, fetch_all):
        # Segregated RCM ledger heads (Phase 2) — distinct from the
        # regular output-GST accounts above.
        return {"cgst_acc_id": 43, "sgst_acc_id": 44, "igst_acc_id": 45, "itc_acc_id": 634}

    def _fn_compute_rcm_liability(self, p, fetch_one, fetch_all):
        society_id = p.get("p0") or p.get("society_id")
        expense_id = p.get("p1") or p.get("expense_id")
        expense = next(
            (r for r in self.tables.get("expenses", []) if r.get("id") == expense_id),
            None,
        )
        empty = {
            "taxable_value": 0, "cgst_amount": 0, "sgst_amount": 0, "igst_amount": 0,
            "cgst_acc_id": 43, "sgst_acc_id": 44, "igst_acc_id": 45, "itc_acc_id": 634,
            "itc_eligible": False,
        }
        if not expense:
            return empty
        # Registration gate (Phase 2): mirrors the real turnover-threshold
        # check — _fn_society_turnover_fy is stubbed at ₹25L, above the
        # ₹20L default, so this fake stays liable by default (matching
        # prior fake behavior) but honors an explicit override for tests
        # that want to exercise the below-threshold path.
        turnover = self._fn_society_turnover_fy(p, fetch_one, fetch_all)
        threshold = 2000000.0
        if turnover <= threshold:
            return empty
        amount = float(expense.get("amount", 0))
        rcm_cat = expense.get("rcm_category") or ""
        rate = 5.0 if rcm_cat == "gta" else 18.0
        # Fake DB doesn't model per-vendor/society state, so this fake
        # always takes the intra-state (CGST+SGST) branch — the IGST
        # branch is exercised only against the real SQL functions.
        cgst = round(amount * (rate / 2) / 100.0, 2)
        sgst = round(amount * (rate / 2) / 100.0, 2)
        return {
            "taxable_value": amount, "cgst_amount": cgst, "sgst_amount": sgst, "igst_amount": 0,
            "cgst_acc_id": 43, "sgst_acc_id": 44, "igst_acc_id": 45, "itc_acc_id": 634,
            "itc_eligible": True,
        }

    def _fn_post_rcm_liability(self, p, fetch_one, fetch_all):
        return None

    def _fn_pay_rcm_liability(self, p, fetch_one, fetch_all):
        return {"transaction_id": None, "rows_marked": 0, "total_paid": 0}

    def _fn_society_turnover_fy(self, p, fetch_one, fetch_all):
        return 2500000.0

    def _fn_verify_receivable(self, p, fetch_one, fetch_all):
        rec_id = p.get("p0") or p.get("receivable_id")
        confirmed_by = p.get("p1") or p.get("confirmed_by")
        mode = p.get("p2") or p.get("mode", "cash")
        amount = p.get("p3") or p.get("amount")
        rec = next((r for r in self.tables.get("receivables", []) if r.get("id") == rec_id), None)
        if not rec:
            return {"msg": "error: receivable not found"}
        residual = float(rec.get("amount", 0)) - float(rec.get("paid_amount", 0))
        take = float(amount) if amount is not None else residual
        take = min(take, residual)
        rec["paid_amount"] = float(rec.get("paid_amount", 0)) + take
        rec["status"] = "paid" if rec["paid_amount"] >= float(rec.get("amount", 0)) else "partial"
        rec["confirmed_by"] = confirmed_by
        rec["confirmed_at"] = datetime.utcnow().isoformat()
        tid = self._next_id("transactions")
        self.tables["transactions"].append({
            "id": tid,
            "society_id": rec.get("society_id"),
            "acc_id": rec.get("acc_id"),
            "amount": take,
            "mode": mode,
            "status": "paid",
            "trx_date": date.today().isoformat(),
            "particulars": rec.get("description"),
            "entry_side": "Cr",
            "entity_id": rec.get("entity_id"),
            "role": rec.get("role"),
            "source_table": "receivables",
            "source_id": rec_id,
            "journal_id": 9999,
        })
        return {"msg": "verified"}

    def _fn_verify_receivable_by_bill_group(self, p, fetch_one, fetch_all):
        bill_group_id = p.get("p0") or p.get("bill_group_id")
        confirmed_by = p.get("p1") or p.get("confirmed_by")
        mode = p.get("p2") or p.get("mode", "cash")
        amount = p.get("p3") or p.get("amount")
        recs = [r for r in self.tables.get("receivables", [])
                if r.get("bill_group_id") == bill_group_id and r.get("status") in ("pending", "partial", "unverified")]
        recs.sort(key=lambda r: (r.get("due_date") or "", r.get("id", 0)))
        remaining = float(amount) if amount is not None else sum(
            float(r.get("amount", 0)) - float(r.get("paid_amount", 0)) for r in recs)
        for rec in recs:
            if remaining <= 0:
                break
            residual = float(rec.get("amount", 0)) - float(rec.get("paid_amount", 0))
            take = min(remaining, residual)
            rec["paid_amount"] = float(rec.get("paid_amount", 0)) + take
            rec["status"] = "paid" if rec["paid_amount"] >= float(rec.get("amount", 0)) else "partial"
            rec["confirmed_by"] = confirmed_by
            rec["confirmed_at"] = datetime.utcnow().isoformat()
            tid = self._next_id("transactions")
            self.tables["transactions"].append({
                "id": tid,
                "society_id": rec.get("society_id"),
                "acc_id": rec.get("acc_id"),
                "amount": take,
                "mode": mode,
                "status": "paid",
                "trx_date": date.today().isoformat(),
                "particulars": rec.get("description"),
                "entry_side": "Cr",
                "entity_id": rec.get("entity_id"),
                "role": rec.get("role"),
                "source_table": "receivables",
                "source_id": rec.get("id"),
                "journal_id": 9999,
            })
            remaining -= take
        rid = self._next_id("receipts")
        self.tables.setdefault("receipts", []).append({
            "id": rid, "society_id": recs[0].get("society_id") if recs else None,
            "entity_id": recs[0].get("entity_id") if recs else None,
            "role": "apartment", "amount": (float(amount) if amount is not None else sum(
                float(r.get("amount", 0)) - float(r.get("paid_amount", 0)) for r in recs)) - remaining,
            "mode": mode, "status": "confirmed", "confirmed_by": confirmed_by,
        })
        return {"msg": "Bill group verified", "receipt_id": rid}

    def _fn_pay_apartment_dues_fifo(self, p, fetch_one, fetch_all):
        apt_id = p.get("p0") or p.get("apartment_id")
        amount = float(p.get("p1") or p.get("amount", 0))
        mode = p.get("p2") or p.get("mode", "cash")
        confirmed_by = p.get("p3") or p.get("confirmed_by")
        particulars = p.get("p4") or p.get("particulars", "Maintenance Payment")
        recs = [r for r in self.tables.get("receivables", [])
                if r.get("entity_id") == apt_id and r.get("role") == "apartment"
                and r.get("status") in ("pending", "partial")]
        recs.sort(key=lambda r: (r.get("due_date") or "", r.get("id", 0)))
        remaining = amount
        acc_totals = {}
        for rec in recs:
            if remaining <= 0:
                break
            residual = float(rec.get("amount", 0)) - float(rec.get("paid_amount", 0))
            take = min(remaining, residual)
            rec["paid_amount"] = float(rec.get("paid_amount", 0)) + take
            rec["status"] = "paid" if rec["paid_amount"] >= float(rec.get("amount", 0)) else "partial"
            rec["confirmed_by"] = confirmed_by
            rec["confirmed_at"] = datetime.utcnow().isoformat()
            acc_id = rec.get("acc_id")
            acc_totals[acc_id] = acc_totals.get(acc_id, 0) + take
            remaining -= take
        journal_id = 9999
        first_trx_id = None
        society_id = recs[0].get("society_id") if recs else 1
        for acc_id, total in acc_totals.items():
            tid = self._next_id("transactions")
            self.tables["transactions"].append({
                "id": tid,
                "society_id": society_id,
                "acc_id": acc_id,
                "amount": total,
                "mode": mode,
                "status": "paid",
                "trx_date": date.today().isoformat(),
                "particulars": particulars,
                "entry_side": "Cr",
                "entity_id": apt_id,
                "role": "apartment",
                "source_table": "receivables",
                "journal_id": journal_id,
            })
            if first_trx_id is None:
                first_trx_id = tid
        if first_trx_id is not None:
            tid = self._next_id("transactions")
            self.tables["transactions"].append({
                "id": tid,
                "society_id": society_id,
                "acc_id": 633,
                "amount": amount,
                "mode": mode,
                "status": "paid",
                "trx_date": date.today().isoformat(),
                "particulars": "Cash received - Maintenance Payment",
                "entry_side": "Dr",
                "entity_id": apt_id,
                "role": "apartment",
                "source_table": "receivables",
                "source_id": first_trx_id,
                "journal_id": journal_id,
            })
        # Excess overpayment: bank as maintenance Cr leg + advance-credit receivable
        if remaining > 0:
            tid = self._next_id("transactions")
            self.tables["transactions"].append({
                "id": tid,
                "society_id": society_id,
                "acc_id": 2311,
                "amount": remaining,
                "mode": mode,
                "status": "paid",
                "trx_date": date.today().isoformat(),
                "particulars": f"{particulars} (Advance)",
                "entry_side": "Cr",
                "entity_id": apt_id,
                "role": "apartment",
                "source_table": "receivables",
                "journal_id": journal_id,
            })
            self.tables["receivables"].append({
                "id": self._next_id("receivables"),
                "society_id": society_id,
                "entity_id": apt_id,
                "role": "apartment",
                "acc_id": 2311,
                "interest_acc_id": 2113,
                "description": "Advance Credit",
                "period_month": None,
                "base_amount": remaining,
                "interest_amount": 0,
                "interest_months_applied": 0,
                "amount": remaining,
                "paid_amount": 0,
                "paid_principal": 0,
                "due_date": None,
                "status": "credit",
                "confirmed_by": confirmed_by,
                "confirmed_at": datetime.utcnow().isoformat(),
                "created_at": datetime.utcnow().isoformat(),
                "bill_group_id": None,
            })
        allocated = amount - remaining
        return {
            "transaction_id": first_trx_id,
            "allocated": allocated,
            "unallocated": remaining,
            "journal_id": journal_id,
        }

    def _fn_apply_receivable_interest(self, p, fetch_one, fetch_all):
        return None


    def _today(self):
        return date.today()

    def _fn_tds_section_rate(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        section = p.get("p1") or p.get("section")
        discriminator = p.get("p2") or p.get("discriminator")
        rows = [r for r in self.tables.get("tds_section_rates", [])
                if r.get("society_id") == sid and r.get("section") == section
                and (r.get("discriminator") == discriminator or (r.get("discriminator") is None and discriminator is None))]
        if not rows:
            return None
        rows.sort(key=lambda r: str(r.get("effective_from", "")), reverse=True)
        return rows[0]

    def _fn_vendor_tds_cumulative_fy(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        vid = p.get("p1") or p.get("vendor_id")
        section = p.get("p2") or p.get("section")
        fy = str(p.get("p3") or p.get("fy"))
        exclude = p.get("p4") or p.get("exclude_expense_id")
        if not vid or not section:
            return {"cum": 0.0}
        fy_start = f"{int(fy)}-04-01"
        fy_end = f"{int(fy) + 1}-03-31"
        total = 0.0
        for e in self.tables.get("expenses", []):
            if (e.get("society_id") == sid and e.get("entity_id") == vid
                    and e.get("role") == "vendor"
                    and e.get("tds_section") == section
                    and e.get("status") == "confirmed"
                    and float(e.get("tds_pct", 0) or 0) > 0
                    and fy_start <= (e.get("expense_date") or "") <= fy_end
                    and (exclude is None or e.get("id") != exclude)):
                total += float(e.get("amount", 0) or 0)
        return {"cum": total}

    def _fn_compute_tds_pct(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        vid = p.get("p1") or p.get("vendor_id")
        section = p.get("p2") or p.get("section")
        discriminator = p.get("p3") or p.get("discriminator")
        fy = str(p.get("p4") or p.get("fy"))
        amount = float(p.get("p5") or p.get("amount") or 0)
        pan = p.get("p6", True)
        if pan is None or pan == "True" or pan == "true":
            pan = True
        elif pan in ("False", "false"):
            pan = False
        if not section or amount <= 0:
            return {"tds_pct": 0, "applies": False, "basis": "no-section-or-zero-amount"}
        rate_row = self._fn_tds_section_rate({"p0": sid, "p1": section, "p2": discriminator}, True, False)
        if not rate_row or rate_row.get("rate") is None:
            return {"tds_pct": 0, "applies": False, "basis": "section-not-configured"}
        rate = float(rate_row.get("rate", 0))
        if not pan:
            rate = float(rate_row.get("rate_no_pan") or rate)
        single = float(rate_row.get("single_bill_threshold", 0) or 0)
        annual = float(rate_row.get("annual_aggregate_threshold", 0) or 0)
        if single <= 0 or amount >= single:
            return {"tds_pct": rate, "applies": True, "basis": "single-bill"}
        if annual > 0:
            cum = float(self._fn_vendor_tds_cumulative_fy(
                {"p0": sid, "p1": vid, "p2": section, "p3": fy}, True, False).get("cum", 0))
            if (cum + amount) >= annual:
                return {"tds_pct": rate, "applies": True, "basis": "annual-aggregate"}
        return {"tds_pct": 0, "applies": False, "basis": "below-threshold"}

    def _fn_is_capital_account(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        acc_id = p.get("p1") or p.get("acc_id")
        if acc_id is None:
            return {"cap": False}
        cur = acc_id
        for _ in range(20):
            row = next((a for a in self.tables.get("accounts", [])
                        if a.get("id") == cur and a.get("society_id") == sid), None)
            if not row:
                return {"cap": False}
            if row.get("tab_name") == "InExp":
                return {"cap": False}
            if row.get("parent_account_id") is None:
                return {"cap": True}
            cur = row.get("parent_account_id")
        return {"cap": False}

    def _fn_tds_summary_fy(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = str(p.get("p1") or p.get("fy"))
        quarter = int(p.get("p2") or p.get("quarter") or 1)
        tds_acc = self._fn_resolve_tds_account({"p0": sid, "society_id": sid}, True, False)
        if tds_acc is None:
            return []
        # quarter start (FY runs Apr-Mar)
        fy_year = int(fy)
        q_month = 1 if quarter == 4 else (quarter - 1) * 3 + 4
        q_year = fy_year + 1 if quarter == 4 else fy_year
        q_start = f"{q_year}-{q_month:02d}-01"
        m = q_month + 2
        y2 = q_year
        if m > 12:
            m -= 12
            y2 += 1
        import calendar
        last_day = calendar.monthrange(y2, m)[1]
        q_end = f"{y2}-{m:02d}-{last_day:02d}"
        rows = []
        tds_rows = [t for t in self.tables.get("transactions", [])
                    if t.get("society_id") == sid and t.get("acc_id") == tds_acc
                    and t.get("entry_side") == "Cr" and t.get("source_table") == "expenses"]
        for t in tds_rows:
            trx_date = t.get("trx_date") or ""
            if not (q_start <= trx_date <= q_end):
                continue
            eid = t.get("source_id")
            expense = next((e for e in self.tables.get("expenses", []) if e.get("id") == eid), None)
            if not expense or expense.get("status") != "confirmed":
                continue
            vid = expense.get("entity_id")
            vendor = next((v for v in self.tables.get("vendors", []) if v.get("id") == vid), None) or {}
            pan = (vendor.get("pan_number") or "").strip()
            gross = float(expense.get("amount", 0) or 0)
            tds = float(t.get("amount", 0) or 0)
            rows.append({
                "vendor_name": vendor.get("business_name"),
                "vendor_pan": vendor.get("pan_number"),
                "tds_section": expense.get("tds_section"),
                "gross_amount_paid": gross,
                "tds_deducted": tds,
                "net_paid": gross - tds,
                "payment_date": trx_date,
                "no_pan": not pan,
            })
        if fetch_one:
            return rows[0] if rows else None
        return rows

    def _fn_confirm_apartment_self_payment(self, p, fetch_one, fetch_all):
        receipt_id = p.get("p0") or p.get("receipt_id")
        confirmed_by = p.get("p1") or p.get("confirmed_by")
        mode = p.get("p2") or p.get("mode", "cash")
        recs = [r for r in self.tables.get("receipts", [])
                if r.get("id") == receipt_id and r.get("status") == "pending"]
        if not recs:
            return {"msg": "Error: Receipt not found or not pending"}
        receipt = recs[0]
        receipt["status"] = "confirmed"
        receipt["confirmed_by"] = confirmed_by
        receipt["confirmed_at"] = datetime.utcnow().isoformat()

        apt_id = receipt.get("entity_id")
        amount = float(receipt.get("amount", 0) or 0)
        open_recs = [r for r in self.tables.get("receivables", [])
                     if r.get("entity_id") == apt_id and r.get("role") == "apartment"
                     and r.get("status") in ("pending", "partial")]
        open_recs.sort(key=lambda r: (r.get("due_date") or "", r.get("id", 0)))
        remaining = amount
        for rec in open_recs:
            if remaining <= 0:
                break
            residual = float(rec.get("amount", 0)) - float(rec.get("paid_amount", 0))
            take = min(remaining, residual)
            rec["paid_amount"] = float(rec.get("paid_amount", 0)) + take
            rec["status"] = "paid" if rec["paid_amount"] >= float(rec.get("amount", 0)) else "partial"
            rec["confirmed_by"] = confirmed_by
            rec["confirmed_at"] = datetime.utcnow().isoformat()
            remaining -= take

        return {"msg": f"Success: Payment confirmed — transaction #9999"}

    def _fn_report_apartment_payment_fifo(self, p, fetch_one, fetch_all):
        apartment_id = p.get("p0") or p.get("apartment_id")
        amount = float(p.get("p1") or p.get("amount", 0))
        mode = p.get("p2") or p.get("mode", "cash")
        reported_by = p.get("p3") or p.get("reported_by")
        particulars = p.get("p4") or p.get("particulars", "Maintenance Payment (Self-reported, FIFO)")
        reference = p.get("p5") or p.get("reference")
        receipt_id = self._next_id("receipts")
        self.tables["receipts"].append({
            "id": receipt_id,
            "society_id": 1,
            "user_id": reported_by,
            "entity_id": apartment_id,
            "role": "apartment",
            "receipt_date": date.today().isoformat(),
            "acc_id": None,
            "particulars": particulars,
            "amount": amount,
            "mode": mode,
            "transaction_id": reference,
            "status": "pending",
            "confirmed_by": None,
            "confirmed_at": None,
            "created_at": datetime.utcnow().isoformat(),
            "created_by": reported_by,
        })
        return {"receipt_id": receipt_id, "status": "Success: Payment reported (FIFO). Awaiting verification."}

    def _fn_self_report_receivable_by_bill_group(self, p, fetch_one, fetch_all):
        bill_group_id = p.get("p0") or p.get("bill_group_id")
        reported_by = p.get("p1") or p.get("reported_by")
        mode = p.get("p2") or p.get("mode", "cash")
        amount = float(p.get("p3") or p.get("amount", 0))
        reference = p.get("p4") or p.get("reference")
        if amount <= 0:
            return {"msg": "Error: amount must be > 0"}
        recs = [r for r in self.tables.get("receivables", [])
                if r.get("bill_group_id") == bill_group_id and r.get("status") in ("pending", "partial", "unverified")]
        if not recs:
            return {"msg": "Error: Bill group not found or nothing outstanding"}
        for rec in recs:
            rec["status"] = "unverified"
            rec["reported_amount"] = amount
            rec["reported_mode"] = mode
            rec["reported_reference"] = reference
            rec["reported_at"] = datetime.utcnow().isoformat()
            rec["reported_by"] = reported_by
        return {"msg": "Success: Payment reported. Awaiting verification."}

    def _fn_reject_apartment_self_payment(self, p, fetch_one, fetch_all):
        p_type = p.get("p0") or p.get("type")
        p_id = p.get("p1") or p.get("id")
        confirmed_by = p.get("p2") or p.get("confirmed_by")
        penalty = float(p.get("p3") or p.get("penalty_amount", 0))
        if p_type == "receipt":
            recs = [r for r in self.tables.get("receipts", [])
                    if r.get("id") == int(p_id) and r.get("status") == "pending"]
            if not recs:
                return {"msg": "Error: Receipt not found or not pending."}
            recs[0]["status"] = "rejected"
            recs[0]["confirmed_by"] = confirmed_by
            recs[0]["confirmed_at"] = datetime.utcnow().isoformat()
        elif p_type == "bill_group":
            recs = [r for r in self.tables.get("receivables", [])
                    if r.get("bill_group_id") == p_id and r.get("status") == "unverified"]
            if not recs:
                return {"msg": "Error: Bill group not found or not unverified."}
            for rec in recs:
                rec["status"] = "pending"
                rec["reported_amount"] = None
                rec["reported_mode"] = None
                rec["reported_reference"] = None
                rec["reported_at"] = None
                rec["reported_by"] = None
        else:
            return {"msg": "Error: Invalid type"}
        if penalty > 0:
            penalty_id = self._next_id("receivables")
            self.tables["receivables"].append({
                "id": penalty_id,
                "society_id": 1,
                "entity_id": recs[0].get("entity_id") if recs else 0,
                "role": "apartment",
                "acc_id": 2311,
                "description": "Bank Bounce Penalty",
                "period_month": date.today().isoformat(),
                "base_amount": penalty,
                "amount": penalty,
                "paid_amount": 0,
                "paid_principal": 0,
                "due_date": date.today().isoformat(),
                "status": "pending",
            })
        return {"msg": "Success: Payment rejected."}

    def _fn_income_tax_summary_fy(self, p, fetch_one, fetch_all):
        sid = p.get("p0") or p.get("society_id")
        fy = int(p.get("p1") or p.get("fy"))
        fy_start = f"{fy}-04-01"
        fy_end = f"{fy+1}-03-31"
        totals = {}
        for t in self.tables.get("transactions", []):
            if t.get("society_id") != sid:
                continue
            trx_date = t.get("trx_date") or ""
            if not (fy_start <= trx_date <= fy_end):
                continue
            if t.get("status") != "paid":
                continue
            acc_id = t.get("acc_id")
            account = next((a for a in self.tables.get("accounts", []) if a.get("id") == acc_id), None)
            if not account:
                continue
            nature = account.get("mutuality_nature") or "non_mutual"
            side = t.get("entry_side")
            if side not in ("Cr", "Dr"):
                continue
            category = "Income" if side == "Cr" else "Expense"
            key = (category, nature)
            totals[key] = totals.get(key, 0.0) + float(t.get("amount", 0) or 0)
        rows = []
        for nature in ("mutual", "non_mutual"):
            for category in ("Income", "Expense"):
                amt = totals.get((category, nature), 0.0)
                if amt != 0:
                    rows.append({
                        "category": category,
                        "nature": nature,
                        "total_amount": amt,
                    })
        if fetch_one:
            return rows[0] if rows else None
        return rows


def reset_fake_db():
    FakeDB._instance = None
