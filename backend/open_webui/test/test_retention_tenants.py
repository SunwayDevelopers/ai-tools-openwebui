"""Multi-tenant retention: tenants are recorded once, and each is swept in its own context."""

from __future__ import annotations

import open_webui.utils.retention_tenants as RT
from open_webui.test.conftest import run, sample_resolve_body
from open_webui.utils import tenant as T


class _FakeTable:
    def __init__(self, slugs=(), fail=False):
        self.slugs = list(slugs)
        self.fail = fail
        self.adds = []

    async def add(self, slug):
        assert T.is_system_context(), 'the registry must use the control-plane DB'
        if self.fail:
            raise RuntimeError('db down')
        self.adds.append(slug)

    async def get_slugs(self):
        assert T.is_system_context()
        return self.slugs


class _FakeIAM:
    def __init__(self, missing=()):
        self.missing = set(missing)

    async def get_connection(self, slug):
        if slug in self.missing:
            raise T.TenantResolutionError(404, 'unknown business unit')
        return T.ConnectionBundle.model_validate(sample_resolve_body(slug)['connection'])


def _patch(monkeypatch, table, iam=None, sweep=None):
    monkeypatch.setattr(RT, 'RetentionTenants', table)
    monkeypatch.setattr(RT, '_remembered', set())
    monkeypatch.setattr(RT, 'get_iam_client', lambda: iam or _FakeIAM())
    if sweep:
        monkeypatch.setattr(RT, 'run_retention_sweep', sweep)


def test_tenant_is_recorded_once(monkeypatch):
    table = _FakeTable()
    _patch(monkeypatch, table)

    async def twice():
        await RT.remember_tenant('a')
        await RT.remember_tenant('a')

    run(twice())
    assert table.adds == ['a']


def test_recording_failure_does_not_raise_and_is_retried(monkeypatch):
    table = _FakeTable(fail=True)
    _patch(monkeypatch, table)
    run(RT.remember_tenant('a'))
    assert 'a' not in RT._remembered


def test_each_tenant_is_swept_outside_the_system_context(monkeypatch):
    seen = []

    async def sweep(days, batch, db=None):
        seen.append((T.require_tenant_context().slug, T.is_system_context()))
        return 2

    _patch(monkeypatch, _FakeTable(['a', 'b']), sweep=sweep)

    async def inside_scheduler():
        # The scheduler task runs in the system context it inherits from the lifespan.
        with T.system_context():
            total = await RT.run_tenant_retention_sweep(30, 100)
            assert T.is_system_context()
            assert T.get_tenant_context() is None
        return total

    assert run(inside_scheduler()) == 4
    assert seen == [('a', False), ('b', False)]


def test_one_bad_tenant_does_not_stop_the_others(monkeypatch):
    seen = []

    async def sweep(days, batch, db=None):
        slug = T.require_tenant_context().slug
        if slug == 'b':
            raise RuntimeError('tenant db unreachable')
        seen.append(slug)
        return 1

    _patch(monkeypatch, _FakeTable(['a', 'b', 'c', 'd']), iam=_FakeIAM(missing={'a'}), sweep=sweep)

    assert run(RT.run_tenant_retention_sweep(30, 100)) == 2
    assert seen == ['c', 'd']
    assert T.get_tenant_context() is None
