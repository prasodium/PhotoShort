"""Entry point for the frozen app (PyInstaller). Same as ``python -m photo_sorter``."""

import multiprocessing
import sys

from photo_sorter.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
