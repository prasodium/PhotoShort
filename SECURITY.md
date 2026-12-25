# Security policy

## Supported versions

Only the latest release gets security fixes.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting:
[Report a vulnerability](https://github.com/prasodium/PhotoShort/security/advisories/new).
You should get a first answer within a week.

Please include the version, your operating system, and steps to reproduce. Do not attach
personal photos. If a file triggers the problem, describe it or make a synthetic one.

## What counts

Examples of problems we treat as security issues:

- Any network transfer of photos, metadata or derived data.
- A path where the app could modify, move, overwrite or permanently delete a user's file
  other than the confirmed Trash move of selected duplicates.
- Path traversal through crafted file names, manifests or review files.
- A crafted image that leads to code execution (report decoder bugs upstream too: Pillow,
  libheif, OpenCV).
- Model weights loaded without checking their pinned SHA-256.

## Design notes

- Model weights are pinned to a repository revision and a SHA-256, and loaded with
  `weights_only=True` or as safetensors.
- Undo only removes files listed in the export manifest that are unchanged since export,
  and only inside the output folder.
- The app needs no administrator rights and stores everything in per-user folders.
