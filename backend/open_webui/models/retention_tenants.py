"""Tenants the retention sweep has to visit. Lives in the control-plane DB only.

Callers must be in ``system_context()``; under a request's tenant context these
would read and write that tenant's database instead.
"""

import time

from open_webui.internal.db import Base, get_async_db_context
from sqlalchemy import BigInteger, Column, Text, select


class RetentionTenant(Base):
    __tablename__ = 'retention_tenant'

    slug = Column(Text, primary_key=True)
    created_at = Column(BigInteger, nullable=False)


class RetentionTenantsTable:
    async def add(self, slug: str) -> None:
        async with get_async_db_context() as db:
            if await db.get(RetentionTenant, slug) is None:
                db.add(RetentionTenant(slug=slug, created_at=int(time.time())))
                await db.commit()

    async def get_slugs(self) -> list[str]:
        async with get_async_db_context() as db:
            result = await db.execute(select(RetentionTenant.slug).order_by(RetentionTenant.slug))
            return list(result.scalars().all())


RetentionTenants = RetentionTenantsTable()
