# Step 7: installers, release CI, open-source files

## Installers

- **PyInstaller 6.22.3**, built as a folder (`packaging/photo_sorter.spec`). The Qt
  libraries (LGPL) stay as separate, replaceable files.
- **Model weights are not bundled.** The app downloads them on first use, with consent,
  and checks their SHA-256.
- **macOS:** `Photo Sorter.app` in a `.dmg` with an Applications link.
  - The built app is 845 MB and the `.dmg` 382 MB (Apple silicon).
- **Windows:** an Inno Setup installer that installs per user (no administrator rights)
  with a Start menu entry, plus a portable `.zip`.
- **Linux:** a `.tar.gz` with `install.sh`, which installs to `~/.local/opt`, adds a
  `photo-sorter` command and a menu entry. Built on Ubuntu 22.04, so it needs glibc 2.35
  or newer. Uses CPU PyTorch.
- **Two fixes the frozen build needed:**
  - torchvision 0.29 names its compiled operators `_C_stable.so`, which the stock hook
    misses, causing "operator torchvision::nms does not exist". The spec collects every
    compiled torchvision library.
  - transformers needs the data files of the `kernels` package, so the spec collects data
    files for the transformers family.
- **Tested locally on macOS:** `--version`, then make-demo, scan, export and undo
  headless. `evaluate --no-cache` gave real SigLIP and DeepLab inference: 108 photos in
  8.9 s on MPS, with scores identical to the source run. The GUI started and stayed up.
- **Not code-signed.** Gatekeeper and SmartScreen warn on first start; the release notes
  explain how to open the app anyway. Signing needs a paid Apple Developer ID and a
  Windows code-signing certificate.
- The icon is drawn in code (`packaging/make_icon.py`), so there is no third-party
  artwork.

## Release workflow

`.github/workflows/release.yml`:

- **Triggers:** a tag `v*`, or a manual run (build only).
- **Build job:** one job per system (macOS on Apple silicon, Windows, Ubuntu 22.04).
  - Checks that the tag matches `__version__`.
  - Builds with `packaging/build.py --smoke-test`, which runs the frozen app headless
    before packaging.
  - Uploads the installers.
- **Release job:**
  - Collects the files and merges the checksums into one `SHA256SUMS.txt`.
  - Takes the notes from the matching `CHANGELOG.md` section plus
    `.github/release-notes-footer.md`.
  - Publishes with `softprops/action-gh-release`.

## Open-source files

- `CHANGELOG.md` (Keep a Changelog) and `CONTRIBUTING.md`, with the ground rules: local
  only, no faces, read-only originals, no personal photos, and the layering.
- `CODE_OF_CONDUCT.md`: adapted from the Contributor Covenant 2.1, with reports through
  GitHub's private form.
- `SECURITY.md`: private vulnerability reporting, and what counts as a security issue.
- Issue forms (bug, idea) that warn not to attach personal photos or reports, a pull
  request template, and Dependabot for Actions.
- The About box credits GeoNames (CC BY 4.0) and the main licences.

## Still open

- **App name:** "Photo Sorter" in a repository called PhotoShort.
- **Licence holder:** "Photo Sorter contributors".
- **The Windows PC's RAM and GPU:** the Windows build uses CPU PyTorch from PyPI. A CUDA
  build would be much larger.
- No Intel Mac build: GitHub's Intel macOS runners are being retired. Intel Mac users can
  run from source.
