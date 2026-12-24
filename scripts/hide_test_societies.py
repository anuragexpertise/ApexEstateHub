#!/usr/bin/env python3
"""Hide societies left behind by live tests from the sign-in list and stop billing their dummy flats.

Nothing is deleted: audit and ledger records are append-only.

    python scripts/hide_test_societies.py                 # list only
    python scripts/hide_test_societies.py --apply         # hide the "Bill hold <id>" societies
    python scripts/hide_test_societies.py --apply --id 12 # also hide society 12 (repeatable)
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import psycopg2  # noqa: E402

from database.db_config import connection_params, describe_target  # noqa: E402

TEST_NAME = re.compile(r"Bill hold [0-9a-f]{8}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--id", type=int, action="append", default=[])
    args = ap.parse_args()
    print("Database:", describe_target())
    conn = psycopg2.connect(**connection_params())
    with conn, conn.cursor() as cur:
        cur.execute("SELECT id, name FROM societies ORDER BY id")
        rows = cur.fetchall()
        targets = [i for i, n in rows if TEST_NAME.fullmatch(n) or i in args.id]
        for i, n in rows:
            print(f"  {'HIDE' if i in targets else 'keep'}  {i:>5}  {n}")
        if not args.apply or not targets:
            print(f"{len(targets)} to hide. Nothing changed.")
            return
        cur.execute("ALTER TABLE societies ADD COLUMN IF NOT EXISTS login_hidden BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("UPDATE societies SET login_hidden = TRUE WHERE id = ANY(%s)", (targets,))
        # The billing function skips any society whose onboarding is not 'active'. Flats with dues cannot be deactivated.
        cur.execute("UPDATE societies SET onboarding_state = 'registered' WHERE id = ANY(%s)", (targets,))
        print(f"Hid {len(targets)} societies.")
    conn.close()


if __name__ == "__main__":
    main()
