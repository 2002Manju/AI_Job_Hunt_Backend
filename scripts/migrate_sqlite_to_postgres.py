"""Migrate the local SQLite database into PostgreSQL/Supabase.

The command is dry-run by default. Set DATABASE_URL to the target Supabase
pooler URI, then pass --execute to write. The source SQLite database is never
modified.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import MetaData, Table, create_engine, inspect, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert


TABLE_ORDER = (
    "users",
    "jobs",
    "resumes",
    "candidate_profiles",
    "job_preferences",
    "job_matches",
    "saved_jobs",
    "applications",
    "notifications",
    "agent_runs",
)

FOREIGN_KEY_MAPS = {
    "resumes": {"user_id": "users"},
    "candidate_profiles": {"user_id": "users", "resume_id": "resumes"},
    "job_preferences": {
        "user_id": "users",
        "resume_id": "resumes",
        "active_resume_id": "resumes",
    },
    "job_matches": {
        "candidate_profile_id": "candidate_profiles",
        "resume_id": "resumes",
        "job_id": "jobs",
    },
    "saved_jobs": {"user_id": "users", "job_id": "jobs"},
    "applications": {"user_id": "users", "job_id": "jobs"},
    "notifications": {
        "user_id": "users",
        "job_id": "jobs",
        "match_id": "job_matches",
    },
}


def normalize_postgres_url(url: str) -> str:
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        default="ai_job_hunt.db",
        help="Path to the source SQLite database (default: ai_job_hunt.db)",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Write to Supabase. Without this flag, only row counts are shown.",
    )
    return parser.parse_args()


def read_rows(connection: Any, table: Table) -> list[dict[str, Any]]:
    return [dict(row._mapping) for row in connection.execute(select(table))]


def remap_foreign_keys(
    table_name: str,
    row: dict[str, Any],
    id_maps: dict[str, dict[Any, Any]],
) -> dict[str, Any] | None:
    remapped = dict(row)
    for column, parent_table in FOREIGN_KEY_MAPS.get(table_name, {}).items():
        value = remapped.get(column)
        if value is not None:
            mapped_value = id_maps[parent_table].get(value)
            if mapped_value is None:
                # SQLite does not enforce foreign keys by default. Do not let
                # old orphaned records abort the entire PostgreSQL migration.
                return None
            remapped[column] = mapped_value
    return remapped


def migrate() -> int:
    args = parse_args()
    load_dotenv()

    source_path = Path(args.source).resolve()
    if not source_path.is_file():
        raise SystemExit(f"Source SQLite database not found: {source_path}")

    target_url = normalize_postgres_url(os.getenv("DATABASE_URL", "").strip())
    if args.execute and not target_url.startswith("postgresql+psycopg2://"):
        raise SystemExit(
            "DATABASE_URL must be the Supabase PostgreSQL connection string before using --execute."
        )

    source_engine = create_engine(f"sqlite:///{source_path.as_posix()}")
    source_metadata = MetaData()
    source_metadata.reflect(bind=source_engine)

    missing_source = [name for name in TABLE_ORDER if name not in source_metadata.tables]
    if missing_source:
        raise SystemExit(f"Source database is missing tables: {', '.join(missing_source)}")

    with source_engine.connect() as source_connection:
        source_counts = {
            name: len(read_rows(source_connection, source_metadata.tables[name]))
            for name in TABLE_ORDER
        }

    print("Source: SQLite")
    for name, count in source_counts.items():
        print(f"  {name}: {count}")

    if not args.execute:
        print("Dry run complete. Set DATABASE_URL to Supabase and rerun with --execute.")
        return 0

    target_engine = create_engine(target_url, pool_pre_ping=True)
    target_metadata = MetaData()
    target_metadata.reflect(bind=target_engine)
    missing_target = [name for name in TABLE_ORDER if name not in target_metadata.tables]
    if missing_target:
        raise SystemExit(
            "Target database is missing tables. Deploy/start the backend first: "
            + ", ".join(missing_target)
        )

    id_maps: dict[str, dict[Any, Any]] = {name: {} for name in TABLE_ORDER}
    inserted_counts: dict[str, int] = {}
    skipped_counts: dict[str, int] = {}
    orphaned_counts: dict[str, int] = {}

    with source_engine.connect() as source_connection, target_engine.begin() as target_connection:
        for table_name in TABLE_ORDER:
            source_table = source_metadata.tables[table_name]
            target_table = target_metadata.tables[table_name]
            target_columns = set(target_table.c.keys())
            rows = read_rows(source_connection, source_table)
            inserted = 0
            skipped = 0
            orphaned = 0

            natural_key = None
            if table_name == "users":
                natural_key = "email"
            elif table_name == "jobs":
                natural_key = "content_hash"

            existing_by_natural: dict[Any, Any] = {}
            if natural_key and rows:
                keys = [row.get(natural_key) for row in rows if row.get(natural_key) is not None]
                if keys:
                    existing_by_natural = {
                        row[0]: row[1]
                        for row in target_connection.execute(
                            select(target_table.c[natural_key], target_table.c.id).where(
                                target_table.c[natural_key].in_(keys)
                            )
                        )
                    }

            for source_row in rows:
                source_id = source_row.get("id")
                if natural_key and source_row.get(natural_key) in existing_by_natural:
                    id_maps[table_name][source_id] = existing_by_natural[source_row[natural_key]]
                    skipped += 1
                    continue

                row = remap_foreign_keys(table_name, source_row, id_maps)
                if row is None:
                    skipped += 1
                    orphaned += 1
                    continue
                row = {key: value for key, value in row.items() if key in target_columns}

                # Authentication uses hashed_password. Never copy recoverable
                # plaintext passwords into the production database.
                if table_name == "users" and "raw_password" in row:
                    row["raw_password"] = None

                result = target_connection.execute(
                    postgres_insert(target_table).values(**row).on_conflict_do_nothing()
                )
                if result.rowcount:
                    inserted += 1
                else:
                    skipped += 1
                id_maps[table_name][source_id] = row.get("id", source_id)

            inserted_counts[table_name] = inserted
            skipped_counts[table_name] = skipped
            orphaned_counts[table_name] = orphaned
            print(
                f"  {table_name}: inserted={inserted}, skipped={skipped}, "
                f"orphaned={orphaned}"
            )

    print("Migration committed successfully.")
    print(f"Target tables verified: {len(inspect(target_engine).get_table_names())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(migrate())
