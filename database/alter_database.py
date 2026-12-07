#!/usr/bin/env python3
"""
EstateHub Database Alter Utility (post-go-live)
==============================================

Applies incremental schema/data changes to an EXISTING database.
Unlike reset_database.py (which drops everything) and migrate.py (which
requires an empty DB), this script runs ALTER/UPDATE statements against
the live database.

Usage:
    python3 database/alter_database.py --help
    python3 database/alter_database.py --file database/alter_001.sql
    python3 database/alter_database.py --command "ALTER TABLE foo ADD COLUMN bar int;"
    python3 database/alter_database.py --sql database/alter_001.sql --yes

Bring a live database up to the CURRENT estatehub.sql without resetting it (idempotent, keeps every row):

    python3 database/alter_database.py --upsert --dry-run     # preview: runs everything, prints the report, ROLLS BACK
    python3 database/alter_database.py --upsert               # apply (one transaction; any error rolls everything back)
    python3 database/app_role.py --apply                      # then re-grant estatehub_app on the new objects

--upsert generates the SQL in memory from database/estatehub.sql (database/make_upsert_sql.py); no .sql file is written.
--dry-run works with --file / --command / --upsert alike. Take a pg_dump first.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import psycopg2
from dotenv import load_dotenv

load_dotenv()
from db_config import connection_params, describe_target  # noqa: E402


def main():
    parser = argparse.ArgumentParser(
        description="Apply incremental ALTER statements to an existing EstateHub database"
    )
    parser.add_argument("--sql", default=None, help="Path to an SQL alter script (alias of --file)")
    parser.add_argument("--file", "-f", default=None, help="Path to an SQL alter script")
    parser.add_argument("--command", "-c", default=None, help="Single SQL statement to execute")
    parser.add_argument("--upsert", action="store_true",
                        help="Bring the database up to the current estatehub.sql (generated in memory, idempotent, keeps all rows)")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    parser.add_argument("--dry-run", action="store_true",
                        help="Run everything, print the [upsert] report, then ROLL BACK (no change is kept)")
    args = parser.parse_args()

    sql_file = args.file or args.sql
    if not sql_file and not args.command and not args.upsert:
        parser.print_help()
        sys.exit(0)
    if args.upsert and (sql_file or args.command):
        sys.exit("--upsert cannot be combined with --file / --command")

    print(f"Target: {describe_target()}")

    if not args.yes and not args.dry_run:
        confirm = input("\nApply alterations to the live database? Type ALTER to continue: ")
        if confirm != "ALTER":
            print("Cancelled.")
            sys.exit(0)

    conn = psycopg2.connect(**connection_params())

    class _Notices:
        """psycopg2 trims a real list to the last 50 notices, and the generated script raises ~1,000 harmless
        'already exists, skipping' ones, which would push the [upsert] report out. Any object with append() is accepted."""
        def __init__(self):
            self.items, self.shown = [], 0
        def append(self, msg):
            self.items.append(msg)

    notices = _Notices()
    conn.notices = notices

    def show_notices():
        """Print the generated script's own report lines ([upsert] ...); psycopg2 only collects notices, it never prints them."""
        for line in notices.items[notices.shown:]:
            if "[upsert]" in line:
                print("  " + line.strip().replace("NOTICE:  ", "").replace("WARNING:  ", "WARNING: "))
        notices.shown = len(notices.items)

    try:
        if args.command:
            sql_text, label = args.command, "Command"
        elif args.upsert:
            from make_upsert_sql import build
            sql_text, summary = build()
            label = "Upsert to current estatehub.sql"
            print(f"Generated from estatehub.sql: {summary}")
        else:
            path = Path(sql_file)
            if not path.exists():
                print(f"ERROR: SQL file not found: {path}")
                sys.exit(1)
            sql_text, label = path.read_text(encoding="utf-8"), str(path)
        with conn.cursor() as cur:
            cur.execute(sql_text)
        show_notices()
        if args.dry_run:
            conn.rollback()
            print(f"✓ {label}: ran OK. DRY RUN, rolled back (nothing changed)")
        else:
            conn.commit()
            print(f"✓ {label}: applied")
            if args.upsert:
                print("  Next: python3 database/app_role.py --apply   (grants for the new tables/views/functions)")
    except Exception as e:
        conn.rollback()
        show_notices()
        print(f"ERROR: {e}")
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
