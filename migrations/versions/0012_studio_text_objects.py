"""Store limited Studio text uploads privately in the application database."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import MEDIUMBLOB

revision = "0012_studio_text_objects"
down_revision = "0011_student_password_reset"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_text_objects",
        sa.Column("storage_key", sa.String(500), primary_key=True),
        sa.Column("content", sa.LargeBinary().with_variant(MEDIUMBLOB(), "mysql"), nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM studio_text_objects LIMIT 1")).first():
        raise RuntimeError("Cannot remove stored Studio documents.")
    op.drop_table("studio_text_objects")
