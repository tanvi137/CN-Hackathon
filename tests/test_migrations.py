import os
import subprocess
import sys
from decimal import Decimal

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.migration_config import resolve_migration_database_url


def test_alembic_defaults_to_configured_database_without_test_mode():
    configured_url = "sqlite:///configured-development.db"
    assert resolve_migration_database_url(configured_url, {}) == configured_url


def test_alembic_test_mode_accepts_only_local_hidden_scroll_test():
    test_url = (
        "mysql+pymysql://hidden_scroll_tester:fixture-only@127.0.0.1:3308/hidden_scroll_test"
    )
    assert resolve_migration_database_url(
        "sqlite:///guard.sqlite",
        {"ALEMBIC_TARGET": "mysql-test", "MYSQL_TEST_DATABASE_URL": test_url},
    ) == test_url


def test_alembic_test_mode_requires_explicit_test_url():
    import pytest

    with pytest.raises(RuntimeError, match="MYSQL_TEST_DATABASE_URL is required"):
        resolve_migration_database_url(
            "sqlite:///guard.sqlite", {"ALEMBIC_TARGET": "mysql-test"}
        )


def test_alembic_test_mode_does_not_echo_malformed_url_details():
    import pytest

    with pytest.raises(RuntimeError, match="MYSQL_TEST_DATABASE_URL is malformed") as exc_info:
        resolve_migration_database_url(
            "sqlite:///guard.sqlite",
            {
                "ALEMBIC_TARGET": "mysql-test",
                "MYSQL_TEST_DATABASE_URL": "invalid-url-secret-marker",
            },
        )
    assert exc_info.value.__cause__ is None
    assert "secret-marker" not in str(exc_info.value)


def test_alembic_test_mode_rejects_other_databases_and_endpoints():
    import pytest

    base = "mysql+pymysql://tester:fixture-only@127.0.0.1:3308/{}"
    for invalid_url in (
        base.format("hidden_scroll"),
        base.format("hidden_scroll_dev"),
        "mysql+pymysql://tester:fixture-only@db.example:3308/hidden_scroll_test",
        "mysql+pymysql://tester:fixture-only@127.0.0.1:3306/hidden_scroll_test",
        "sqlite:///hidden_scroll_test",
    ):
        with pytest.raises(RuntimeError):
            resolve_migration_database_url(
                "sqlite:///guard.sqlite",
                {
                    "ALEMBIC_TARGET": "mysql-test",
                    "MYSQL_TEST_DATABASE_URL": invalid_url,
                },
            )


def test_alembic_rejects_unknown_explicit_target():
    import pytest

    with pytest.raises(RuntimeError, match="ALEMBIC_TARGET"):
        resolve_migration_database_url(
            "sqlite:///configured-development.db", {"ALEMBIC_TARGET": "production"}
        )


def _alembic(tmp_path, database_url, *args):
    project_root = os.path.dirname(os.path.dirname(__file__))
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [project_root, os.environ.get("PYTHONPATH")])
        ),
    }
    # Migration tests always own a disposable SQLite file. An exported
    # integration-test target must never redirect these upgrade/downgrade runs.
    env.pop("ALEMBIC_TARGET", None)
    env.pop("MYSQL_TEST_DATABASE_URL", None)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", os.path.join(project_root, "alembic.ini"), *args],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def test_alembic_test_helper_forces_disposable_sqlite_with_mysql_target_exported(tmp_path, monkeypatch):
    monkeypatch.setenv("ALEMBIC_TARGET", "mysql-test")
    monkeypatch.setenv(
        "MYSQL_TEST_DATABASE_URL",
        "mysql+pymysql://hidden_scroll_tester:fixture-only@127.0.0.1:3308/hidden_scroll_test",
    )
    database_url = f"sqlite:///{tmp_path / 'helper-safety.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0001_baseline")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001_baseline"
        assert "studio_evaluations" not in inspect(connection).get_table_names()
    engine.dispose()


def test_initial_baseline_decimal_upgrade_and_rollback_on_disposable_sqlite(tmp_path):
    db_file = tmp_path / "migration.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0001_baseline")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        weights = [
            ("Innovation & Originality", 0.25),
            ("Technical Execution", 0.30),
            ("Impact & Utility", 0.25),
            ("Craft & Presentation", 0.20),
        ]
        for order, (name, weight) in enumerate(weights, 1):
            connection.execute(
                text("INSERT INTO rubric_criteria (id,name,max_score,weight,display_order) VALUES (:id,:name,10,:weight,:ord)"),
                {"id": order, "name": name, "weight": weight, "ord": order},
            )
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (1,'Test','test@example.com','hash','PARTICIPANT')"))
        connection.execute(text("INSERT INTO teams (id,name,track,kamon_symbol,invite_code,created_by) VALUES (1,'Test team','Track','crest','ABCDEF',1)"))
        connection.execute(text("INSERT INTO submissions (id,team_id,title,tagline,description,repo_url,status) VALUES (1,1,'Title','Tagline','Description','https://example.com','SEALED')"))
        connection.execute(text("INSERT INTO judge_assignments (id,judge_id,submission_id,status) VALUES (1,1,1,'PENDING')"))
        connection.execute(text("INSERT INTO evaluations (id,assignment_id,total_weighted_score,is_finalized) VALUES (1,1,8.05,1)"))
        for criterion_id in range(1, 5):
            connection.execute(
                text("INSERT INTO criterion_scores (evaluation_id,criterion_id,score) VALUES (1,:id,8.05)"),
                {"id": criterion_id},
            )
        connection.execute(text("INSERT INTO leaderboard_publications (id,track,is_published,published_at) VALUES (1,'Track',1,'2025-01-01 00:00:00')"))
        connection.execute(text("INSERT INTO leaderboard_entries (id,publication_id,submission_id,team_name,weighted_score,rank,display_order) VALUES (1,1,1,'Test team',8.05,1,1)"))

    _alembic(tmp_path, database_url, "upgrade", "0002_hardening")
    with engine.connect() as connection:
        schema = inspect(connection)
        for table, column, expected in (
            ("rubric_criteria", "weight", "NUMERIC(5, 4)"),
            ("criterion_scores", "score", "NUMERIC(4, 2)"),
            ("evaluations", "total_weighted_score", "NUMERIC(4, 2)"),
            ("leaderboard_entries", "weighted_score", "NUMERIC(4, 2)"),
        ):
            assert str(next(item for item in schema.get_columns(table) if item["name"] == column)["type"]) == expected
        assert "document_scan_status" in {item["name"] for item in schema.get_columns("submissions")}
        assert Decimal(str(connection.execute(text("SELECT total_weighted_score FROM evaluations WHERE id=1")).scalar_one())) == Decimal("8.05")
        assert {"ix_team_members_user_team", "ix_judge_assignments_judge_assigned_id"}.issubset(
            {item["name"] for table in ("team_members", "judge_assignments") for item in schema.get_indexes(table)}
        )

    _alembic(tmp_path, database_url, "downgrade", "0001_baseline")
    with engine.connect() as connection:
        schema = inspect(connection)
        assert "document_scan_status" not in {item["name"] for item in schema.get_columns("submissions")}
        assert "FLOAT" in str(next(item for item in schema.get_columns("evaluations") if item["name"] == "total_weighted_score")["type"]).upper()
    _alembic(tmp_path, database_url, "upgrade", "head")
    engine.dispose()


def test_studio_project_context_migration_preserves_rows_and_blocks_destructive_downgrade(tmp_path):
    db_file = tmp_path / "studio-project-context.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0004_student_admin_identity")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role,is_active) VALUES (1,'Studio Student','context@example.com','hash','STUDENT',1)"))
        connection.execute(text("INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) VALUES (1,1,'Existing Studio','Education','Existing problem','Legacy objective text','Existing solution','active','2025-01-01','2025-01-01')"))
        connection.execute(text("INSERT INTO teams (id,name,track,kamon_symbol,invite_code,created_by) VALUES (1,'Legacy Team','Track','crest','ABCDEF',1)"))
        connection.execute(text("INSERT INTO submissions (id,team_id,title,tagline,description,repo_url,status) VALUES (1,1,'Legacy','Tagline','Description','https://example.com','SEALED')"))

    _alembic(tmp_path, database_url, "upgrade", "0005_studio_project_context")
    with engine.connect() as connection:
        schema = inspect(connection)
        project_columns = {column["name"] for column in schema.get_columns("studio_projects")}
        assert {
            "academic_level", "academic_period", "domain", "project_type",
            "constraints", "evaluation_expectations", "additional_context",
        }.issubset(project_columns)
        assert "studio_email_verification_tokens" in schema.get_table_names()
        assert "uq_studio_email_verification_token_hash" in {
            item["name"] for item in schema.get_unique_constraints("studio_email_verification_tokens")
        }
        token_fk = next(
            item for item in schema.get_foreign_keys("studio_email_verification_tokens")
            if item["constrained_columns"] == ["user_id"]
        )
        assert token_fk["referred_table"] == "users"
        existing = connection.execute(text(
            "SELECT owner_id,title,category,problem_statement,objectives,proposed_solution,status "
            "FROM studio_projects WHERE id=1"
        )).one()
        assert tuple(existing) == (
            1, "Existing Studio", "Education", "Existing problem", "Legacy objective text",
            "Existing solution", "active",
        )
        assert connection.execute(text("SELECT COUNT(*) FROM teams")).scalar_one() == 1
        assert connection.execute(text("SELECT COUNT(*) FROM submissions")).scalar_one() == 1

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE studio_projects SET academic_level='masters' WHERE id=1")
        )

    import pytest
    with pytest.raises(subprocess.CalledProcessError):
        _alembic(tmp_path, database_url, "downgrade", "0004_student_admin_identity")
    with engine.connect() as connection:
        assert "academic_level" in {item["name"] for item in inspect(connection).get_columns("studio_projects")}
    engine.dispose()


def test_studio_project_context_empty_downgrade_is_safe_on_disposable_sqlite(tmp_path):
    db_file = tmp_path / "studio-project-context-empty.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0005_studio_project_context")
    _alembic(tmp_path, database_url, "downgrade", "0004_student_admin_identity")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        schema = inspect(connection)
        assert "studio_email_verification_tokens" not in schema.get_table_names()
        assert "academic_level" not in {item["name"] for item in schema.get_columns("studio_projects")}
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0004_student_admin_identity"
    engine.dispose()


def test_studio_version_snapshot_migration_preserves_existing_versions_and_guards_downgrade(tmp_path):
    db_file = tmp_path / "studio-version-snapshot.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0005_studio_project_context")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role,is_active) VALUES (1,'Student','version@example.com','hash','STUDENT',1)"))
        connection.execute(text("INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) VALUES (1,1,'Studio project','Education','Problem statement','Objectives text','Solution text','active','2025-01-01','2025-01-01')"))
        connection.execute(text("INSERT INTO studio_project_versions (id,project_id,version_number,created_by_id,title,category,problem_statement,objectives,proposed_solution,created_at) VALUES (1,1,1,1,'Historical version','Education','Historical problem','Historical objectives','Historical solution','2025-01-01')"))
        connection.execute(text("INSERT INTO teams (id,name,track,kamon_symbol,invite_code,created_by) VALUES (1,'Legacy Team','Track','crest','ABCDEF',1)"))

    _alembic(tmp_path, database_url, "upgrade", "0006_studio_version_snapshots")
    with engine.connect() as connection:
        schema = inspect(connection)
        columns = {item["name"]: item for item in schema.get_columns("studio_project_versions")}
        assert {
            "academic_level", "academic_period", "domain", "project_type", "constraints",
            "evaluation_expectations", "additional_context", "is_finalized", "finalized_at",
        }.issubset(columns)
        assert "ck_studio_version_academic_level" in {
            item["name"] for item in schema.get_check_constraints("studio_project_versions")
        }
        row = connection.execute(text(
            "SELECT title,objectives,is_finalized,academic_level FROM studio_project_versions WHERE id=1"
        )).one()
        assert tuple(row) == ("Historical version", "Historical objectives", 1, None)
        assert connection.execute(text("SELECT COUNT(*) FROM teams")).scalar_one() == 1

    with engine.begin() as connection:
        connection.execute(text("UPDATE studio_project_versions SET academic_level='phd' WHERE id=1"))
    import pytest
    with pytest.raises(subprocess.CalledProcessError):
        _alembic(tmp_path, database_url, "downgrade", "0005_studio_project_context")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006_studio_version_snapshots"
        assert connection.execute(text("SELECT academic_level FROM studio_project_versions WHERE id=1")).scalar_one() == "phd"
    engine.dispose()


def test_studio_version_snapshot_empty_downgrade_is_safe_on_disposable_sqlite(tmp_path):
    db_file = tmp_path / "studio-version-snapshot-empty.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0006_studio_version_snapshots")
    _alembic(tmp_path, database_url, "downgrade", "0005_studio_project_context")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        schema = inspect(connection)
        columns = {item["name"] for item in schema.get_columns("studio_project_versions")}
        assert "academic_level" not in columns
        assert "is_finalized" not in columns
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0005_studio_project_context"
    engine.dispose()


def test_document_extraction_blocks_migration_and_populated_downgrade_guard(tmp_path):
    db_file = tmp_path / "studio-extraction-blocks.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0006_studio_version_snapshots")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role,is_active) VALUES (1,'Student','extract@example.com','hash','STUDENT',1)"))
        connection.execute(text("INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) VALUES (1,1,'Studio','Education','Problem','Objectives','Solution','active','2025-01-01','2025-01-01')"))
        connection.execute(text("INSERT INTO studio_project_versions (id,project_id,version_number,created_by_id,title,category,problem_statement,objectives,proposed_solution,created_at) VALUES (1,1,1,1,'Studio','Education','Problem','Objectives','Solution','2025-01-01')"))
        connection.execute(text("INSERT INTO studio_project_documents (id,project_id,version_id,uploaded_by_id,storage_key,original_filename,content_type,size_bytes,sha256,scan_status,created_at) VALUES (1,1,1,1,'extract-key','brief.md','text/markdown',10,'hash','clean','2025-01-01')"))
        connection.execute(text("INSERT INTO studio_document_extractions (id,document_id,extractor_name,status,created_at) VALUES (1,1,'local','succeeded','2025-01-01')"))
    _alembic(tmp_path, database_url, "upgrade", "0007_studio_document_extraction_blocks")
    with engine.connect() as connection:
        schema = inspect(connection)
        assert "studio_document_extraction_blocks" in schema.get_table_names()
        assert "fk_studio_extraction_block_run" in {
            item["name"] for item in schema.get_foreign_keys("studio_document_extraction_blocks")
        }
        assert "uq_studio_extraction_block_order" in {
            item["name"] for item in schema.get_unique_constraints("studio_document_extraction_blocks")
        }
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO studio_document_extraction_blocks (id,extraction_id,block_type,block_order,text,created_at) VALUES (1,1,'heading',0,'Methods','2025-01-01')"))
    import pytest
    with pytest.raises(subprocess.CalledProcessError):
        _alembic(tmp_path, database_url, "downgrade", "0006_studio_version_snapshots")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0007_studio_document_extraction_blocks"
        assert connection.execute(text("SELECT text FROM studio_document_extraction_blocks WHERE id=1")).scalar_one() == "Methods"
    engine.dispose()


def test_document_extraction_blocks_empty_downgrade_is_safe(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'studio-extraction-blocks-empty.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0007_studio_document_extraction_blocks")
    _alembic(tmp_path, database_url, "downgrade", "0006_studio_version_snapshots")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "studio_document_extraction_blocks" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006_studio_version_snapshots"
    engine.dispose()


def test_studio_evaluations_migration_is_additive_and_legacy_rubric_untouched(tmp_path):
    db_file = tmp_path / "studio-evaluations.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0007_studio_document_extraction_blocks")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before_inspector = inspect(connection)
        before_tables = set(before_inspector.get_table_names())
        before_schema = {
            table_name: (
                tuple(column["name"] for column in before_inspector.get_columns(table_name)),
                tuple(sorted(
                    (tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]))
                    for item in before_inspector.get_foreign_keys(table_name)
                )),
            )
            for table_name in before_tables
            if table_name != "alembic_version"
        }
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO rubric_criteria (id,name,description,max_score,weight,display_order) "
            "VALUES (1,'Legacy criterion','Historical rubric row',10,1.0,1)"
        ))
    _alembic(tmp_path, database_url, "upgrade", "0008_studio_evaluations")
    with engine.connect() as connection:
        schema = inspect(connection)
        expected_tables = {
            "studio_evaluations", "studio_criterion_evaluations", "studio_evaluation_evidence"
        }
        assert expected_tables.issubset(set(schema.get_table_names()))
        assert "rubric_criteria" in schema.get_table_names()
        legacy = connection.execute(
            text("SELECT id,name,description,max_score,weight,display_order FROM rubric_criteria WHERE id=1")
        ).one()
        assert tuple(legacy) == (1, "Legacy criterion", "Historical rubric row", 10, 1.0, 1)
        assert "fk_studio_evaluation_project_version" in {
            item["name"] for item in schema.get_foreign_keys("studio_evaluations")
        }
        assert "fk_studio_evidence_project_version" in {
            item["name"] for item in schema.get_foreign_keys("studio_evaluation_evidence")
        }
        assert "uq_studio_evaluation_criterion" in {
            item["name"] for item in schema.get_unique_constraints("studio_criterion_evaluations")
        }
        assert "ck_studio_criterion_score_status" in {
            item["name"] for item in schema.get_check_constraints("studio_criterion_evaluations")
        }
        assert "ck_studio_evaluation_weighted_score" in {
            item["name"] for item in schema.get_check_constraints("studio_evaluations")
        }
        after_tables = set(schema.get_table_names())
        assert after_tables - before_tables == {
            "studio_evaluations", "studio_criterion_evaluations", "studio_evaluation_evidence"
        }
        for table_name, signature in before_schema.items():
            after_signature = (
                tuple(column["name"] for column in schema.get_columns(table_name)),
                tuple(sorted(
                    (tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]))
                    for item in schema.get_foreign_keys(table_name)
                )),
            )
            assert after_signature == signature
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id,full_name,email,password_hash,role,is_active) "
            "VALUES (1,'Student','evaluation-migration@example.com','hash','STUDENT',1)"
        ))
        connection.execute(text(
            "INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) "
            "VALUES (1,1,'Studio','Education','Problem','Objectives','Solution','active','2025-01-01','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_project_versions (id,project_id,version_number,created_by_id,title,category,problem_statement,objectives,proposed_solution,created_at) "
            "VALUES (1,1,1,1,'Studio','Education','Problem','Objectives','Solution','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_rubric_versions (id,name,version_number,status,created_at) "
            "VALUES (1,'Migration fixture',1,'active','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_evaluations (id,project_id,project_version_id,rubric_version_id,evaluator_id,status,created_at) "
            "VALUES (1,1,1,1,1,'failed','2025-01-01')"
        ))
    import pytest
    with pytest.raises(subprocess.CalledProcessError):
        _alembic(tmp_path, database_url, "downgrade", "0007_studio_document_extraction_blocks")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0008_studio_evaluations"
        assert connection.execute(text("SELECT status FROM studio_evaluations WHERE id=1")).scalar_one() == "failed"
    engine.dispose()


def test_studio_evaluations_empty_downgrade_is_safe(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'studio-evaluations-empty.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0008_studio_evaluations")
    _alembic(tmp_path, database_url, "downgrade", "0007_studio_document_extraction_blocks")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        assert not {"studio_evaluations", "studio_criterion_evaluations", "studio_evaluation_evidence"} & tables
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0007_studio_document_extraction_blocks"
    engine.dispose()


def test_studio_recommendations_migration_is_additive_and_downgrade_preserves_history(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'studio-recommendations.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0008_studio_evaluations")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO rubric_criteria (id,name,description,max_score,weight,display_order) "
            "VALUES (1,'Legacy recommendation fixture','Preserved legacy rubric',10,1.0,1)"
        ))
    with engine.connect() as connection:
        before = set(inspect(connection).get_table_names())
        legacy_before = connection.execute(
            text("SELECT id,name,description,max_score,weight,display_order FROM rubric_criteria WHERE id=1")
        ).one()

    _alembic(tmp_path, database_url, "upgrade", "0009_studio_recommendations")
    with engine.connect() as connection:
        schema = inspect(connection)
        added = {"studio_recommendations", "studio_recommendation_evidence"}
        assert set(schema.get_table_names()) - before == added
        assert {item["name"] for item in schema.get_foreign_keys("studio_recommendations")} == {
            "fk_studio_recommendation_project_version",
            "fk_studio_recommendation_evaluation",
            "fk_studio_recommendation_criterion",
        }
        assert "uq_studio_recommendation_order" in {
            item["name"] for item in schema.get_unique_constraints("studio_recommendations")
        }
        assert {item["name"] for item in schema.get_check_constraints("studio_recommendations")} == {
            "ck_studio_recommendation_priority", "ck_studio_recommendation_priority_score"
        }
        assert tuple(connection.execute(
            text("SELECT id,name,description,max_score,weight,display_order FROM rubric_criteria WHERE id=1")
        ).one()) == tuple(legacy_before)
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_studio_recommendations"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id,full_name,email,password_hash,role,is_active) "
            "VALUES (1,'Student','recommendation-migration@example.com','hash','STUDENT',1)"
        ))
        connection.execute(text(
            "INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) "
            "VALUES (1,1,'Studio','Education','Problem','Objectives','Solution','active','2025-01-01','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_project_versions (id,project_id,version_number,created_by_id,title,category,problem_statement,objectives,proposed_solution,created_at) "
            "VALUES (1,1,1,1,'Studio','Education','Problem','Objectives','Solution','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_rubric_versions (id,name,version_number,status,created_at) "
            "VALUES (1,'Migration fixture',1,'active','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_evaluations (id,project_id,project_version_id,rubric_version_id,evaluator_id,status,created_at) "
            "VALUES (1,1,1,1,1,'succeeded','2025-01-01')"
        ))
        connection.execute(text(
            "INSERT INTO studio_rubric_criteria (id,rubric_version_id,key,name,description,rating_min,rating_max,weight,display_order,is_required) "
            "VALUES (1,1,'criterion','Criterion','Description',1,4,1,1,1)"
        ))
        connection.execute(text(
            "INSERT INTO studio_criterion_evaluations (id,evaluation_id,rubric_criterion_id,rating_status,score,explanation,strengths,weaknesses,recommendations,missing_evidence) "
            "VALUES (1,1,1,'scored',2,'Explanation','[]','[]','[]','[]')"
        ))
        connection.execute(text(
            "INSERT INTO studio_recommendations (id,project_id,project_version_id,evaluation_id,criterion_evaluation_id,criterion_key,recommendation_order,title,action,rationale,expected_outcome,priority,priority_score,context_basis,created_at) "
            "VALUES (1,1,1,1,1,'criterion',1,'Improve','Do this','Because','Expected','high',0.8,'{}','2025-01-01')"
        ))
    import pytest
    with pytest.raises(subprocess.CalledProcessError):
        _alembic(tmp_path, database_url, "downgrade", "0008_studio_evaluations")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT action FROM studio_recommendations WHERE id=1")).scalar_one() == "Do this"
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_studio_recommendations"
    engine.dispose()


def test_studio_recommendations_empty_downgrade_is_safe(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'studio-recommendations-empty.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0009_studio_recommendations")
    _alembic(tmp_path, database_url, "downgrade", "0008_studio_evaluations")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        assert not {"studio_recommendations", "studio_recommendation_evidence"} & tables
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0008_studio_evaluations"
    engine.dispose()


def test_studio_improvement_tasks_migration_is_additive_and_empty_downgrade_is_safe(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'studio-improvement-tasks.sqlite'}"
    _alembic(tmp_path, database_url, "upgrade", "0009_studio_recommendations")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before_schema = {
            table_name: tuple(column["name"] for column in inspect(connection).get_columns(table_name))
            for table_name in inspect(connection).get_table_names()
            if table_name != "alembic_version"
        }
    _alembic(tmp_path, database_url, "upgrade", "0010_studio_improvement_tasks")
    with engine.connect() as connection:
        schema = inspect(connection)
        assert {"studio_improvement_tasks", "studio_improvement_task_events"}.issubset(
            set(schema.get_table_names())
        )
        assert {item["name"] for item in schema.get_check_constraints("studio_improvement_tasks")} == {
            "ck_studio_task_priority", "ck_studio_task_status", "ck_studio_task_completion_timestamp"
        }
        assert {item["name"] for item in schema.get_foreign_keys("studio_improvement_tasks")} == {
            "fk_studio_task_project", "fk_studio_task_recommendation",
            "fk_studio_task_evaluation", "fk_studio_task_criterion", "fk_studio_task_creator",
        }
        assert {item["name"] for item in schema.get_indexes("studio_improvement_tasks")} == {
            "ix_studio_tasks_project_status_created", "ix_studio_tasks_recommendation"
        }
        for table_name, columns in before_schema.items():
            assert tuple(column["name"] for column in schema.get_columns(table_name)) == columns
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0010_studio_improvement_tasks"
    _alembic(tmp_path, database_url, "downgrade", "0009_studio_recommendations")
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        assert not {"studio_improvement_tasks", "studio_improvement_task_events"} & tables
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_studio_recommendations"
    engine.dispose()


def test_student_admin_identity_migration_preserves_ids_hashes_and_legacy_history(tmp_path):
    db_file = tmp_path / "student-admin-identity.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0001_baseline")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        for order, (name, weight) in enumerate((
            ("Innovation & Originality", 0.25),
            ("Technical Execution", 0.30),
            ("Impact & Utility", 0.25),
            ("Craft & Presentation", 0.20),
        ), 1):
            connection.execute(
                text("INSERT INTO rubric_criteria (id,name,max_score,weight,display_order) VALUES (:id,:name,10,:weight,:ord)"),
                {"id": order, "name": name, "weight": weight, "ord": order},
            )
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (10,'Participant','student@example.com','participant-hash','PARTICIPANT')"))
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (20,'Judge','judge@example.com','judge-hash','JUDGE')"))
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (30,'Admin','admin@example.com','admin-hash','ADMIN')"))
        connection.execute(text("INSERT INTO teams (id,name,track,kamon_symbol,invite_code,created_by) VALUES (1,'Legacy Team','Track','crest','ABCDEF',10)"))
        connection.execute(text("INSERT INTO team_members (id,team_id,user_id,role_in_team) VALUES (1,1,10,'Lead')"))
        connection.execute(text("INSERT INTO submissions (id,team_id,title,tagline,description,repo_url,status) VALUES (1,1,'Legacy','Tagline','Description','https://example.com','SEALED')"))
        connection.execute(text("INSERT INTO judge_assignments (id,judge_id,submission_id,status) VALUES (1,20,1,'REVIEWED')"))
        connection.execute(text("INSERT INTO evaluations (id,assignment_id,overall_feedback,total_weighted_score,is_finalized) VALUES (1,1,'Historical feedback',8.05,1)"))
        for criterion_id in range(1, 5):
            connection.execute(text("INSERT INTO criterion_scores (evaluation_id,criterion_id,score) VALUES (1,:criterion_id,8.05)"), {"criterion_id": criterion_id})
        connection.execute(text("INSERT INTO leaderboard_publications (id,track,is_published,published_at) VALUES (1,'Track',1,'2025-01-01 00:00:00')"))
        connection.execute(text("INSERT INTO leaderboard_entries (id,publication_id,submission_id,team_name,weighted_score,rank,display_order) VALUES (1,1,1,'Legacy Team',8.05,1,1)"))

    _alembic(tmp_path, database_url, "upgrade", "0002_hardening")
    _alembic(tmp_path, database_url, "upgrade", "head")
    legacy_tables = (
        "teams", "team_members", "submissions", "judge_assignments", "evaluations",
        "criterion_scores", "rubric_criteria", "leaderboard_publications", "leaderboard_entries",
    )

    def snapshot_legacy(connection):
        return {
            table: tuple(tuple(row) for row in connection.execute(text(f'SELECT * FROM "{table}" ORDER BY id')).fetchall())
            for table in legacy_tables
        }

    with engine.connect() as connection:
        before = snapshot_legacy(connection)
        user_identity_before = tuple(
            tuple(row)
            for row in connection.execute(text("SELECT id,password_hash FROM users ORDER BY id")).fetchall()
        )

    _alembic(tmp_path, database_url, "upgrade", "head")
    with engine.connect() as connection:
        users = {
            row["id"]: row
            for row in connection.execute(text("SELECT id,password_hash,role,is_active,disabled_at,email_verified_at FROM users ORDER BY id")).mappings()
        }
        assert tuple(
            tuple(row)
            for row in connection.execute(text("SELECT id,password_hash FROM users ORDER BY id")).fetchall()
        ) == user_identity_before
        assert users[10]["role"] == "STUDENT" and users[10]["is_active"] == 1
        assert users[20]["role"] == "JUDGE" and users[20]["is_active"] == 0 and users[20]["disabled_at"] is not None
        assert users[30]["role"] == "ADMIN" and users[30]["is_active"] == 1
        assert all(row["email_verified_at"] is None for row in users.values())
        assert snapshot_legacy(connection) == before
        judge_fk = next(
            item for item in inspect(connection).get_foreign_keys("judge_assignments")
            if item["constrained_columns"] == ["judge_id"]
        )
        assert judge_fk["options"].get("ondelete", "").upper() == "RESTRICT"

    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        try:
            with connection.begin():
                connection.execute(text("DELETE FROM users WHERE id=20"))
        except IntegrityError:
            pass
        else:
            raise AssertionError("A historical Judge with assignments must not be physically deleted")
        assert connection.execute(text("SELECT COUNT(*) FROM evaluations WHERE id=1")).scalar_one() == 1

    engine.dispose()


def test_studio_foundation_migration_preserves_legacy_schema_and_records(tmp_path):
    """The Studio foundation adds isolated tables without rewriting legacy data."""
    db_file = tmp_path / "studio-foundation.sqlite"
    database_url = f"sqlite:///{db_file}"
    _alembic(tmp_path, database_url, "upgrade", "0001_baseline")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        rubric = [
            ("Innovation & Originality", 0.25),
            ("Technical Execution", 0.30),
            ("Impact & Utility", 0.25),
            ("Craft & Presentation", 0.20),
        ]
        for order, (name, weight) in enumerate(rubric, 1):
            connection.execute(
                text("INSERT INTO rubric_criteria (id,name,max_score,weight,display_order) VALUES (:id,:name,10,:weight,:ord)"),
                {"id": order, "name": name, "weight": weight, "ord": order},
            )
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (1,'Student','student@example.com','legacy-hash','PARTICIPANT')"))
        connection.execute(text("INSERT INTO users (id,full_name,email,password_hash,role) VALUES (2,'Judge','judge@example.com','legacy-hash','JUDGE')"))
        connection.execute(text("INSERT INTO teams (id,name,track,kamon_symbol,invite_code,created_by) VALUES (1,'Legacy Team','Track','crest','ABCDEF',1)"))
        connection.execute(text("INSERT INTO team_members (id,team_id,user_id,role_in_team) VALUES (1,1,1,'Lead')"))
        connection.execute(text("INSERT INTO submissions (id,team_id,title,tagline,description,repo_url,status) VALUES (1,1,'Legacy project','Legacy tagline','Legacy description','https://example.com','SEALED')"))
        connection.execute(text("INSERT INTO judge_assignments (id,judge_id,submission_id,status) VALUES (1,2,1,'REVIEWED')"))
        connection.execute(text("INSERT INTO evaluations (id,assignment_id,overall_feedback,total_weighted_score,is_finalized) VALUES (1,1,'Historical feedback',8.05,1)"))
        for criterion_id in range(1, 5):
            connection.execute(
                text("INSERT INTO criterion_scores (evaluation_id,criterion_id,score) VALUES (1,:id,8.05)"),
                {"id": criterion_id},
            )
        connection.execute(text("INSERT INTO leaderboard_publications (id,track,is_published,published_at) VALUES (1,'Track',1,'2025-01-01 00:00:00')"))
        connection.execute(text("INSERT INTO leaderboard_entries (id,publication_id,submission_id,team_name,weighted_score,rank,display_order) VALUES (1,1,1,'Legacy Team',8.05,1,1)"))

    _alembic(tmp_path, database_url, "upgrade", "0002_hardening")
    legacy_tables = {
        "users", "teams", "team_members", "submissions", "rubric_criteria",
        "judge_assignments", "evaluations", "criterion_scores",
        "leaderboard_publications", "leaderboard_entries",
    }

    def legacy_snapshot(connection):
        schema = inspect(connection)
        result = {}
        for table in sorted(legacy_tables):
            columns = tuple(
                (item["name"], str(item["type"]), item["nullable"])
                for item in schema.get_columns(table)
            )
            foreign_keys = tuple(
                sorted(
                    (tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]))
                    for item in schema.get_foreign_keys(table)
                )
            )
            rows = tuple(
                tuple(row)
                for row in connection.execute(text(f'SELECT * FROM "{table}" ORDER BY id')).fetchall()
            )
            result[table] = (columns, foreign_keys, rows)
        return result

    with engine.connect() as connection:
        before = legacy_snapshot(connection)

    _alembic(tmp_path, database_url, "upgrade", "0003_studio_foundation")
    studio_tables = {
        "studio_projects", "studio_project_members", "studio_project_invitations",
        "studio_project_versions", "studio_project_documents", "studio_document_extractions",
        "studio_project_milestones", "studio_rubric_versions", "studio_rubric_criteria",
    }
    with engine.connect() as connection:
        schema = inspect(connection)
        assert studio_tables.issubset(set(schema.get_table_names()))
        assert legacy_snapshot(connection) == before
        assert "ix_studio_projects_owner_status_updated" in {item["name"] for item in schema.get_indexes("studio_projects")}
        assert "uq_studio_project_version_number" in {item["name"] for item in schema.get_unique_constraints("studio_project_versions")}
        assert "fk_studio_document_project_version" in {item["name"] for item in schema.get_foreign_keys("studio_project_documents")}
        assert "ck_studio_invitation_acceptance_pair" in {item["name"] for item in schema.get_check_constraints("studio_project_invitations")}

    # SQLite FK enforcement is enabled on this connection to verify the
    # composite project/version relationship and restrictive delete behavior.
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        try:
            with connection.begin():
                connection.execute(text("INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) VALUES (1,1,'Studio','Education','Problem','Objectives','Solution','active','2025-01-01','2025-01-01')"))
                connection.execute(text("INSERT INTO studio_projects (id,owner_id,title,category,problem_statement,objectives,proposed_solution,status,created_at,updated_at) VALUES (2,1,'Other','Education','Problem','Objectives','Solution','active','2025-01-01','2025-01-01')"))
                connection.execute(text("INSERT INTO studio_project_versions (id,project_id,version_number,created_by_id,title,category,problem_statement,objectives,proposed_solution,created_at) VALUES (1,1,1,1,'Studio','Education','Problem','Objectives','Solution','2025-01-01')"))
                connection.execute(text("INSERT INTO studio_project_documents (id,project_id,version_id,uploaded_by_id,storage_key,original_filename,content_type,size_bytes,sha256,scan_status,created_at) VALUES (1,2,1,1,'key-1','brief.pdf','application/pdf',10,'abc','clean','2025-01-01')"))
        except Exception:
            pass
        else:
            raise AssertionError("A document must not reference a version from another project")

    engine.dispose()
