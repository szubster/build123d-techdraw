"""Allow invoking the CLI via ``python -m build123d_techdraw``."""

import sys

from build123d_techdraw.cli import main

if __name__ == "__main__":
    sys.exit(main())
