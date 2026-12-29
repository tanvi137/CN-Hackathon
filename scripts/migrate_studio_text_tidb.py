"""Apply only the additive Studio text migration to the production TiDB cluster."""
import getpass
import ssl
import sys

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError


def main():
    host = input("TiDB host [gateway01.ap-northeast-1.prod.aws.tidbcloud.com]: ").strip() or "gateway01.ap-northeast-1.prod.aws.tidbcloud.com"
    user = input("TiDB username: ").strip()
    password = getpass.getpass("TiDB password (hidden): ")
    if not user or not password or "/" in host:
        raise SystemExit("Missing or invalid connection details.")
    engine = create_engine(
        URL.create("mysql+pymysql", username=user, password=password, host=host, port=4000, database="project_studio"),
        connect_args={"ssl": ssl.create_default_context()},
    )
    try:
        with engine.connect() as conn:
            versions = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            if versions == ["0012_studio_text_objects"] and inspect(conn).has_table("studio_text_objects"):
                print("Migration already applied.")
                return
            if versions != ["0011_student_password_reset"] or inspect(conn).has_table("studio_text_objects"):
                raise SystemExit("Unexpected schema state. No changes made.")
            print("This adds one private text-storage table and advances the migration version.")
            if input("Type MIGRATE TEXT to continue: ").strip() != "MIGRATE TEXT":
                raise SystemExit("Cancelled. No changes made.")
            conn.exec_driver_sql("CREATE TABLE studio_text_objects (storage_key VARCHAR(500) NOT NULL PRIMARY KEY, content MEDIUMBLOB NOT NULL)")
            conn.commit()
            conn.execute(text("UPDATE alembic_version SET version_num = :new WHERE version_num = :old"),
                         {"new": "0012_studio_text_objects", "old": "0011_student_password_reset"})
            conn.commit()
            print("Text migration completed.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError:
        sys.exit("Database operation failed. DDL may have committed. Review the schema before retrying.")
