"""OPENAI_API_CONFIGS is read from the environment as a JSON object (upstream ignores it)."""

import json

from open_webui.env import json_env_dict

NAME = 'SCHAT_TEST_JSON_ENV'


def test_unset_or_blank_is_empty(monkeypatch):
    monkeypatch.delenv(NAME, raising=False)
    assert json_env_dict(NAME) == {}
    monkeypatch.setenv(NAME, '   ')
    assert json_env_dict(NAME) == {}


def test_object_is_parsed(monkeypatch):
    value = {'0': {'enable': True, 'model_ids': ['a', 'b'], 'auth_type': 'bearer'}}
    monkeypatch.setenv(NAME, json.dumps(value))
    assert json_env_dict(NAME) == value


def test_invalid_json_is_ignored(monkeypatch):
    monkeypatch.setenv(NAME, '{not json')
    assert json_env_dict(NAME) == {}


def test_non_object_is_ignored(monkeypatch):
    monkeypatch.setenv(NAME, '["a", "b"]')
    assert json_env_dict(NAME) == {}
