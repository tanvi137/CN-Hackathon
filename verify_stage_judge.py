import os


def main():
    engine = connection = None
    previous_database_url = None
    database_url_was_set = False
    previous_environment = None
    environment_was_set = False
    stage = "configuration_loading"
    diagnostics = []
    result = None

    try:
        stage = "configuration_loading"
        database_url_was_set = "DATABASE_URL" in os.environ
        previous_database_url = os.environ.get("DATABASE_URL")
        environment_was_set = "ENVIRONMENT" in os.environ
        previous_environment = os.environ.get("ENVIRONMENT")

        from dotenv import dotenv_values
        from sqlalchemy import text
        from sqlalchemy.engine import make_url

        configured_url = (
            previous_database_url
            or dotenv_values(".env").get("DATABASE_URL")
        )
        if not configured_url:
            raise RuntimeError("Database configuration unavailable")

        stage = "database_url_parsing"
        source_url = make_url(configured_url)

        stage = "mysql_backend_check"
        if source_url.get_backend_name() != "mysql":
            raise RuntimeError("Expected MySQL")

        stage = "target_database_configuration"
        target_url = source_url.set(
            database="hidden_scroll_stage_existing"
        )
        if target_url.database != "hidden_scroll_stage_existing":
            raise RuntimeError("Unexpected database")

        stage = "process_database_configuration"
        os.environ["DATABASE_URL"] = target_url.render_as_string(
            hide_password=False
        )
        stage = "process_environment_configuration"
        os.environ["ENVIRONMENT"] = "test"

        stage = "project_imports"
        from app.auth import verify_password
        from app.database import engine as configured_engine

        stage = "database_identity_check"
        if configured_engine.url.database != "hidden_scroll_stage_existing":
            raise RuntimeError("Unexpected database")

        stage = "mysql_connection"
        engine = configured_engine
        connection = engine.connect()

        stage = "mysql_connection_options"
        connection = connection.execution_options(
            isolation_level="AUTOCOMMIT"
        )

        stage = "read_only_transaction"
        connection.exec_driver_sql("START TRANSACTION READ ONLY")

        stage = "account_lookup"
        stored_hash = connection.execute(
            text(
                "SELECT password_hash FROM users "
                "WHERE email = :email LIMIT 1"
            ),
            {"email": "judge@example.com"},
        ).scalar_one_or_none()

        if stored_hash is None:
            result = "account_lookup: not_found"
        else:
            stage = "password_verification"
            verified = verify_password(
                "testing-password-123",
                stored_hash,
            )
            result = "PASS" if verified else "password_verification: mismatch"

    except Exception as exc:
        diagnostics.append((stage, type(exc).__name__))
    finally:
        if connection is not None:
            stage = "read_only_transaction_rollback"
            try:
                connection.exec_driver_sql("ROLLBACK")
            except Exception as exc:
                diagnostics.append((stage, type(exc).__name__))

            stage = "connection_close"
            try:
                connection.close()
            except Exception as exc:
                diagnostics.append((stage, type(exc).__name__))

        if engine is not None:
            stage = "engine_dispose"
            try:
                engine.dispose()
            except Exception as exc:
                diagnostics.append((stage, type(exc).__name__))

        stage = "process_database_configuration_restore"
        try:
            if database_url_was_set:
                os.environ["DATABASE_URL"] = previous_database_url
            else:
                os.environ.pop("DATABASE_URL", None)
        except Exception as exc:
            diagnostics.append((stage, type(exc).__name__))

        stage = "process_environment_configuration_restore"
        try:
            if environment_was_set:
                os.environ["ENVIRONMENT"] = previous_environment
            else:
                os.environ.pop("ENVIRONMENT", None)
        except Exception as exc:
            diagnostics.append((stage, type(exc).__name__))

    if diagnostics:
        for failed_stage, exception_type in diagnostics:
            print(f"FAIL stage={failed_stage} exception={exception_type}")
    elif result is not None:
        print(result)
    else:
        print("FAIL stage=verification_result result=missing")


if __name__ == "__main__":
    main()
