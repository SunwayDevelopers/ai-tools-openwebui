"""add retention_tenant table

Revision ID: c3d9a1e7f2b4
Revises: b7f4a1c2d3e8
Create Date: 2026-12-15

Sunway: the list of tenants the retention sweep visits. Only the control-plane
copy is used; in a tenant database the table stays empty.
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c3d9a1e7f2b4'
down_revision: Union[str, None] = 'b7f4a1c2d3e8'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if 'retention_tenant' not in inspector.get_table_names():
        op.create_table(
            'retention_tenant',
            sa.Column('slug', sa.Text(), primary_key=True),
            sa.Column('created_at', sa.BigInteger(), nullable=False),
        )


def downgrade():
    op.drop_table('retention_tenant')
