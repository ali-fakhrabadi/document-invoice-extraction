"""Validation findings, review route, corrections, master data

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-26 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('extractions', sa.Column('findings', postgresql.JSONB(astext_type=sa.Text()),
                                           server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column('extractions', sa.Column('route', sa.String(length=20), nullable=True))
    op.add_column('extractions', sa.Column('reasons', postgresql.JSONB(astext_type=sa.Text()),
                                           server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column('extractions', sa.Column('reviewed_by', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_extractions_reviewed_by', 'extractions', 'users', ['reviewed_by'],
                          ['id'], ondelete='SET NULL')
    op.create_table('corrections',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=False),
    sa.Column('extraction_id', sa.UUID(), nullable=False),
    sa.Column('field', sa.String(length=80), nullable=False),
    sa.Column('old_value', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('new_value', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['extraction_id'], ['extractions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_corrections_document_id'), 'corrections', ['document_id'], unique=False)
    op.create_table('master_records',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('key', sa.String(length=120), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('kind', 'key')
    )
    # Duplicate detection looks up earlier invoices by number.
    op.create_index('ix_extractions_invoice_number', 'extractions',
                    [sa.text("(data->>'invoice_number')")], unique=False)


def downgrade() -> None:
    op.drop_index('ix_extractions_invoice_number', table_name='extractions')
    op.drop_table('master_records')
    op.drop_index(op.f('ix_corrections_document_id'), table_name='corrections')
    op.drop_table('corrections')
    op.drop_constraint('fk_extractions_reviewed_by', 'extractions', type_='foreignkey')
    op.drop_column('extractions', 'reviewed_by')
    op.drop_column('extractions', 'reasons')
    op.drop_column('extractions', 'route')
    op.drop_column('extractions', 'findings')
