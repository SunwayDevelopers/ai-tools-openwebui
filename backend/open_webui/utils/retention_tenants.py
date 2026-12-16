"""Multi-tenant retention: run the sweep in every tenant's own database.

The scheduler has no request, so it has no tenant. IAM also does not give schat a
list of all tenants (super-admin only, by design), so each tenant is recorded the
first time someone uses it. A tenant nobody has used has no chats to expire.
"""

import logging

from open_webui.models.retention_tenants import RetentionTenants
from open_webui.utils.retention import run_retention_sweep
from open_webui.utils.tenant import (
    Identity,
    TenantContext,
    TenantResolutionError,
    get_iam_client,
    system_context,
    tenant_scope,
)

log = logging.getLogger(__name__)

# Slugs this process has already recorded, so requests cost no DB write after the first.
_remembered: set[str] = set()


async def remember_tenant(slug: str) -> None:
    """Record a tenant for the sweep. Never raises: it must not fail a user's request."""
    if slug in _remembered:
        return
    try:
        with system_context():
            await RetentionTenants.add(slug)
        _remembered.add(slug)
    except Exception:
        # Left out of _remembered, so the next request tries again.
        log.warning('Could not record tenant=%s for the retention sweep', slug, exc_info=True)


async def run_tenant_retention_sweep(retention_days: int, batch_limit: int) -> int:
    """Sweep each recorded tenant. One tenant failing does not stop the others."""
    with system_context():
        slugs = await RetentionTenants.get_slugs()

    total = 0
    for slug in slugs:
        try:
            connection = await get_iam_client().get_connection(slug)
            ctx = TenantContext(
                tenant_id=slug,
                slug=slug,
                role='user',
                status='active',
                identity=Identity(email='retention-sweep@schat.internal'),
                connection=connection,
            )
            with tenant_scope(ctx):
                deleted = await run_retention_sweep(retention_days, batch_limit)
            if deleted:
                log.info('Retention sweep removed %s expired chat(s) for tenant=%s', deleted, slug)
            total += deleted
        except TenantResolutionError as e:
            log.warning('Retention sweep skipped tenant=%s: IAM %s %s', slug, e.status_code, e.detail)
        except Exception:
            log.exception('Retention sweep failed for tenant=%s', slug)
    return total
