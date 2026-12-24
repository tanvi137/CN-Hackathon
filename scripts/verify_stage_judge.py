import os


EXPECTED_HOST = "127.0.0.1"
EXPECTED_PORT = 3306
EXPECTED_DATABASE = "hidden_scroll_stage_existing"


def main():
    original_env = {
        key: (key in os.environ, os.environ.get(key))
        for key in ("DATABASE_URL", "ENVIRONMENT")
    }
    application_engine = query_engine = raw_connection = None
    read_only_started = False
    verified = False

    try:
        from dotenv import dotenv_values
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        configured_url = (
            os.environ.get("DATABASE_URL")
            or dotenv_values(".env").get("DATABASE_URL")
        )
        if not configured_url:
            raise RuntimeError

        source_url = make_url(configured_url)
        if source_url.get_backend_name() != "mysql":
            raise RuntimeError

        target_url = source_url.set(
            host=EXPECTED_HOST,
            port=EXPECTED_PORT,
            database=EXPECTED_DATABASE,
            query={},
        )
        if (
            target_url.host != EXPECTED_HOST
            or target_url.port != EXPECTED_PORT
            or target_url.database != EXPECTED_DATABASE
        ):
            raise RuntimeError

        # Set process-only overrides before application imports validate settings.
        os.environ["DATABASE_URL"] = target_url.render_as_string(
            hide_password=False
        )
        os.environ["ENVIRONMENT"] = "test"

        from app.auth import verify_password
        from app.database import engine as application_engine

        if (
            application_engine.url.host != EXPECTED_HOST
            or application_engine.url.port != EXPECTED_PORT
            or application_engine.url.database != EXPECTED_DATABASE
        ):
            raise RuntimeError

        # Disable pre-ping so this query engine does not issue a health-check query.
        query_engine = create_engine(
            target_url,
            pool_pre_ping=False,
            pool_size=1,
            max_overflow=0,
        )

        raw_connection = query_engine.connect()
        connection = raw_connection.execution_options(
            isolation_level="AUTOCOMMIT"
        )
        connection.exec_driver_sql("START TRANSACTION READ ONLY")
        read_only_started = True

        stored_hash = connection.execute(
            text(
                "SELECT password_hash FROM users "
                "WHERE email = :email LIMIT 1"
            ),
            {"email": "judge@example.com"},
        ).scalar_one_or_none()

        verified = (
            stored_hash is not None
            and verify_password("testing-password-123", stored_hash)
        )

    except Exception:
        verified = False
    finally:
        if raw_connection is not None:
            if read_only_started:
                try:
                    raw_connection.exec_driver_sql("ROLLBACK")
                except Exception:
                    verified = False
            try:
                raw_connection.close()
            except Exception:
                verified = False

        for engine in (query_engine, application_engine):
            if engine is not None:
                try:
                    engine.dispose()
                except Exception:
                    verified = False

        for key, (was_set, previous_value) in original_env.items():
            try:
                if was_set:
                    os.environ[key] = previous_value
                else:
                    os.environ.pop(key, None)
            except Exception:
                verified = False

    print("PASS" if verified else "FAIL")


if __name__ == "__main__":
    main()
