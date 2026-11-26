"""Operator commands.

    python -m app.cli create-user --email ops@example.com --role admin
    python -m app.cli set-password --email ops@example.com   # also signs the user out
    python -m app.cli purge --dry-run                         # retention: old documents
    python -m app.cli sync-master                             # master data from the ERP now

Passwords are read from EXTRACT_CLI_PASSWORD or prompted for; never accepted as arguments.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.models import AuditEvent, Document, Role
from app.db.session import session_scope
from app.intake import storage
from app.services import auth


def _password() -> str:
    password = os.environ.get("EXTRACT_CLI_PASSWORD") or getpass.getpass("Password: ")
    if not password:
        sys.exit("A password is required")
    return password


def create_user(args: argparse.Namespace) -> None:
    with session_scope() as db:
        auth.create_user(db, args.email, _password(), Role(args.role), args.full_name or "")
    print(f"{args.email} created with role {args.role}")


def set_password(args: argparse.Namespace) -> None:
    password = _password()
    with session_scope() as db:
        auth.set_password(db, args.email, password)
    print(f"password of {args.email} changed; existing sessions revoked")


def purge(args: argparse.Namespace) -> None:
    """Delete documents (rows and stored files) older than EXTRACT_RETENTION_DAYS."""
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(days=settings.retention_days)
    with session_scope() as db:
        rows = list(
            db.execute(select(Document.id, Document.sha256).where(Document.created_at < cutoff))
        )
        if not args.dry_run and rows:
            db.execute(delete(Document).where(Document.id.in_([r.id for r in rows])))
            db.add(
                AuditEvent(
                    actor_type="system",
                    action="retention.purged",
                    details={"count": len(rows), "cutoff": cutoff.isoformat()},
                )
            )
    if not args.dry_run:
        for row in rows:
            storage.remove(settings.storage_dir, row.sha256)
    verb = "would delete" if args.dry_run else "deleted"
    print(f"{verb} {len(rows)} documents older than {cutoff:%Y-%m-%d}")


def sync_master(_args: argparse.Namespace) -> None:
    """Pull vendors, purchase orders and goods receipts from the configured ERP now."""
    from app.services import deliveries

    with session_scope() as db:
        counts = deliveries.sync_master(db, get_settings())
    print(counts or "no ERP configured (EXTRACT_ERP_PROVIDER=none)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("create-user")
    p.add_argument("--email", required=True)
    p.add_argument("--full-name")
    p.add_argument("--role", choices=[r.value for r in Role], default=Role.REVIEWER.value)
    p.set_defaults(func=create_user)
    p = sub.add_parser("set-password")
    p.add_argument("--email", required=True)
    p.set_defaults(func=set_password)
    p = sub.add_parser("sync-master")
    p.set_defaults(func=sync_master)
    p = sub.add_parser("purge")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=purge)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
