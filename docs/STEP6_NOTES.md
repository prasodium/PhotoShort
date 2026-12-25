# Step 6: evaluation, tests, README

## Evaluation tools

- `photo-sorter label-template FOLDER OUT.csv [--count 250]` picks photos to hand-label.
  - It takes short runs of eight neighbouring photos from evenly spaced points on the
    timeline, plus undated photos in proportion to how common they are. Labelling lone
    random photos would leave almost no same-event pairs to score.
  - The CSV has the columns `path,event,label,place,captured_at`. It never overwrites a
    file.
- `photo-sorter evaluate FOLDER LABELS.csv` scores three methods with ARI, NMI, pairwise
  precision, recall and F1, and the share sent to `_Review`: time and GPS only,
  embeddings only, and combined.
  - Photos in `_Review` count as singletons.
  - The optional `label` and `place` columns give folder label and place accuracy.
  - `--report` writes the results as Markdown.
- `--tune` splits whole events into a tuning half and a test half (`--tune-share`,
  `--seed`), so no event is in both.
  - It grid-searches four thresholds, 81 combinations, on the tuning photos only, and
    keeps the best ARI, breaking ties by less review.
  - It reports default and tuned scores on the test photos, and prints the tuned values
    as TOML.
  - The grid is deliberately small: `events.gap_hours`, `grouping.split_similarity`,
    `grouping.merge_event_similarity` and `grouping.attach_similarity`.

## Demo results

- **All 108 photos:** combined ARI 0.822, against 0.596 for time and GPS only and 0.432
  for embeddings only.
- **Names:** labels are right for 72.2% of photos and places for 58.3%, using the new
  `label` and `place` columns in the demo's `labels.csv`.
- **Tuning:**
  - Tuned on 48 photos (4 scenes) and tested on 60 (5 scenes).
  - Test ARI rose from 0.707 with the defaults to 0.748 with the tuned values
    (`gap_hours = 3`, `split_similarity = 0.45`, `merge_event_similarity = 0.75`,
    `attach_similarity = 0.65`).
  - The defaults stay as they are: 9 scenes are too few to justify a change. The tool is
    for your 200 to 300 labelled photos.

## Waiting for your photos

The spec asks for evaluation on 200 to 300 hand-labelled photos of yours. That needs you:
run `label-template` on your folder, fill the event column, and run `evaluate --tune`.
Everything stays on your computer. Paste the summary table, not the file, if you want me
to look at it.

## Tests

- 137 tests, plus 2 opt-in ones (the real Trash and the real models).
- Coverage is 81% without the models and 83% with them (pytest-cov, in CI).
- `core` is between 77% and 100% per module.
- New: `test_editing`, `test_evaluation`, `test_features` (feature pipeline and people-mask
  rules with fake models), and a review-UI test that drives a drag-move, a rename,
  undo/redo, saving and quitting.

## README

- Centred header, collapsible contents, an at-a-glance table, and three Mermaid diagrams
  (pipeline, grouping stages, architecture). All three were parsed with mermaid 11.
- No emoji: the file is pure ASCII.
- All 24 in-page anchors were checked with github-slugger 2.
- Static badges, plus the public Actions badge. No GitHub API badges.
- The screenshots use the Commons demo set and are CC BY-SA 4.0, with per-photo credits
  in `docs/images/CREDITS.md`.
