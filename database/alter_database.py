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
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    args = parser.parse_args()

    sql_file = args.file or args.sql
    if not sql_file and not args.command:
        parser.print_help()
        sys.exit(0)

    print(f"Target: {describe_target()}")

    if not args.yes:
        confirm = input("\nApply alterations to the live database? Type ALTER to continue: ")
        if confirm != "ALTER":
            print("Cancelled.")
            sys.exit(0)

    conn = psycopg2.connect(**connection_params())
    try:
        if args.command:
            with conn.cursor() as cur:
                cur.execute(args.command)
            conn.commit()
            print("✓ Command executed")
        else:
            path = Path(sql_file)
            if not path.exists():
                print(f"ERROR: SQL file not found: {path}")
                sys.exit(1)
            with open(path) as f:
                conn.cursor().execute(f.read())
            conn.commit()
            print(f"✓ Applied {path}")
    except Exception as e:
        conn.rollback()
        print(f"ERROR: {e}")
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
