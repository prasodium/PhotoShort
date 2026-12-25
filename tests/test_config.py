from photo_sorter.config import load_settings


def test_defaults_load():
    s = load_settings()
    assert s.duplicates.phash_max_distance == 6
    assert s.events.gap_hours == 6
    assert "tour" in s.labels


def test_user_override_and_unknown_keys(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[duplicates]\nphash_max_distance = 4\nnot_a_key = 1\n")
    labels = tmp_path / "labels.txt"
    labels.write_text("# comment\nbeach\n\nwedding\n")
    s = load_settings(cfg, labels)
    assert s.duplicates.phash_max_distance == 4
    assert s.duplicates.min_phash_contrast == 8.0
    assert s.labels == ("beach", "wedding")


def test_broken_user_config_falls_back(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("this is [not toml")
    assert load_settings(cfg).duplicates.phash_max_distance == 6
