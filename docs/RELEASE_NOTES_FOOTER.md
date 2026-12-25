
## Downloads

| System | File |
| --- | --- |
| macOS (Apple silicon) | `PhotoSorter-<version>-macos-arm64.dmg` |
| Windows 10 and 11 (64-bit) | `PhotoSorter-<version>-windows-x86_64-setup.exe`, or the `.zip` |
| Linux (x86_64, glibc 2.35 or newer) | `PhotoSorter-<version>-linux-x86_64.tar.gz`, then run `install.sh` |

The installers are not code-signed yet:

- **macOS:** the first time, right-click the app and choose Open, or allow it in System
  Settings, then Privacy and Security.
- **Windows:** SmartScreen may warn. Choose More info, then Run anyway.

Check a download against `SHA256SUMS.txt`. The model weights (about 900 MB) are not
included: the app asks before downloading them on first use.
