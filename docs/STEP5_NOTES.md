# Step 5: review app

The Groups tab is where you check and fix the grouping before export. Nothing here touches
files: the export copies photos into the folders as you left them.

## What you can do

| Action | How |
| --- | --- |
| Rename a folder or trip | Select it, then **Rename** or F2. A trip's events move with it. |
| Merge folders | Select two or more (Ctrl/Cmd-click), then **Merge folders** or Ctrl+M. They merge into the current one. |
| Split | Select photos in the grid, then **New folder from photos** or Ctrl+N. The new folder sits next to the old one, inside the same trip. |
| Move photos | Drag selected photos onto a folder, or use **Move photos to…** (Ctrl+Shift+M) or the right-click menu. |
| Undo or redo | Ctrl+Z / Ctrl+Shift+Z. The tooltip names the edit. Every edit can be undone. |
| Find doubtful photos | Photos the app was unsure about (confidence under 0.5) are tinted. **Only photos to check** hides the rest. The "To check" column counts them per folder. |
| Keep your work | File → Save review (Ctrl+S) writes a JSON file of folder names and photo paths. File → Open review restores it after a new scan of the same folder. |

## Rules

- Folder names must be valid on Windows, macOS and Linux, with no `/` or `\`. Two
  folders side by side cannot share a name in any letter case. Invalid names are refused
  with a suggested fix.
- Folders and trips left empty disappear. Dates and GPS summaries are recomputed from
  reliable capture times only, so an mtime or WhatsApp date never stretches a folder's
  dates.
- A moved photo gets the reason "Moved here by you" and confidence 1.0.
- Your edits are never thrown away silently:
  - Deleting duplicates removes those photos from the edited groups (and from the undo
    history, so undo cannot bring a deleted file back).
  - Scanning again, or turning visual similarity on or off, asks first.
  - Quitting with unsaved edits offers to save them.
- When you open a saved review, photos that are gone are dropped and new photos go to
  `_Review`. A review saved for another folder is refused.

## Code

- `core/editing.py`: `GroupEditor` (rename, merge, new_group, move, remove_paths, undo,
  redo) and `save_session` / `load_session`. Pure Python, tested without Qt
  (`tests/test_editing.py`).
- `ui/groups_view.py`: `FolderTree` (accepts drops), `PhotoGrid` (drags paths) and the
  toolbar and menus. `tests/test_ui_smoke.py` drives a move, a rename, undo/redo, save and
  quitting offscreen.
