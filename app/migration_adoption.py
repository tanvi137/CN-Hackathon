"""Read-only equivalence check before stamping a pre-Alembic installation."""

import json
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import mysql

from app.config import settings


MANIFEST = Path(__file__).resolve().parents[1] / "migrations" / "baseline_schema.json"


def check_existing_schema() -> list[str]:
    expected = json.loads(MANIFEST.read_text())["tables"]
    engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
    failures: list[str] = []
    try:
        inspector = inspect(engine)
        actual_tables = set(inspector.get_table_names()) - {"alembic_version"}
        expected_tables = set(expected)
        if actual_tables != expected_tables:
            failures.append("table set differs from baseline")
        for table_name in sorted(expected_tables & actual_tables):
            baseline = expected[table_name]
            columns = inspector.get_columns(table_name)
            actual_columns = {item["name"]: item for item in columns}
            if set(actual_columns) != set(baseline["columns"]):
                failures.append(f"{table_name}: column set differs")
                continue
            for column_name, definition in baseline["columns"].items():
                actual = actual_columns[column_name]
                actual_type = actual["type"].compile(dialect=mysql.dialect()).lower().split(" collate ", 1)[0]
                expected_type = definition["type"].lower()
                if actual_type == "tinyint(1)" and expected_type in {"bool", "boolean"}:
                    actual_type = expected_type
                if actual_type != expected_type:
                    failures.append(f"{table_name}.{column_name}: type differs")
                if actual["nullable"] != definition["nullable"]:
                    failures.append(f"{table_name}.{column_name}: nullability differs")
            primary = sorted(inspector.get_pk_constraint(table_name).get("constrained_columns") or [])
            if primary != baseline["primary_key"]:
                failures.append(f"{table_name}: primary key differs")
            fks = sorted(
                [
                    {
                        "columns": sorted(item["constrained_columns"]),
                        "table": item["referred_table"],
                        "target_columns": sorted(item["referred_columns"]),
                    }
                    for item in inspector.get_foreign_keys(table_name)
                ],
                key=lambda item: (item["columns"], item["table"], item["target_columns"]),
            )
            if fks != baseline["foreign_keys"]:
                failures.append(f"{table_name}: foreign keys differ")
            unique_sets = {
                tuple(sorted(item["column_names"]))
                for item in inspector.get_unique_constraints(table_name)
                if item.get("column_names")
            }
            unique_sets.update(
                tuple(sorted(item["column_names"]))
                for item in inspector.get_indexes(table_name)
                if item.get("unique") and item.get("column_names")
            )
            expected_uniques = {tuple(columns) for columns in baseline["unique_constraints"]}
            expected_uniques.update(
                tuple(item["columns"])
                for item in baseline["indexes"]
                if item["unique"]
            )
            if unique_sets != expected_uniques:
                failures.append(f"{table_name}: unique constraints differ")
            actual_indexes = {
                (tuple(item["column_names"]), bool(item.get("unique")))
                for item in inspector.get_indexes(table_name)
                if item.get("column_names")
            }
            expected_indexes = {
                (tuple(item["columns"]), item["unique"]) for item in baseline["indexes"]
            }
            if not expected_indexes.issubset(actual_indexes):
                failures.append(f"{table_name}: required indexes differ")
    finally:
        engine.dispose()
    return failures


if __name__ == "__main__":
    mismatches = check_existing_schema()
    if mismatches:
        print("Schema adoption check failed; do not stamp the baseline:")
        for mismatch in sorted(set(mismatches)):
            print(f"- {mismatch}")
        raise SystemExit(1)
    print("Read-only schema check passed. Review the result and backup before manually stamping 0001_baseline.")

