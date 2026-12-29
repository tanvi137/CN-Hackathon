"""Narrow TiDB compatibility for CHECKs on foreign-key columns."""
from sqlalchemy import text

INVITATION_CHECK = 'ck_studio_invitation_acceptance_pair'


def invitation_check_is_incompatible(connection, inspector):
    if connection.dialect.name != 'mysql':
        return False
    version = connection.execute(text('SELECT VERSION()')).scalar_one()
    if 'tidb' not in version.lower():
        return False
    return any(
        fk['constrained_columns'] == ['accepted_user_id']
        and fk['referred_table'] == 'users'
        and fk['referred_columns'] == ['id']
        and fk.get('options', {}).get('ondelete') == 'RESTRICT'
        for fk in inspector.get_foreign_keys('studio_project_invitations')
    )


def validate_invitation_pair(connection):
    invalid = connection.execute(text(
        'SELECT 1 FROM studio_project_invitations WHERE '
        '(accepted_at IS NULL AND accepted_user_id IS NOT NULL) OR '
        '(accepted_at IS NOT NULL AND accepted_user_id IS NULL) LIMIT 1'
    )).first()
    if invalid:
        raise RuntimeError('Invitation acceptance data is inconsistent.')
