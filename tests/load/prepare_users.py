"""
Prepare an isolated pool of verified load-test users in PostgreSQL and issue
valid JWTs for them without triggering Gmail OTP emails during load tests.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")

from auth_service.utils import get_password_hash  # noqa: E402
from shared.auth.jwt import create_access_token  # noqa: E402
from datetime import timedelta  # noqa: E402


DEFAULT_PASSWORD = "LoadTestPass123!"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def ensure_load_users(count: int) -> list[dict]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    hashed_pw = get_password_hash(DEFAULT_PASSWORD).replace("'", "''")

    sql_lines = [
        "BEGIN;",
        "UPDATE users SET email = replace(email, '@loadtest.local', '@loadtest.example.com') "
        "WHERE email LIKE 'loadtest_user_%@loadtest.local';",
    ]
    emails = []
    for i in range(1, count + 1):
        email = f"loadtest_user_{i:04d}@loadtest.example.com"
        emails.append(email)
        sql_lines.append(
            f"INSERT INTO users (email, hashed_password, is_active, is_verified) "
            f"VALUES ('{email}', '{hashed_pw}', true, true) "
            f"ON CONFLICT (email) DO UPDATE SET hashed_password = EXCLUDED.hashed_password, is_verified = true;"
        )
    sql_lines.append(
        "INSERT INTO profiles (user_id) "
        "SELECT id FROM users WHERE email LIKE 'loadtest_user_%@loadtest.example.com' "
        "AND id NOT IN (SELECT user_id FROM profiles);"
    )
    sql_lines.append("COMMIT;")
    sql_lines.append(
        "SELECT id || '|' || email FROM users "
        "WHERE email LIKE 'loadtest_user_%@loadtest.example.com' ORDER BY id;"
    )

    sql_payload = "\n".join(sql_lines)
    proc = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "chat_postgres",
            "psql",
            "-U",
            os.getenv("POSTGRES_USER", "postgres"),
            "-d",
            os.getenv("POSTGRES_DB", "chat_db"),
            "-t",
            "-A",
        ],
        input=sql_payload,
        text=True,
        capture_output=True,
        check=True,
    )

    users = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        uid_str, email = line.split("|", 1)
        uid = int(uid_str)
        token = create_access_token(
            {"sub": str(uid), "email": email},
            expires_delta=timedelta(hours=12),
        )
        users.append(
            {
                "id": uid,
                "email": email,
                "password": DEFAULT_PASSWORD,
                "token": token,
            }
        )
        if len(users) >= count:
            break

    out_file = RESULTS_DIR / "test_users.json"
    out_file.write_text(json.dumps(users, indent=2), encoding="utf-8")
    print(f"Prepared {len(users)} verified load-test users -> {out_file}")
    return users


def main():
    parser = argparse.ArgumentParser(description="Prepare isolated load-test user pool")
    parser.add_argument("--count", type=int, default=250, help="Number of load-test users to prepare")
    args = parser.parse_args()
    ensure_load_users(args.count)


if __name__ == "__main__":
    main()
