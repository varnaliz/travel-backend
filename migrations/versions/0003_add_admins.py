"""Mark which customers are admins. Only admins may create packages."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("ALTER TABLE customers ADD COLUMN is_admin boolean NOT NULL DEFAULT false")


def downgrade():
    op.execute("ALTER TABLE customers DROP COLUMN is_admin")
