"""Step 6: evaluation helpers (split, tuning, name scores, labelling sample, CLI)."""

from datetime import timedelta

from photo_sorter.__main__ import main
from photo_sorter.core.evaluation import (
    Truth,
    name_scores,
    read_truth,
    sample_for_labelling,
    score,
    split_by_event,
    tune,
    with_params,
)
from photo_sorter.core.grouping import group_photos

from .test_grouping import KATHMANDU, KOLKATA, T0, rec


def test_score_perfect_and_review_as_singletons():
    perfect = score("x", ["a", "a", "b"], ["1", "1", "2"])
    assert perfect.ari == 1.0 and perfect.pair_precision == 1.0 and perfect.pair_recall == 1.0
    cautious = score("x", ["a", "a"], ["review:1", "review:2"])
    assert cautious.pair_recall == 0.0 and cautious.review_share == 1.0


def test_split_keeps_events_whole():
    truth = {f"/p{i}": Truth(f"e{i % 6}") for i in range(30)}
    tune_paths, test_paths = split_by_event(truth, 0.5, seed=1)
    assert len(tune_paths) + len(test_paths) == 30
    assert not {truth[p].event for p in tune_paths} & {truth[p].event for p in test_paths}
    assert split_by_event(truth, 0.5, seed=1) == (tune_paths, test_paths)  # reproducible


def test_with_params_and_tune(settings):
    changed = with_params(settings, {"events.gap_hours": 3.0})
    assert changed.events.gap_hours == 3.0 and settings.events.gap_hours != 3.0
    # Two outings 4 hours apart: only a gap under 4 h separates them.
    a = [rec(f"a{i}", T0 + timedelta(minutes=10 * i), KOLKATA) for i in range(4)]
    b = [rec(f"b{i}", T0 + timedelta(hours=4, minutes=10 * i), KOLKATA) for i in range(4)]
    truth = {r.path: Truth("A" if r in a else "B") for r in a + b}
    result = tune(a + b, [], None, truth, sorted(truth), settings,
                  grid={"events.gap_hours": (3.0, 6.0)})  # fmt: skip
    assert result.params == {"events.gap_hours": 3.0} and result.tune_scores.ari == 1.0
    assert "[events]\ngap_hours = 3" in result.toml()


def test_name_scores(settings):
    photos = [rec(f"k{i}", T0 + timedelta(minutes=i), KATHMANDU) for i in range(3)]
    grouping = group_photos(photos, [], settings)
    truth = {r.path: Truth("x", label="", place="Kathmandu") for r in photos}
    names = name_scores(grouping, truth, [r.path for r in photos])
    assert names.place_accuracy == 1.0 and names.label_accuracy is None


def test_sample_takes_runs_of_neighbours():
    photos = [rec(f"d{i:03d}", T0 + timedelta(hours=i)) for i in range(400)]
    photos += [rec(f"u{i:03d}") for i in range(100)]
    picked = sample_for_labelling(photos, count=100, seed=0)
    assert len(picked) == 100
    undated = [r for r in picked if r.captured_at is None]
    assert 15 <= len(undated) <= 25  # in proportion: 20% of the folder
    dated = sorted(r.path for r in picked if r.captured_at)
    assert "/in/d000" in dated and "/in/d001" in dated  # a run, not lone photos


def test_label_template_and_evaluate_cli(tmp_path, capsys, monkeypatch):
    from photo_sorter.core import paths

    monkeypatch.setattr(paths, "analysis_cache_file", lambda: tmp_path / "cache.sqlite3")
    monkeypatch.setattr(paths, "config_file", lambda: tmp_path / "none.toml")
    monkeypatch.setattr(paths, "labels_file", lambda: tmp_path / "none.txt")
    monkeypatch.setattr(paths, "setup_logging", lambda level: None)
    demo = tmp_path / "demo"
    assert main(["make-demo", str(demo)]) == 0
    template = tmp_path / "labels.csv"
    assert main(["label-template", str(demo), str(template), "--count", "20"]) == 0
    assert main(["label-template", str(demo), str(template)]) == 2  # never overwrites
    rows = template.read_text().splitlines()
    assert rows[0] == "path,event,label,place,captured_at" and len(rows) == 21
    # Fill the event column with the capture day and evaluate.
    filled = [rows[0]] + [
        r.replace(",,,,", f",day{r.split(',')[-1][:10] or 'none'},,,", 1) for r in rows[1:]
    ]
    template.write_text("\n".join(filled) + "\n")
    report = tmp_path / "report.md"
    assert main(["evaluate", str(demo), str(template), "--no-visual", "--report", str(report)]) == 0
    assert "| Time and GPS only |" in report.read_text()
    assert len(read_truth(template, demo)) >= 2
