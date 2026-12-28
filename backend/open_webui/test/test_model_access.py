import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from open_webui.model_catalogue import BASE_MODEL_ID
from open_webui.models import access_grants
from open_webui.models.models import Models
from open_webui.utils import access_control, models


def test_regular_user_can_list_and_use_catalogue_presets_without_database_grants(monkeypatch):
    def unexpected_db_query(*args, **kwargs):
        pytest.fail('Model permission checks must use the catalogue grants')

    monkeypatch.setattr(access_grants, 'get_async_db_context', unexpected_db_query)
    monkeypatch.setattr(models, 'BYPASS_MODEL_ACCESS_CONTROL', False)
    monkeypatch.setattr(models.Groups, 'get_groups_by_member_id', AsyncMock(return_value=[]))
    user = SimpleNamespace(id='regular-user', role='user')
    preset_ids = ('schat-quick', 'schat-deepthink')

    async def check():
        catalogue_items = []
        for model_id in (*preset_ids, BASE_MODEL_ID):
            model = await Models.get_model_by_id(model_id)
            catalogue_items.append({'id': model_id, 'info': model.model_dump()})
        uncatalogued = {'id': 'uncatalogued-provider-model'}

        assert await models.get_filtered_models([*catalogue_items, uncatalogued], user) == catalogue_items
        for item in catalogue_items[:2]:
            # The SChat handler and the provider routers use different entry points.
            await models.check_model_access(user, item)
            await access_control.check_model_access(user, await Models.get_model_by_id(item['id']))

        with pytest.raises(Exception, match='Model not found'):
            await models.check_model_access(user, uncatalogued)
        with pytest.raises(HTTPException) as error:
            await access_control.check_model_access(user, None)
        assert error.value.status_code == 403

        grants = access_grants.AccessGrants
        assert not await grants.has_access(user.id, 'model', uncatalogued['id'])
        assert not await grants.has_access(user.id, 'model', BASE_MODEL_ID, permission='write')
        assert not await grants.get_accessible_resource_ids(
            user.id, 'model', [*preset_ids, BASE_MODEL_ID], permission='write'
        )

    asyncio.run(check())
