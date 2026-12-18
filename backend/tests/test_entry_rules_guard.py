"""
Regression tests for the entry_rules.json single-writer / auto-revert guard
(audit 2026-12-18, backend/btc/edge_model.py).

Context: entry_rules.json is the live trade config (allowed assets, entry price
corridor, no_blocks, shadow_only), read by edge_model.get_rules() every few seconds
with no restart required. Before this guard, anything with disk access could change
this file and the live config would silently follow -- which is what was happening
(the corridor and allowed assets were observed flipping minute to minute). These tests
pin down the behavior the guard must keep.
"""
import json
import os
import time


def _write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_first_read_seeds_sanctioned_snapshot_from_existing_file(edge_model, data_dir):
    rules_path = os.path.join(data_dir, "entry_rules.json")
    blessed = {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
               "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True}
    _write(rules_path, blessed)

    live = edge_model.get_rules()

    assert live["allowed_assets"] == ["ETH"]
    assert live["max_entry_price"] == 0.68
    sanctioned_path = os.path.join(data_dir, "entry_rules.sanctioned.json")
    assert os.path.exists(sanctioned_path), "a sanctioned snapshot must be created from the existing file on first read"


def test_unsanctioned_external_edit_is_reverted(edge_model, data_dir):
    """The core bug this guard fixes: a process other than the app changes
    entry_rules.json on disk, with no _bless token. The live config -- and the file
    on disk -- must snap back to the sanctioned values, not follow the edit."""
    rules_path = os.path.join(data_dir, "entry_rules.json")
    blessed = {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
               "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True}
    _write(rules_path, blessed)
    edge_model.get_rules()  # seeds the sanctioned snapshot

    # Simulate the observed flip: BTC instead of ETH, wider corridor, no_blocks off.
    _write(rules_path, {"enabled": True, "allowed_assets": ["BTC"], "min_entry_price": 0.39,
                         "max_entry_price": 0.70, "no_blocks": False, "shadow_only": False})

    live = edge_model.get_rules()

    assert live["allowed_assets"] == ["ETH"], "rogue edit must not change the live allowed assets"
    assert live["max_entry_price"] == 0.68, "rogue edit must not change the live price corridor"
    on_disk = _read(rules_path)
    assert on_disk["allowed_assets"] == ["ETH"], "the file on disk must be reverted, not just the in-memory cache"
    assert on_disk["no_blocks"] is True


def test_missing_file_rebuilds_from_sanctioned_snapshot_not_hardcoded_defaults(edge_model, data_dir):
    """Regression for the specific failure observed in production: the config would
    sometimes reset to DEFAULT_RULES (BTC / 0.39-0.68) rather than the user's actual
    settings. That happens when something deletes entry_rules.json and the old
    bootstrap-from-missing-file path re-creates it from DEFAULT_RULES. The file must now
    rebuild from the sanctioned snapshot once one exists."""
    rules_path = os.path.join(data_dir, "entry_rules.json")
    blessed = {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
               "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True}
    _write(rules_path, blessed)
    edge_model.get_rules()  # seeds the sanctioned snapshot

    os.remove(rules_path)

    live = edge_model.get_rules()

    assert live["allowed_assets"] == ["ETH"], "a deleted file must rebuild from the sanctioned snapshot"
    assert live["max_entry_price"] == 0.68
    assert os.path.exists(rules_path), "the file must be recreated on disk"


def test_bless_token_adopts_new_baseline(edge_model, data_dir):
    """The one sanctioned way to change the config by hand: edit the file and set a
    new, unique _bless token. That edit must be adopted as the new baseline (and the
    token stripped from the file), not reverted."""
    rules_path = os.path.join(data_dir, "entry_rules.json")
    _write(rules_path, {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
                         "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True})
    edge_model.get_rules()

    _write(rules_path, {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.50,
                         "max_entry_price": 0.72, "no_blocks": True, "shadow_only": True,
                         "_bless": "operator-2026-12-18"})

    live = edge_model.get_rules()

    assert live["max_entry_price"] == 0.72, "a blessed edit must take effect immediately"
    on_disk = _read(rules_path)
    assert "_bless" not in on_disk, "the token must be stripped from the file after being consumed"

    # And it becomes the new baseline: a subsequent rogue edit reverts to 0.72, not 0.68.
    _write(rules_path, {"enabled": True, "allowed_assets": ["BTC"], "min_entry_price": 0.39,
                         "max_entry_price": 0.60, "no_blocks": True, "shadow_only": True})
    live2 = edge_model.get_rules()
    assert live2["max_entry_price"] == 0.72
    assert live2["allowed_assets"] == ["ETH"]


def test_stable_config_causes_no_repeated_writes(edge_model, data_dir):
    """A no-op guard that rewrites the sanctioned snapshot on every read would itself
    become a source of churn. Confirms the snapshot's revision only advances on an
    actual bless or revert, not on every get_rules() call."""
    rules_path = os.path.join(data_dir, "entry_rules.json")
    _write(rules_path, {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
                         "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True})
    edge_model.get_rules()
    sanctioned_path = os.path.join(data_dir, "entry_rules.sanctioned.json")
    rev_before = _read(sanctioned_path)["rev"]

    for _ in range(3):
        edge_model.get_rules()

    rev_after = _read(sanctioned_path)["rev"]
    assert rev_after == rev_before, "an unchanged config must not advance the sanctioned snapshot's revision"


def test_same_timestamp_edit_is_still_detected(edge_model, data_dir):
    """Regression (found on Windows 2026-12-18): Windows stamps file times from a coarse
    ~16ms clock, so two writes in the same tick share an mtime. A guard keyed on mtime
    skipped the second write. Force an identical mtime to reproduce that on any OS: the
    rogue edit must still be detected and reverted."""
    rules_path = os.path.join(data_dir, "entry_rules.json")
    _write(rules_path, {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
                         "max_entry_price": 0.68, "no_blocks": True, "shadow_only": True})
    edge_model.get_rules()
    st = os.stat(rules_path)

    _write(rules_path, {"enabled": True, "allowed_assets": ["ETH"], "min_entry_price": 0.45,
                         "max_entry_price": 0.99, "no_blocks": True, "shadow_only": True})
    os.utime(rules_path, ns=(st.st_atime_ns, st.st_mtime_ns))  # same timestamp as before

    live = edge_model.get_rules()

    assert live["max_entry_price"] == 0.68, "a same-timestamp rogue edit must still be reverted"
    assert _read(rules_path)["max_entry_price"] == 0.68
