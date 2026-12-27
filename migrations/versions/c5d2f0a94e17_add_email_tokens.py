"""Remember which email addresses are confirmed, and the links that were mailed.

Nobody confirmed an address before, so every existing account starts unconfirmed.
Its stars and ratings stay and count.
"""

import sqlalchemy as sa
from alembic import op

revision = "c5d2f0a94e17"
down_revision = "a3c1e07b52d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_confirmed_at", sa.DateTime()))
    op.create_table(
        "email_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, index=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, index=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("purpose", sa.Enum("CONFIRM", "RESET", name="emailtokenpurpose"), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, index=True, unique=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table("email_tokens")
    op.drop_column("users", "email_confirmed_at")
