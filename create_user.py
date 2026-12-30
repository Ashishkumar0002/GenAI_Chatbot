"""Run locally as the trusted operator; no passwords on the command line."""
import getpass
import sqlite3
from database.db import provision_user

if __name__ == "__main__":
    username = input("Local account username: ")
    password = getpass.getpass("Password (12+ characters): ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords did not match.")
    try:
        provision_user(username, password)
    except (sqlite3.IntegrityError, ValueError):
        raise SystemExit("Account already exists or credentials are invalid.")
    print("Account created.")
