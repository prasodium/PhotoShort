
## Downloads

| System | File |
| --- | --- |
| macOS (Apple silicon) | `PhotoSorter-<version>-macos-arm64.dmg` |
| Windows 10 and 11 (64-bit) | `PhotoSorter-<version>-windows-x86_64-setup.exe`, or the `.zip` |
| Linux (x86_64, glibc 2.35 or newer) | `PhotoSorter-<version>-linux-x86_64.tar.gz`, then run `install.sh` |

The installers are not code-signed yet, so the system warns on first start:

- **macOS:** "Apple could not verify Photo Sorter". Drag the app to Applications, open it once
  and choose Done. Then open System Settings, go to Privacy and Security, scroll to Security,
  click **Open Anyway** next to Photo Sorter, and confirm. Later starts open normally.
- **Windows:** SmartScreen may warn. Choose More info, then Run anyway.

Check a download against `SHA256SUMS.txt`. The model weights (about 900 MB) are not
included: the app asks before downloading them on first use.
