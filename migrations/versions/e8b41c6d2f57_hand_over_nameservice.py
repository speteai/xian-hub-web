"""Hand the nameservice from the contract library to its own repository, xian-names.

The contract keeps its versions, stars, ratings and links. The old package is archived.
"""

import sqlalchemy as sa
from alembic import op

revision = "e8b41c6d2f57"
down_revision = "c5d2f0a94e17"
branch_labels = None
depends_on = None

OLD = {"old": "nameservice", "library": "https://github.com/xian-technology/xian-contracts"}
NEW = {"new": "xian-names", "repo": "https://github.com/xian-technology/xian-names"}


def upgrade() -> None:
    db = op.get_bind()
    db.execute(
        sa.text("""
        UPDATE contracts SET owner_package_slug = :new, source_repository_url = :repo
        WHERE contract_name = 'con_nameservice'
        AND owner_package_slug = :old AND source_repository_url = :library
    """),
        OLD | NEW,
    )
    db.execute(
        sa.text("""
        UPDATE contract_packages SET status = 'ARCHIVED'
        WHERE slug = :old AND source_repository_url = :library
    """),
        OLD,
    )


def downgrade() -> None:
    """Do not revive the old publisher."""
