"""Pins the model catalogue (hardening plan Item 9).

Models are code now, and two properties of that code are easy to break silently:

1. **The prompt assembly.** The shared policy is stored once and combined with per-model slots.
   If someone reorders the slots or edits the wrong constant, every model's system prompt changes
   at once and nothing raises. These tests pin the exact assembled text for each model against
   the shape that was in production.

2. **The absent-means-permissive fields.** `meta.hidden`, `is_active` and the `builtinTools` map
   are all read so that a MISSING key is the enabling value. Dropping one does not error -- it
   un-hides an embedding model or re-enables a deferred tool. These tests fail if that happens.

No database, no app boot.
"""

import hashlib

from open_webui.model_catalogue import (
    AUTHORITATIVE_DATE,
    BASE_MODEL_ID,
    CODING_TAIL,
    IDENTITY,
    MODEL_CATALOGUE,
    POLICY,
    QWEN_REASONING_TAIL,
    system_prompt,
)

BY_ID = {entry['id']: entry for entry in MODEL_CATALOGUE}

# The five models that carry a system prompt, and which slots each one fills.
PROMPT_SHAPE = {
    'Qwen/Qwen3.6-35B-A3B': (AUTHORITATIVE_DATE, QWEN_REASONING_TAIL),
    BASE_MODEL_ID: (AUTHORITATIVE_DATE, ''),
    'schat-quick': (AUTHORITATIVE_DATE, ''),
    'schat-deepthink': (AUTHORITATIVE_DATE, ''),
    'schat-coding': (AUTHORITATIVE_DATE, CODING_TAIL),
}

# Infrastructure models are invoked by the platform, never chosen by a user, so they carry no
# prompt at all. A prompt appearing here would mean one was pasted onto the embedding or image
# model by mistake.
NO_PROMPT = {'google/gemma-4-E4B-it', 'Qwen/Qwen-Image', 'BAAI/bge-m3'}

# hidden=True keeps a model out of the selector. Flash and Deepthink are the user-facing tiers and
# must stay selectable; everything else must stay hidden. Coder joined the hidden set on
# 2026-08-19 -- it is still a full catalogue entry (prompt, effort, builtinTools all pinned below),
# just withdrawn from the picker, so un-hiding it is a one-line change here and in the catalogue.
EXPECTED_HIDDEN = {
    'Qwen/Qwen3.6-35B-A3B': True,
    'google/gemma-4-E4B-it': True,
    'Qwen/Qwen-Image': True,
    'BAAI/bge-m3': True,
    BASE_MODEL_ID: True,
    'schat-quick': None,
    'schat-coding': True,
    'schat-deepthink': None,
}

# Selectable by a user. Distinct from PRESETS: Coder is still a preset (it chains to the base
# model and carries the full builtinTools map) but is no longer offered in the selector.
SELECTABLE = ('schat-quick', 'schat-deepthink')

PRESETS = ('schat-quick', 'schat-coding', 'schat-deepthink')
BASE_MODEL = BASE_MODEL_ID


# SHA-256 of each assembled prompt, taken from the models that were running in production and
# verified field-for-field against that export. This is the golden pin, and it is deliberately
# NOT expressed in terms of system_prompt() -- the test below that compares against the function
# is self-referential (both sides move together if the function changes), so it cannot catch a
# change to the assembly itself. These hashes can.
#
# A failure here is not necessarily a bug: editing the shared policy SHOULD break it. It means
# "the prompt text changed, confirm that was intended and update the hash in the same commit",
# which is exactly the review gate a governance artefact needs.
GOLDEN_PROMPT_SHA256 = {
    # Updated 2026-09-07: POLICY item 0 (Language) rewritten from "mirror the user's
    # message language" to "default to English, switch only on an explicit request" --
    # a deliberate product decision, not a drift fix. Re-pinned in the same commit.
    'Qwen/Qwen3.6-35B-A3B': ('8a2c9effe6fc0d2468689b7a8eb953bd887d7838b18c4fdc8aea469e99fb3bb6', 2941),
    BASE_MODEL_ID: ('022ff80670c952f659f7eabdaf7fffc25855fb5e8060e08aa1699815467e82b2', 2812),
    'schat-quick': ('022ff80670c952f659f7eabdaf7fffc25855fb5e8060e08aa1699815467e82b2', 2812),
    'schat-coding': ('cb4180c5389b5b7b5931c1b6fc8853d6f08a9165416f9483e6814bb646c38150', 3029),
    'schat-deepthink': ('022ff80670c952f659f7eabdaf7fffc25855fb5e8060e08aa1699815467e82b2', 2812),
}


def test_catalogue_ids_are_exactly_the_expected_set():
    assert set(BY_ID) == set(PROMPT_SHAPE) | NO_PROMPT


def test_assembled_prompts_match_the_golden_hashes():
    for model_id, (expected_sha, expected_len) in GOLDEN_PROMPT_SHA256.items():
        prompt = BY_ID[model_id]['system']
        assert len(prompt) == expected_len, model_id
        assert hashlib.sha256(prompt.encode()).hexdigest() == expected_sha, model_id


def test_flash_and_deepthink_share_the_base_prompt_exactly():
    """Three of the five prompts are the unmodified shared policy. If one drifts, the hash test
    above localises it; this one states the intent."""
    base = GOLDEN_PROMPT_SHA256['schat-quick'][0]
    for model_id in (BASE_MODEL_ID, 'schat-quick', 'schat-deepthink'):
        assert GOLDEN_PROMPT_SHA256[model_id][0] == base, model_id


def test_each_prompt_is_assembled_from_the_shared_policy():
    for model_id, (date, tail) in PROMPT_SHAPE.items():
        assert BY_ID[model_id]['system'] == system_prompt(date=date, tail=tail), model_id


def test_every_prompt_contains_the_shared_policy_verbatim():
    """The point of the shared constant: one edit moves every model together."""
    for model_id in PROMPT_SHAPE:
        assert POLICY in BY_ID[model_id]['system'], model_id
        assert BY_ID[model_id]['system'].startswith(IDENTITY), model_id


def test_the_date_block_precedes_the_policy():
    """Order is load-bearing -- the date is context the policy is read against, not a footnote.
    Checked on every carrier, since the slot is no longer filled on a single model."""
    for model_id in PROMPT_SHAPE:
        prompt = BY_ID[model_id]['system']
        assert prompt.index(AUTHORITATIVE_DATE) < prompt.index(POLICY), model_id


def test_every_prompted_model_carries_the_date_block():
    """Widened from Qwen-only on 2026-08-21. A model that answers against its training cutoff is
    wrong in a way that reads as authoritative, and web search makes that MORE likely, not less.
    If this fails, a model was added without slot 1 -- decide deliberately, do not just re-pin."""
    carriers = [m['id'] for m in MODEL_CATALOGUE if m['system'] and AUTHORITATIVE_DATE in m['system']]
    assert sorted(carriers) == sorted(PROMPT_SHAPE)


def test_only_the_coder_tier_carries_the_coding_tail():
    carriers = [m['id'] for m in MODEL_CATALOGUE if m['system'] and CODING_TAIL in m['system']]
    assert carriers == ['schat-coding']


def test_infrastructure_models_have_no_system_prompt():
    for model_id in NO_PROMPT:
        assert BY_ID[model_id]['system'] is None, model_id


def test_hidden_flag_is_written_out_explicitly():
    """Absence un-hides: the frontend defaults `hidden` to False. So an infrastructure model
    losing this key becomes selectable as a chat model."""
    for model_id, expected in EXPECTED_HIDDEN.items():
        assert BY_ID[model_id]['meta'].get('hidden') is expected, model_id


def test_only_the_intended_tiers_are_selectable():
    """States the outcome the flags above add up to, so a stray `hidden` edit fails as a change
    to the offering rather than as a change to one dict key."""
    selectable = [m['id'] for m in MODEL_CATALOGUE if not m['meta'].get('hidden')]
    assert selectable == list(SELECTABLE)


def test_presets_chain_to_the_base_model():
    """The three tiers are overlays. Delete the base entry and they are orphaned."""
    for model_id in PRESETS:
        assert BY_ID[model_id]['base_model_id'] == BASE_MODEL, model_id
    assert BY_ID[BASE_MODEL]['base_model_id'] is None


def test_tiers_are_differentiated_by_parameters_not_by_prose():
    """Flash and Deepthink share a prompt on purpose -- depth belongs in the parameter. If these
    ever diverge in prose instead, the tier contract has moved to the wrong place."""
    assert BY_ID['schat-quick']['system'] == BY_ID['schat-deepthink']['system']
    # Flash no longer uses the `thinking: False` template switch -- the V4.1 route ignores it.
    # Its depth is a real, low `reasoning_effort` instead (see the ladder test).
    assert 'custom_params' not in BY_ID['schat-quick']['params']


def test_effort_ladder_is_the_decided_one():
    """Pinned, not merely range-checked.

    Coder shipped at 'low' -- the bottom rung on a model whose levels are low/high/max with no
    'medium' -- and nobody noticed, because a plausible-looking value in a data blob reads as
    intentional. Pinning makes a change to the ladder a reviewed decision, the same gate the
    golden prompt hashes provide. Update these alongside a measurement, not casually.
    """
    assert BY_ID['schat-quick']['params']['reasoning_effort'] == 'low'
    assert BY_ID['schat-coding']['params']['reasoning_effort'] == 'high'
    assert BY_ID['schat-deepthink']['params']['reasoning_effort'] == 'xhigh'
    # 'max' is unmeasured on this model family; keep it out until someone measures it.
    efforts = [m['params'].get('reasoning_effort') for m in MODEL_CATALOGUE]
    assert 'max' not in efforts


def test_builtin_tools_are_written_out_rather_than_omitted():
    """utils/middleware.py reads `builtinTools.get(id, True)`, so a MISSING key ENABLES the tool.
    Every preset must therefore state each one explicitly."""
    for model_id in PRESETS:
        tools = BY_ID[model_id]['meta'].get('builtinTools')
        assert isinstance(tools, dict) and tools, model_id
        assert all(isinstance(v, bool) for v in tools.values()), model_id


def test_every_entry_has_the_fields_the_data_layer_requires():
    required = {'id', 'name', 'base_model_id', 'is_active', 'system', 'params', 'meta', 'created_at', 'updated_at'}
    for entry in MODEL_CATALOGUE:
        assert required <= set(entry), entry.get('id')
        assert entry['is_active'] is True, entry['id']


def test_deepseek_tiers_send_images_natively():
    """`vision` decides the image path: True sends the image to the model, False routes it through
    the vision LLM (Gemma) and injects text. Pinned explicitly because a missing key also reads as
    True, so a silent edit here would change behaviour without any error."""
    for model_id in (BASE_MODEL_ID, *PRESETS):
        assert BY_ID[model_id]['meta']['capabilities']['vision'] is True, model_id
