## What and why

## How it was tested

- [ ] `ruff check . && ruff format --check .`
- [ ] `pytest`
- [ ] If grouping changed: `photo-sorter evaluate` table on the demo set, before and after

## Checklist

- [ ] Originals stay read-only; nothing new is sent over the network
- [ ] No personal photos, metadata or thumbnails added
- [ ] `CHANGELOG.md` updated under `[Unreleased]`
