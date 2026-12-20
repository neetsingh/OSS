"""Create a local user without putting a password in command-line arguments."""

import argparse
import getpass
import sys

from argon2 import PasswordHasher
from sqlalchemy import text

from backend.core.session import api_session


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a local OSS user")
    parser.add_argument("username")
    parser.add_argument("--admin", action="store_true", help="Grant access across all partners")
    args = parser.parse_args()

    if sys.stdin.isatty():
        password = getpass.getpass("Password: ")
        confirmation = getpass.getpass("Confirm password: ")
    else:
        password = sys.stdin.readline().rstrip("\r\n")
        confirmation = sys.stdin.readline().rstrip("\r\n")
    if not password or password != confirmation:
        parser.error("Passwords must be nonempty and match")
    if len(password.encode("utf-8")) > 1024:
        parser.error("Password exceeds 1024 bytes")

    password_hash = PasswordHasher().hash(password)
    with api_session() as session:
        user_id = session.execute(
            text("""
                INSERT INTO oss.user_account (username, password_hash, is_admin)
                VALUES (:username, :password_hash, :is_admin)
                RETURNING user_id
            """),
            {"username": args.username, "password_hash": password_hash, "is_admin": args.admin},
        ).scalar_one()
    print(f"Created user {args.username} ({user_id})")


if __name__ == "__main__":
    main()
