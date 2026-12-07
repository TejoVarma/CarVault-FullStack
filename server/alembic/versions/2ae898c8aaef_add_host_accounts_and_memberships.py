"""add host accounts and memberships

Revision ID: 2ae898c8aaef
Revises: ff8e8cb7f440
Create Date: 2026-11-03 13:23:25.045607

Expand step of moving car ownership from users to host accounts: new tables,
a nullable cars.host_id, and a backfill that gives every existing car owner a
one-person host account. cars.owner_id stays until the contract step.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '2ae898c8aaef'
down_revision: Union[str, None] = 'ff8e8cb7f440'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('host_accounts',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('pickup_instructions', sa.Text(), nullable=True),
    sa.Column('timezone', sa.String(length=64), server_default='Asia/Kolkata', nullable=False),
    sa.Column('verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('legacy_profile', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('individual', 'business')", name='ck_host_accounts_kind'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('memberships',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('host_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('role', sa.String(length=10), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role IN ('owner', 'staff')", name='ck_memberships_role'),
    sa.ForeignKeyConstraint(['host_id'], ['host_accounts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('host_id', 'user_id', name='uq_memberships_host_user')
    )
    op.create_index(op.f('ix_memberships_user_id'), 'memberships', ['user_id'], unique=False)
    op.add_column('cars', sa.Column('host_id', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_cars_host_id'), 'cars', ['host_id'], unique=False)
    op.create_unique_constraint('uq_cars_id_host_id', 'cars', ['id', 'host_id'])
    op.create_foreign_key('fk_cars_host_id', 'cars', 'host_accounts', ['host_id'], ['id'])

    # Raw SQL on purpose: a migration must keep working after the models change,
    # so it can't import them. The naive users timestamps were written in UTC.
    # Old profile values were unbounded JSON, so they're cut to the new column
    # sizes (the full originals stay in legacy_profile). MATERIALIZED makes the
    # single evaluation of `owners` explicit: both inserts must see the same ids.
    op.execute("""
        WITH owners AS MATERIALIZED (
            SELECT u.*, gen_random_uuid() AS new_host_id
            FROM users u
            WHERE 'car_owner' = ANY(u.roles)
               OR EXISTS (SELECT 1 FROM cars c WHERE c.owner_id = u.id)
        ),
        hosts AS (
            INSERT INTO host_accounts (id, name, kind, phone, description, pickup_instructions,
                                       verified, legacy_profile, created_at, updated_at)
            SELECT new_host_id,
                   LEFT(COALESCE(NULLIF(TRIM(business_profile #>> '{business_info,business_name}'), ''),
                                 first_name || '''s Cars'), 120),
                   'individual',
                   LEFT(COALESCE(business_profile #>> '{business_info,business_phone}', phone), 20),
                   business_profile #>> '{business_info,business_description}',
                   business_profile #>> '{rental_policies,pickup_instructions}',
                   business_verified,
                   business_profile,
                   COALESCE(date_became_car_owner, created_at) AT TIME ZONE 'UTC',
                   now()
            FROM owners
        )
        INSERT INTO memberships (id, host_id, user_id, role, created_at)
        SELECT gen_random_uuid(), new_host_id, id, 'owner', now()
        FROM owners
    """)
    op.execute("""
        UPDATE cars c
        SET host_id = m.host_id
        FROM memberships m
        WHERE m.user_id = c.owner_id AND m.role = 'owner'
    """)


def downgrade() -> None:
    op.drop_constraint('fk_cars_host_id', 'cars', type_='foreignkey')
    op.drop_constraint('uq_cars_id_host_id', 'cars', type_='unique')
    op.drop_index(op.f('ix_cars_host_id'), table_name='cars')
    op.drop_column('cars', 'host_id')
    op.drop_index(op.f('ix_memberships_user_id'), table_name='memberships')
    op.drop_table('memberships')
    op.drop_table('host_accounts')
