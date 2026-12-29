"""Allow running via `python3 -m marvin_daemon`."""

import sys

from .main import cli_main

if __name__ == "__main__":
    sys.exit(cli_main())
