"""Add scan state, exact score storage, UTC field policy, and measured indexes.

Run on a backed-up staging copy first. Values that cannot be represented at the
target scale or outside the supported domain abort before any DDL is changed.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from decimal import Decimal

revision = "0002_hardening"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def _assert_roundable(table, column, scale, low, high, tolerance):
    bind = op.get_bind()
    bad = bind.execute(
        sa.text(
            f"SELECT id, {column} FROM {table} WHERE {column} IS NULL "
            f"OR {column} < :low OR {column} > :high "
            f"OR ABS({column} - ROUND({column}, {scale})) > :tolerance LIMIT 20"
        ),
        {"low": low, "high": high, "tolerance": tolerance},
    ).fetchall()
    if bad:
        sample = ", ".join(f"{row[0]}={row[1]}" for row in bad)
        raise RuntimeError(
            f"Manual review required before precision migration: {table}.{column} has "
            f"null, out-of-range, or over-precision values (sample id=value: {sample})."
        )


def _round_in_batches(table, column, scale, batch_size=500):
    bind = op.get_bind()
    select_ids = sa.text(
        f"SELECT id FROM {table} WHERE id > :last_id ORDER BY id LIMIT :batch_size"
    )
    update_rows = sa.text(
        f"UPDATE {table} SET {column} = ROUND({column}, {scale}) WHERE id IN :ids"
    ).bindparams(sa.bindparam("ids", expanding=True))
    last_id = 0
    while True:
        ids = bind.execute(select_ids, {"last_id": last_id, "batch_size": batch_size}).scalars().all()
        if not ids:
            return
        bind.execute(update_rows, {"ids": ids})
        last_id = ids[-1]


def _drop_index_if_present(table, name):
    names = {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table)}
    if name in names:
        op.drop_index(name, table_name=table)


def upgrade():
    _assert_roundable("rubric_criteria", "weight", 4, 0, 1, 0.0000001)
    _assert_roundable("criterion_scores", "score", 2, 0, 10, 0.00001)
    _assert_roundable("evaluations", "total_weighted_score", 2, 0, 10, 0.00001)
    _assert_roundable("leaderboard_entries", "weighted_score", 2, 0, 10, 0.00001)
    rubric_rows = op.get_bind().execute(
        sa.text("SELECT name, weight FROM rubric_criteria WHERE name IN (:a, :b, :c, :d)"),
        {"a": "Innovation & Originality", "b": "Technical Execution", "c": "Impact & Utility", "d": "Craft & Presentation"},
    ).fetchall()
    rubric_total = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM rubric_criteria")).scalar_one()
    expected_weights = {
        "Innovation & Originality": Decimal("0.2500"),
        "Technical Execution": Decimal("0.3000"),
        "Impact & Utility": Decimal("0.2500"),
        "Craft & Presentation": Decimal("0.2000"),
    }
    if rubric_total not in (0, 4) or (rubric_total == 4 and (len(rubric_rows) != 4 or any(
        Decimal(str(weight)).quantize(Decimal("0.0001")) != expected_weights.get(name)
        for name, weight in rubric_rows
    ))):
        raise RuntimeError("Manual review required: standard rubric weights do not match 1.0000.")
    if rubric_rows and sum((Decimal(str(weight)).quantize(Decimal("0.0001")) for _, weight in rubric_rows), Decimal("0")) != Decimal("1.0000"):
        raise RuntimeError("Manual review required: standard rubric weights do not sum to 1.0000.")

    bind = op.get_bind()
    _round_in_batches("rubric_criteria", "weight", 4)
    _round_in_batches("criterion_scores", "score", 2)
    _round_in_batches("evaluations", "total_weighted_score", 2)
    _round_in_batches("leaderboard_entries", "weighted_score", 2)

    with op.batch_alter_table("submissions") as batch:
        batch.add_column(sa.Column("document_scan_status", sa.String(length=16), nullable=True))
        batch.create_index("ix_submissions_status_updated_id", ["status", "updated_at", "id"], unique=False)
        batch.create_check_constraint("ck_submission_scan_status", "document_scan_status IS NULL OR document_scan_status IN ('pending', 'clean', 'infected', 'failed', 'unscanned')")
    with op.batch_alter_table("rubric_criteria") as batch:
        batch.alter_column("weight", existing_type=sa.Float(), type_=sa.Numeric(5, 4), existing_nullable=False)
        batch.create_check_constraint("ck_rubric_weight_range", "weight >= 0 AND weight <= 1")
    with op.batch_alter_table("criterion_scores") as batch:
        batch.alter_column("score", existing_type=sa.Float(), type_=sa.Numeric(4, 2), existing_nullable=False)
        batch.create_check_constraint("ck_criterion_score_range", "score >= 0 AND score <= 10")
    with op.batch_alter_table("evaluations") as batch:
        batch.alter_column("total_weighted_score", existing_type=sa.Float(), type_=sa.Numeric(4, 2), existing_nullable=False)
        batch.create_check_constraint("ck_evaluation_score_range", "total_weighted_score >= 0 AND total_weighted_score <= 10")
    with op.batch_alter_table("leaderboard_entries") as batch:
        batch.alter_column("weighted_score", existing_type=sa.Float(), type_=sa.Numeric(4, 2), existing_nullable=False)
        batch.create_check_constraint("ck_leaderboard_score_range", "weighted_score >= 0 AND weighted_score <= 10")

    # Primary keys already index id. The unique publication/submission key already
    # indexes publication_id; replace redundant single-column indexes with useful composites.
    for table in ("users", "teams", "team_members", "submissions", "rubric_criteria", "judge_assignments", "evaluations", "criterion_scores", "leaderboard_publications", "leaderboard_entries"):
        _drop_index_if_present(table, f"ix_{table}_id")
    _drop_index_if_present("leaderboard_entries", "ix_leaderboard_entries_publication_id")
    _drop_index_if_present("leaderboard_publications", "ix_leaderboard_publications_is_published")
    _drop_index_if_present("leaderboard_publications", "ix_leaderboard_publications_track")

    op.create_index("ix_team_members_user_team", "team_members", ["user_id", "team_id"], unique=False)
    op.create_index("ix_judge_assignments_judge_assigned_id", "judge_assignments", ["judge_id", "assigned_at", "id"], unique=False)
    op.create_index("ix_evaluations_evaluated_id", "evaluations", ["evaluated_at", "id"], unique=False)
    op.create_index("ix_publication_active_track", "leaderboard_publications", ["is_published", "track"], unique=False)
    op.create_index("ix_leaderboard_publication_order", "leaderboard_entries", ["publication_id", "display_order"], unique=False)


def downgrade():
    # Precision rollback is safe only when values fit FLOAT; no ranking logic changes.
    team_member_indexes = {
        tuple(index["column_names"])
        for index in sa.inspect(op.get_bind()).get_indexes("team_members")
    }
    if ("user_id",) not in team_member_indexes:
        # MySQL needs a child-side index for the user FK after removing the composite.
        op.create_index("ix_team_members_user_id", "team_members", ["user_id"], unique=False)
    for name, table in (
        ("ix_leaderboard_publication_order", "leaderboard_entries"),
        ("ix_publication_active_track", "leaderboard_publications"),
        ("ix_evaluations_evaluated_id", "evaluations"),
        ("ix_judge_assignments_judge_assigned_id", "judge_assignments"),
        ("ix_team_members_user_team", "team_members"),
    ):
        op.drop_index(name, table_name=table)
    with op.batch_alter_table("leaderboard_entries") as batch:
        batch.drop_constraint("ck_leaderboard_score_range", type_="check")
        batch.alter_column("weighted_score", existing_type=sa.Numeric(4, 2), type_=sa.Float(), existing_nullable=False)
        batch.create_index("ix_leaderboard_entries_id", ["id"], unique=False)
        batch.create_index("ix_leaderboard_entries_publication_id", ["publication_id"], unique=False)
    with op.batch_alter_table("evaluations") as batch:
        batch.drop_constraint("ck_evaluation_score_range", type_="check")
        batch.alter_column("total_weighted_score", existing_type=sa.Numeric(4, 2), type_=sa.Float(), existing_nullable=False)
        batch.create_index("ix_evaluations_id", ["id"], unique=False)
    with op.batch_alter_table("criterion_scores") as batch:
        batch.drop_constraint("ck_criterion_score_range", type_="check")
        batch.alter_column("score", existing_type=sa.Numeric(4, 2), type_=sa.Float(), existing_nullable=False)
        batch.create_index("ix_criterion_scores_id", ["id"], unique=False)
    with op.batch_alter_table("rubric_criteria") as batch:
        batch.drop_constraint("ck_rubric_weight_range", type_="check")
        batch.alter_column("weight", existing_type=sa.Numeric(5, 4), type_=sa.Float(), existing_nullable=False)
        batch.create_index("ix_rubric_criteria_id", ["id"], unique=False)
    with op.batch_alter_table("submissions") as batch:
        batch.drop_index("ix_submissions_status_updated_id")
        batch.drop_constraint("ck_submission_scan_status", type_="check")
        batch.drop_column("document_scan_status")
        batch.create_index("ix_submissions_id", ["id"], unique=False)
    for table in ("users", "teams", "team_members", "judge_assignments", "leaderboard_publications"):
        op.create_index(f"ix_{table}_id", table, ["id"], unique=False)
    op.create_index("ix_leaderboard_publications_track", "leaderboard_publications", ["track"], unique=False)
    op.create_index("ix_leaderboard_publications_is_published", "leaderboard_publications", ["is_published"], unique=False)
