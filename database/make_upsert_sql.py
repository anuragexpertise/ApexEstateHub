#!/usr/bin/env python3
"""
database/make_upsert_sql.py -- generate an IDEMPOTENT upgrade script from database/estatehub.sql.

    python3 database/alter_database.py --upsert --dry-run    # preview on the live database: runs everything, rolls back
    python3 database/alter_database.py --upsert              # apply
    python3 database/app_role.py --apply                     # then: re-grant the app role on the new objects

    python3 database/make_upsert_sql.py                      # only to LOOK at the SQL: writes it to the OS temp dir (never into the repo)

estatehub.sql stays the ONLY schema definition and the ONLY .sql file in the repository (a test enforces that), so the
upgrade script is generated in memory from it each time, never committed. It turns estatehub.sql into "bring an existing
database up to this schema, keep every row", so a live database never needs reset_database.py. Safe to run repeatedly.

What the generated script does (one transaction; any error rolls everything back):
  tables      CREATE TABLE IF NOT EXISTS; ADD COLUMN IF NOT EXISTS for every column; column TYPE / DEFAULT / NOT NULL are
              brought into line with the file (NOT NULL only when existing rows allow it, otherwise a NOTICE says which column)
  constraints CHECKs are synced to the file (a widened status list replaces the old one; stale CHECKs are dropped);
              UNIQUE / FOREIGN KEY are added when missing; named constraints are added when missing
  indexes     CREATE INDEX IF NOT EXISTS (an index whose DEFINITION changed under the same name is reported, not rebuilt)
  functions   CREATE OR REPLACE; if Postgres refuses (changed return type / parameter names) the old one is dropped and
              re-created; overloads left behind by a changed signature are dropped afterwards (they would bypass the checks)
  triggers    DROP TRIGGER IF EXISTS + CREATE (also resets a trigger someone disabled)
  views       DROP VIEW IF EXISTS + CREATE (grants are re-applied by app_role.py)
  data        reference INSERTs get ON CONFLICT DO NOTHING: live rows are never overwritten
Never dropped: tables, columns, rows, functions/triggers whose NAME is not in estatehub.sql (they are listed in a NOTICE).
"""
import hashlib, re, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "estatehub.sql"
OUT_NAME = "alter_upsert_current_schema.sql"

# ───────────────────────── statement splitter (honours $tag$ bodies, quotes, comments) ─────────────────────────
def split_statements(sql):
    out, i, n, start = [], 0, len(sql), 0
    tagre = re.compile(r'\$([A-Za-z_][A-Za-z_0-9]*)?\$')
    while i < n:
        c = sql[i]
        if c == '-' and sql.startswith('--', i):
            j = sql.find('\n', i); i = n if j < 0 else j + 1; continue
        if c == '/' and sql.startswith('/*', i):
            j = sql.find('*/', i); i = n if j < 0 else j + 2; continue
        if c == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'": i += 2; continue
                    break
                i += 1
            i += 1; continue
        if c == '"':
            j = sql.find('"', i + 1); i = j + 1; continue
        if c == '$':
            m = tagre.match(sql, i)
            if m:
                j = sql.find(m.group(0), m.end()); i = n if j < 0 else j + len(m.group(0)); continue
        if c == ';':
            out.append(sql[start:i + 1]); start = i + 1
        i += 1
    if sql[start:].strip(): out.append(sql[start:])
    return out

def split_leading_comments(s):
    lines = s.split('\n'); k = 0
    while k < len(lines) and (not lines[k].strip() or lines[k].lstrip().startswith('--')): k += 1
    return '\n'.join(lines[:k]), '\n'.join(lines[k:])

def strip_sql_comments(s):
    """Remove -- and /* */ comments outside quotes."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == '-' and s.startswith('--', i):
            j = s.find('\n', i); i = n if j < 0 else j; continue
        if c == '/' and s.startswith('/*', i):
            j = s.find('*/', i); i = n if j < 0 else j + 2; continue
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "'":
                    if j + 1 < n and s[j + 1] == "'": j += 2; continue
                    break
                j += 1
            out.append(s[i:j + 1]); i = j + 1; continue
        out.append(c); i += 1
    return ''.join(out)

def top_level_split(s, sep=','):
    parts, depth, cur, i, n = [], 0, [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "'":
                    if j + 1 < n and s[j + 1] == "'": j += 2; continue
                    break
                j += 1
            cur.append(s[i:j + 1]); i = j + 1; continue
        if c in '([': depth += 1
        elif c in ')]': depth -= 1
        if c == sep and depth == 0:
            parts.append(''.join(cur).strip()); cur = []
        else:
            cur.append(c)
        i += 1
    if ''.join(cur).strip(): parts.append(''.join(cur).strip())
    return parts

def matching_paren(s, open_idx):
    depth, i, n = 0, open_idx, len(s)
    while i < n:
        c = s[i]
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "'":
                    if j + 1 < n and s[j + 1] == "'": j += 2; continue
                    break
                j += 1
            i = j + 1; continue
        if c == '(': depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0: return i
        i += 1
    raise ValueError("unbalanced parentheses")

def squash(s): return re.sub(r'\s+', ' ', s).strip()
def q(s): return "'" + s.replace("'", "''") + "'"

# ───────────────────────── CREATE TABLE analysis ─────────────────────────
STOP_KW = re.compile(r'\b(NOT\s+NULL|NULL|CHECK|REFERENCES|UNIQUE|PRIMARY\s+KEY|CONSTRAINT|GENERATED|COLLATE|DEFERRABLE)\b', re.I)

def scan_default_expr(rest):
    m = re.search(r'\bDEFAULT\b', rest, re.I)
    if not m: return None
    i, n, depth = m.end(), len(rest), 0
    start = i
    while i < n:
        c = rest[i]
        if c == "'":
            j = i + 1
            while j < n:
                if rest[j] == "'":
                    if j + 1 < n and rest[j + 1] == "'": j += 2; continue
                    break
                j += 1
            i = j + 1; continue
        if c in '([': depth += 1
        elif c in ')]': depth -= 1
        elif depth == 0 and (i == start or rest[i - 1].isspace()):
            if STOP_KW.match(rest, i): break
        i += 1
    return rest[start:i].strip()

def scan_type(rest):
    i, n, depth = 0, len(rest), 0
    while i < n:
        c = rest[i]
        if c in '([': depth += 1
        elif c in ')]': depth -= 1
        elif depth == 0 and i > 0 and rest[i - 1].isspace():
            if re.match(r'DEFAULT\b', rest[i:], re.I) or STOP_KW.match(rest, i): break
        i += 1
    return squash(rest[:i])

def inline_checks(rest):
    res = []
    for m in re.finditer(r'\bCHECK\s*\(', rest, re.I):
        o = m.end() - 1
        res.append(rest[o:matching_paren(rest, o) + 1])
    return res

def column_info(item):
    m = re.match(r'"?([A-Za-z_][A-Za-z_0-9]*)"?\s+(.*)$', item, re.S)
    name, rest = m.group(1).lower(), m.group(2)
    rest_nocheck = rest
    info = dict(name=name, rest=rest, default=scan_default_expr(rest))
    info['checks'] = inline_checks(rest)
    info['type'] = scan_type(rest)
    info['serial'] = bool(re.match(r'(BIG|SMALL)?SERIAL\b', rest, re.I))
    info['generated'] = bool(re.search(r'\bGENERATED\b', rest, re.I))
    info['pk'] = bool(re.search(r'\bPRIMARY\s+KEY\b', rest, re.I))
    info['notnull'] = bool(re.search(r'\bNOT\s+NULL\b', rest, re.I))
    info['unique'] = bool(re.search(r'\bUNIQUE\b', rest, re.I)) and not info['pk']
    rm = re.search(r'\bREFERENCES\s+([A-Za-z_][A-Za-z_0-9]*)\s*(\(([^)]*)\))?', rest, re.I)
    info['ref'] = (rm.group(1).lower(), split_cols(rm.group(3)) if rm.group(3) else None) if rm else None
    return info

TABLE_CONSTRAINT = re.compile(r'(CONSTRAINT|UNIQUE|PRIMARY\s+KEY|FOREIGN\s+KEY|CHECK|EXCLUDE|LIKE)\b', re.I)

def analyse_table(stmt_body):
    stmt_body = strip_sql_comments(stmt_body)
    m = re.match(r'CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*\(', stmt_body, re.I)
    name = m.group(2).lower()
    o = m.end() - 1
    c = matching_paren(stmt_body, o)
    body = strip_sql_comments(stmt_body[o + 1:c])
    cols, cons = [], []
    for item in top_level_split(body):
        if TABLE_CONSTRAINT.match(item): cons.append(squash(item))
        else: cols.append(column_info(item))
    return name, cols, cons, m.end() - len(m.group(0)), c

def split_cols(txt): return [x.strip().strip('"').lower() for x in txt.split(',')]

# ───────────────────────── emitters ─────────────────────────
def emit_table(stmt_body, notnull_later):
    name, cols, cons, _, _ = analyse_table(stmt_body)
    out = []
    out.append(re.sub(r'^CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?', 'CREATE TABLE IF NOT EXISTS ', stmt_body.strip(), count=1, flags=re.I))

    adds, sets = [], []
    pk_cols = set()
    for con in cons:
        mp = re.match(r'(?:CONSTRAINT\s+\w+\s+)?PRIMARY\s+KEY\s*\(([^)]*)\)', con, re.I)
        if mp: pk_cols |= set(split_cols(mp.group(1)))
    for c in cols:
        rest = c['rest']
        has_default = bool(c['default']) or c['serial'] or c['generated']
        if c['notnull'] and not has_default and not c['pk']:
            rest = re.sub(r'\bNOT\s+NULL\b', '', rest, count=1, flags=re.I)
        adds.append(f"ADD COLUMN IF NOT EXISTS {c['name']} {squash(rest)}")
        if c['default'] and not c['generated']:
            sets.append(f"ALTER COLUMN {c['name']} SET DEFAULT {c['default']}")
        elif not c['default'] and not c['serial'] and not c['generated'] and not c['pk']:
            sets.append(f"ALTER COLUMN {c['name']} DROP DEFAULT")
    out.append(f"ALTER TABLE {name}\n    " + ",\n    ".join(adds) + ";")
    tb = type_sync_block(name, [c for c in cols if not c['serial'] and not c['generated']])
    if tb: out.append(tb)
    if sets:
        out.append(f"ALTER TABLE {name}\n    " + ",\n    ".join(sets) + ";")
    out.append(null_sync_block(name, cols, pk_cols))

    # CHECK sync (inline + table-level), UNIQUE / FK add-if-missing, named non-check constraints
    expected_checks = []     # (final_name or None, expr, colhint)
    uniques, fks, named_other = [], [], []
    for c in cols:
        for ex in c['checks']: expected_checks.append((None, ex, c['name']))
        if c['unique']: uniques.append([c['name']])
        if c['ref'] and not c['pk']:
            rt, rc = c['ref']; fks.append(([c['name']], rt, rc))
    for con in cons:
        mname = re.match(r'CONSTRAINT\s+([A-Za-z_][A-Za-z_0-9]*)\s+(.*)$', con, re.I | re.S)
        cname, body = (mname.group(1).lower(), mname.group(2)) if mname else (None, con)
        if re.match(r'CHECK\b', body, re.I):
            o = body.index('('); expected_checks.append((cname, body[o:matching_paren(body, o) + 1], None))
        elif re.match(r'UNIQUE\b', body, re.I):
            cl = re.match(r'UNIQUE\s*\(([^)]*)\)', body, re.I)
            if cl and cname is None: uniques.append(split_cols(cl.group(1)))
            elif cname: named_other.append((cname, body))
        elif re.match(r'FOREIGN\s+KEY\b', body, re.I):
            fm = re.match(r'FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+([A-Za-z_][A-Za-z_0-9]*)\s*(\(([^)]*)\))?', body, re.I)
            if cname is None and fm:
                fks.append((split_cols(fm.group(1)), fm.group(2).lower(), split_cols(fm.group(4)) if fm.group(4) else None))
            elif cname: named_other.append((cname, body))
        elif cname:
            named_other.append((cname, body))
        # unnamed PRIMARY KEY / EXCLUDE / LIKE: part of CREATE TABLE only

    if expected_checks:
        out.append(check_sync_block(name, expected_checks))
    for cols_ in uniques:
        out.append(unique_block(name, cols_))
    for (lc, rt, rc) in fks:
        out.append(fk_block(name, lc, rt, rc))
    for cname, body in named_other:
        out.append(named_constraint_block(name, cname, body))
    return "\n".join(out)

def check_sync_block(table, checks):
    lines = [f"DO $sync$\nDECLARE r record; v_defs text[] := ARRAY[]::text[]; v_new text;\nBEGIN"]
    scratch = []
    for idx, (cname, expr, colhint) in enumerate(checks, 1):
        sname = f"__ck{idx}_{table}"[:60]
        scratch.append((sname, cname, colhint))
        lines.append(f"    EXECUTE {q(f'ALTER TABLE {table} ADD CONSTRAINT {sname} CHECK {expr} NOT VALID')};")
    lines.append(f"""    -- the definitions the file expects, as Postgres normalises them
    SELECT COALESCE(array_agg(regexp_replace(pg_get_constraintdef(oid), ' NOT VALID$', '')), ARRAY[]::text[]) INTO v_defs
      FROM pg_constraint WHERE conrelid = {q(table)}::regclass AND contype = 'c' AND conname LIKE '\\_\\_ck%';
    -- drop CHECKs the file no longer has (or has changed)
    FOR r IN SELECT oid, conname, regexp_replace(pg_get_constraintdef(oid), ' NOT VALID$', '') AS d FROM pg_constraint
              WHERE conrelid = {q(table)}::regclass AND contype = 'c' AND conname NOT LIKE '\\_\\_ck%' LOOP
        IF NOT (r.d = ANY (v_defs)) THEN
            EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', r.conname);
            RAISE NOTICE '[upsert] CHECK % on {table} replaced/removed: %', r.conname, r.d;
        END IF;
    END LOOP;""")
    for sname, cname, colhint in scratch:
        final = cname or (f"{table}_{colhint}_check" if colhint else f"{table}_check")
        lines.append(f"""    IF EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = {q(table)}::regclass AND c.contype = 'c' AND c.conname NOT LIKE '\\_\\_ck%'
               AND regexp_replace(pg_get_constraintdef(c.oid), ' NOT VALID$', '') = (SELECT regexp_replace(pg_get_constraintdef(s.oid), ' NOT VALID$', '')
                    FROM pg_constraint s WHERE s.conrelid = {q(table)}::regclass AND s.conname = {q(sname)})) THEN
        EXECUTE {q(f'ALTER TABLE {table} DROP CONSTRAINT {sname}')};
    ELSE
        v_new := {q(final)};
        IF EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = {q(table)}::regclass AND conname = v_new) THEN v_new := v_new || '_' || substr(md5(random()::text), 1, 4); END IF;
        EXECUTE format('ALTER TABLE {table} RENAME CONSTRAINT %I TO %I', {q(sname)}, v_new);
        EXECUTE format('ALTER TABLE {table} VALIDATE CONSTRAINT %I', v_new);
        RAISE NOTICE '[upsert] CHECK % added on {table}', v_new;
    END IF;""")
    lines.append("END $sync$;")
    return "\n".join(lines)

def keyarray(cols): return "ARRAY[" + ",".join(q(c) for c in cols) + "]::text[]"

def unique_block(table, cols):
    return f"""DO $u$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = {q(table)}::regclass AND c.contype IN ('u', 'p')
        AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(c.conkey) WITH ORDINALITY k(attnum, ord)
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum) = {keyarray(cols)})
       AND NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = {q(table)}::regclass AND i.indisunique AND i.indpred IS NULL AND i.indexprs IS NULL
        AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(i.indkey::int2[]) WITH ORDINALITY k(attnum, ord)
              JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum) = {keyarray(cols)}) THEN
        EXECUTE {q(f'ALTER TABLE {table} ADD UNIQUE (' + ', '.join(cols) + ')')};
        RAISE NOTICE '[upsert] UNIQUE ({', '.join(cols)}) added on {table}';
    END IF;
END $u$;"""

def fk_block(table, lcols, rtable, rcols):
    refcols = f" ({', '.join(rcols)})" if rcols else ""
    cond_ref = (f" AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(c.confkey) WITH ORDINALITY k(attnum, ord) "
                f"JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum) = {keyarray(rcols)}") if rcols else ""
    return f"""DO $f$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = {q(table)}::regclass AND c.contype = 'f' AND c.confrelid = {q(rtable)}::regclass
        AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(c.conkey) WITH ORDINALITY k(attnum, ord)
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum) = {keyarray(lcols)}{cond_ref}) THEN
        EXECUTE {q(f'ALTER TABLE {table} ADD FOREIGN KEY (' + ', '.join(lcols) + f') REFERENCES {rtable}{refcols}')};
        RAISE NOTICE '[upsert] FOREIGN KEY ({', '.join(lcols)}) -> {rtable} added on {table}';
    END IF;
END $f$;"""

def named_constraint_block(table, cname, body):
    return f"""DO $n$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = {q(table)}::regclass AND conname = {q(cname)}) THEN
        EXECUTE {q(f'ALTER TABLE {table} ADD CONSTRAINT {cname} {squash(body)}')};
        RAISE NOTICE '[upsert] constraint {cname} added on {table}';
    END IF;
END $n$;"""

def type_sync_block(table, cols):
    if not cols: return ""
    decl = ", ".join(f"{c['name']} {c['type']}" for c in cols)
    return f"""DO $ty$
DECLARE r record;
BEGIN
    -- the types the file expects, as Postgres normalises them (a scratch table avoids parsing type names by hand)
    EXECUTE {q(f'CREATE TEMP TABLE pg_temp.__ty ({decl}) ON COMMIT DROP')};
    FOR r IN SELECT e.attname::text AS col, format_type(e.atttypid, e.atttypmod) AS exp, format_type(l.atttypid, l.atttypmod) AS live
               FROM pg_attribute e JOIN pg_attribute l ON l.attname = e.attname AND l.attrelid = {q(table)}::regclass AND NOT l.attisdropped
              WHERE e.attrelid = 'pg_temp.__ty'::regclass AND e.attnum > 0 AND NOT e.attisdropped LOOP
        IF r.exp <> r.live THEN
            EXECUTE format('ALTER TABLE {table} ALTER COLUMN %I DROP DEFAULT', r.col);
            EXECUTE format('ALTER TABLE {table} ALTER COLUMN %I TYPE %s USING %I::%s', r.col, r.exp, r.col, r.exp);
            RAISE NOTICE '[upsert] {table}.% type changed: % -> %', r.col, r.live, r.exp;
        END IF;
    END LOOP;
    DROP TABLE pg_temp.__ty;
END $ty$;"""

def null_sync_block(table, cols, pk_cols):
    nn = [c['name'] for c in cols if (c['notnull'] or c['pk'] or c['serial'] or c['name'] in pk_cols)]
    nl = [c['name'] for c in cols if c['name'] not in nn]
    alln = [c['name'] for c in cols]
    return f"""DO $nl$
DECLARE r record;
    v_nn text[] := {keyarray(nn)};
    v_nl text[] := {keyarray(nl)};
    v_all text[] := {keyarray(alln)};
BEGIN
    FOR r IN SELECT a.attname::text AS col, a.attnotnull AS nn FROM pg_attribute a
              WHERE a.attrelid = {q(table)}::regclass AND a.attnum > 0 AND NOT a.attisdropped LOOP
        IF NOT (r.col = ANY (v_all)) THEN
            RAISE NOTICE '[upsert] column {table}.% is in the database but not in estatehub.sql (left in place)', r.col;
        ELSIF r.col = ANY (v_nn) AND NOT r.nn THEN
            BEGIN
                EXECUTE format('ALTER TABLE {table} ALTER COLUMN %I SET NOT NULL', r.col);
                RAISE NOTICE '[upsert] {table}.% set NOT NULL', r.col;
            EXCEPTION WHEN not_null_violation THEN
                RAISE NOTICE '[upsert] {table}.% is NOT NULL in estatehub.sql but existing rows have NULL here: backfill it, then ALTER TABLE {table} ALTER COLUMN % SET NOT NULL', r.col, r.col;
            END;
        ELSIF r.col = ANY (v_nl) AND r.nn THEN
            EXECUTE format('ALTER TABLE {table} ALTER COLUMN %I DROP NOT NULL', r.col);
            RAISE NOTICE '[upsert] {table}.% NOT NULL dropped (estatehub.sql allows NULL)', r.col;
        END IF;
    END LOOP;
END $nl$;"""

def notnull_block(table, col):
    return f"""DO $nn$ BEGIN
    ALTER TABLE {table} ALTER COLUMN {col} SET NOT NULL;
EXCEPTION WHEN not_null_violation THEN
    RAISE NOTICE '[upsert] NOT NULL NOT applied to {table}.{col}: existing rows have NULL here. Backfill it, then ALTER TABLE {table} ALTER COLUMN {col} SET NOT NULL.';
END $nn$;"""

# ───────────────────────── functions ─────────────────────────
FN_HEAD = re.compile(r'CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(', re.I)

def parse_fn_args(body):
    # only the header is analysed (the argument list ends before RETURNS); comments inside it may hold apostrophes
    hm = re.search(r'\bRETURNS\b', body)
    body = strip_sql_comments(body[:hm.start()] if hm else body)
    m = FN_HEAD.match(body)
    o = m.end() - 1
    c = matching_paren(body, o)
    types = []
    for a in top_level_split(body[o + 1:c]):
        a = squash(a)
        if not a: continue
        a = re.split(r'\s+DEFAULT\s+|\s*=\s*', a, maxsplit=1, flags=re.I)[0].strip()
        mode = re.match(r'(INOUT|IN|OUT|VARIADIC)\s+', a, re.I)
        mode_s = mode.group(1).upper() if mode else 'IN'
        if mode: a = a[mode.end():]
        if mode_s == 'OUT': continue
        tok = a.split(' ', 1)
        # "name type..." (all functions here name their parameters); a bare type has no space unless multi-word
        if len(tok) == 2 and not re.match(r'(double|character|timestamp|time|bit|national)\b', a, re.I):
            a = tok[1]
        elif len(tok) == 2:
            a = tok[1] if not re.match(r'(double\s+precision|character\s+varying|timestamp\s|time\s|bit\s+varying)', a, re.I) else a
        types.append(a.strip())
    return m.group(1).lower(), types

def emit_function(body):
    name, types = parse_fn_args(body)
    sig = f"{name}({', '.join(types)})"
    create = re.sub(r'^CREATE\s+(OR\s+REPLACE\s+)?FUNCTION', 'CREATE OR REPLACE FUNCTION', body.strip().rstrip(';'), count=1, flags=re.I)
    assert '$fn$' not in create
    return f"""DO $up$
DECLARE r record; v_oid oid; v_sig text; v_sql text := $fn${create}$fn$;
BEGIN
    BEGIN
        EXECUTE v_sql;
    EXCEPTION WHEN invalid_function_definition THEN
        FOR r IN SELECT p.oid::regprocedure::text AS sig FROM pg_proc p
                  WHERE p.proname = {q(name)} AND p.pronamespace = 'public'::regnamespace AND p.prokind = 'f'
                    AND p.oid NOT IN (SELECT oid FROM _up_keep) LOOP
            v_sig := r.sig;
            EXECUTE 'DROP FUNCTION ' || v_sig;
            RAISE NOTICE '[upsert] function % dropped to change its definition', v_sig;
        END LOOP;
        EXECUTE v_sql;
    END;
    v_oid := to_regprocedure({q(sig)});
    IF v_oid IS NULL THEN RAISE EXCEPTION 'upsert generator: cannot resolve signature {sig}'; END IF;
    INSERT INTO _up_keep VALUES (v_oid);
END $up$;"""

# ───────────────────────── everything else ─────────────────────────
def emit_index(body):
    return re.sub(r'^(CREATE\s+(?:UNIQUE\s+)?INDEX)\s+(?!IF\s+NOT\s+EXISTS)', r'\1 IF NOT EXISTS ', body.strip(), count=1, flags=re.I)

def emit_trigger(body):
    m = re.match(r'CREATE\s+(?:CONSTRAINT\s+)?TRIGGER\s+([A-Za-z_][A-Za-z_0-9]*)\b.*?\bON\s+([A-Za-z_][A-Za-z_0-9]*)', body, re.I | re.S)
    return f"DROP TRIGGER IF EXISTS {m.group(1)} ON {m.group(2)};\n{body.strip()}", m.group(1).lower()

def emit_view(body):
    name = re.match(r'CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+([A-Za-z_][A-Za-z_0-9]*)', body, re.I).group(1).lower()
    return re.sub(r'^CREATE\s+OR\s+REPLACE\s+VIEW', 'CREATE VIEW', body.strip(), count=1, flags=re.I), name.lower()

def emit_insert(body):
    b = body.strip()
    if re.search(r'ON\s+CONFLICT', b, re.I) or re.search(r'\bNOT\s+EXISTS\b', b, re.I): return b
    return b.rstrip(';').rstrip() + "\nON CONFLICT DO NOTHING;"

def emit_alter_add_constraint(body):
    m = re.match(r'ALTER\s+TABLE\s+([A-Za-z_][A-Za-z_0-9]*)\s+ADD\s+CONSTRAINT\s+([A-Za-z_][A-Za-z_0-9]*)\s+(.*?);?\s*$', body.strip(), re.I | re.S)
    if m: return named_constraint_block(m.group(1).lower(), m.group(2).lower(), m.group(3))
    return body.strip()

def kind(body):
    b = squash(body).upper()
    for k in ['CREATE EXTENSION', 'CREATE TABLE', 'CREATE UNIQUE INDEX', 'CREATE INDEX', 'CREATE OR REPLACE FUNCTION', 'CREATE FUNCTION',
              'CREATE OR REPLACE VIEW', 'CREATE VIEW', 'CREATE CONSTRAINT TRIGGER', 'CREATE TRIGGER', 'CREATE SEQUENCE', 'INSERT INTO',
              'ALTER TABLE', 'COMMENT ON', 'DO $', 'SET ', 'UPDATE ', 'SELECT ', 'DROP ', 'GRANT', 'REVOKE', 'DELETE ', 'ALTER ']:
        if b.startswith(k): return k.strip()
    return 'OTHER'

def build():
    """Return (sql_text, summary) generated from estatehub.sql."""
    src = SRC.read_text(encoding='utf-8')
    digest = hashlib.sha256(src.encode()).hexdigest()[:16]
    stmts = split_statements(src)
    body_parts, notnull_later, tables, fnames, trigs, views, unknown = [], [], [], set(), [], [], []
    last_comment_flushed = False
    for raw in stmts:
        lead, body = split_leading_comments(raw)
        if not body.strip(): continue
        k = kind(body)
        if k == 'CREATE TABLE':
            t = analyse_table(body)[0]; tables.append(t); out = emit_table(body, notnull_later)
        elif k in ('CREATE INDEX', 'CREATE UNIQUE INDEX'): out = emit_index(body)
        elif k in ('CREATE OR REPLACE FUNCTION', 'CREATE FUNCTION'):
            fnames.add(parse_fn_args(body)[0]); out = emit_function(body)
        elif k in ('CREATE TRIGGER', 'CREATE CONSTRAINT TRIGGER'):
            out, tn = emit_trigger(body); trigs.append(tn)
        elif k in ('CREATE OR REPLACE VIEW', 'CREATE VIEW'):
            out, vn = emit_view(body); views.append(vn)
        elif k == 'CREATE SEQUENCE':
            out = re.sub(r'^CREATE\s+SEQUENCE\s+(?!IF)', 'CREATE SEQUENCE IF NOT EXISTS ', body.strip(), count=1, flags=re.I)
        elif k == 'INSERT INTO': out = emit_insert(body)
        elif k == 'ALTER TABLE': out = emit_alter_add_constraint(body)
        elif k in ('CREATE EXTENSION', 'COMMENT ON', 'DO $', 'SET', 'UPDATE', 'SELECT'): out = body.strip()
        else:
            unknown.append(squash(body)[:70]); out = body.strip()
        # keep the human comments that precede a statement (short ones only, to keep the file readable)
        cm = [l for l in lead.split('\n') if l.strip().startswith('--')]
        head = ("\n".join(cm[-3:]) + "\n") if cm and len(cm) <= 3 else ""
        body_parts.append(head + out)

    predrop = "-- views are dropped first (newest dependants first) and re-created in place below\n" + "\n".join(f"DROP VIEW IF EXISTS {v};" for v in reversed(views)) + "\n"
    header = f"""-- alter_upsert_current_schema.sql
-- GENERATED by database/make_upsert_sql.py from database/estatehub.sql (sha256 {digest}). Do not edit by hand:
-- change estatehub.sql and regenerate. Normally you never touch this file: alter_database.py --upsert builds and runs it.
--
-- Brings an EXISTING EstateHub database up to the current estatehub.sql WITHOUT reset_database.py and WITHOUT losing rows.
-- Idempotent: running it twice (or on a fresh install) changes nothing the second time. One transaction.
--
--     python3 database/alter_database.py --upsert --dry-run      # preview: runs everything, then rolls back
--     python3 database/alter_database.py --upsert                # apply
--     python3 database/app_role.py --apply                       # REQUIRED afterwards: new tables/views/functions need grants for estatehub_app
--     python3 database/legal_reference.py                        # optional: refresh the Acts / Rules / Bye-laws catalogue
--
-- Run it as the schema OWNER (not as estatehub_app). Take a backup first (pg_dump -Fc).
-- Never dropped: tables, columns, rows. Reference INSERTs use ON CONFLICT DO NOTHING (live rows are never overwritten).
-- Read the "[upsert]" lines it prints: what changed, what could not be applied (and how to fix it), and objects the database has that estatehub.sql no longer defines.

CREATE TEMP TABLE _up_keep (oid oid PRIMARY KEY) ON COMMIT DROP;
""" + predrop
    footer = f"""
-- ════════════════ clean-up of overloads left behind by changed signatures, and drift report ════════════════
DO $cleanup$
DECLARE r record;
    v_names text[] := ARRAY[{", ".join(q(n) for n in sorted(fnames))}];
    v_trigs text[] := ARRAY[{", ".join(q(n) for n in sorted(trigs))}];
    v_tabs  text[] := ARRAY[{", ".join(q(n) for n in sorted(tables))}];
BEGIN
    -- a changed signature leaves the OLD overload behind next to the new one; callers could still reach it and skip the new checks
    FOR r IN SELECT p.oid::regprocedure::text AS sig FROM pg_proc p
              WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f' AND p.proname = ANY (v_names)
                AND p.oid NOT IN (SELECT oid FROM _up_keep)
                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
        BEGIN
            EXECUTE 'DROP FUNCTION ' || r.sig;
            RAISE NOTICE '[upsert] stale overload dropped: %', r.sig;
        EXCEPTION WHEN dependent_objects_still_exist THEN
            RAISE WARNING '[upsert] stale overload % could not be dropped (something depends on it): drop it by hand after fixing the dependency', r.sig;
        END;
    END LOOP;
    -- informational only: objects the database has and estatehub.sql does not
    FOR r IN SELECT p.oid::regprocedure::text AS sig FROM pg_proc p
              WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f' AND p.proname <> ALL (v_names)
                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
        RAISE NOTICE '[upsert] function in database but not in estatehub.sql (left in place): %', r.sig;
    END LOOP;
    FOR r IN SELECT t.tgname, c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
              WHERE NOT t.tgisinternal AND c.relnamespace = 'public'::regnamespace AND t.tgname <> ALL (v_trigs) LOOP
        RAISE NOTICE '[upsert] trigger in database but not in estatehub.sql (left in place): % on %', r.tgname, r.relname;
    END LOOP;
    FOR r IN SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND c.relname <> ALL (v_tabs) LOOP
        RAISE NOTICE '[upsert] table in database but not in estatehub.sql (left in place): %', r.relname;
    END LOOP;
END $cleanup$;
"""
    sql = header + "\n\n".join(body_parts) + "\n" + footer
    summary = f"{len(tables)} tables, {len(fnames)} function names, {len(trigs)} triggers, {len(views)} views"
    if unknown: summary += "; UNHANDLED statements kept verbatim: " + " | ".join(unknown)
    return sql, summary


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / OUT_NAME
    sql, summary = build()
    out.write_text(sql, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB): {summary}")


if __name__ == "__main__":
    sys.exit(main())
