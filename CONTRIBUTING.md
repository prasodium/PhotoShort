# Contributing

Thank you for helping. Bug reports, ideas, documentation fixes and code are all welcome.

## Ground rules

These come from the project's purpose and are not negotiable in a pull request:

- **Local only.** No photo, metadata or derived data may be sent over the network. The
  only allowed downloads are pinned, checksum-verified model weights, after the user agrees.
- **No face recognition and no person names.** People may be detected only to mask them out.
- **Originals are read-only.** Never move, rename or modify an input file. The only
  deletion is of duplicates the user selects and confirms, and it goes to the Trash.
- **Never overwrite** an existing file in the output, and never invent a place name.
- **No personal photos** in the repository, in issues or in tests. Tests generate their
  images, and screenshots use the Commons demo set.
- **Layers:** `core` must not import `ml` or `ui`, and `ml` must not import `ui`
  (`tests/test_architecture.py` checks this).

## Set up

```bash
git clone https://github.com/prasodium/PhotoShort.git
cd PhotoShort
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Python 3.11 to 3.13. On Linux, install the CPU build of PyTorch first (see the README).

## Making a change

1. Open an issue first for anything larger than a small fix, so we can agree on the
   approach.
2. Keep pull requests focused. Add or update tests: grouping and export logic is tested
   with synthetic data, and the UI with offscreen smoke tests.
3. Run the checks:

   ```bash
   ruff check . && ruff format --check .
   pytest
   ```

4. If grouping changes, run `photo-sorter evaluate` on the demo set
   (`python scripts/fetch_demo_dataset.py build DIR`) and put the before and after table
   in the pull request.
5. Add a line under `[Unreleased]` in `CHANGELOG.md`.

## Style

- Type hints and docstrings on public functions. Log with `logging`, not `print`
  (except in the CLI).
- Ruff settings are in `pyproject.toml`, with a line length of 100.
- New dependencies must be pinned and have a licence compatible with MIT distribution.
  Add them to `docs/THIRD_PARTY_LICENSES.md`.
- User-facing text: short, plain sentences that say what happens to the user's files.

## Releases (maintainers)

Bump `__version__` in `src/photo_sorter/__init__.py`, move the `[Unreleased]` notes to a
new version in `CHANGELOG.md`, commit, then push a tag `vX.Y.Z`. The Release workflow
builds and smoke-tests the installers on all three systems and publishes them.

By contributing you agree that your contribution is licensed under the MIT licence.
