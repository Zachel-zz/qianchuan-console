#!/usr/bin/env python3
"""Print the public attribution notice after installation."""

from __future__ import annotations

from branding import NOTICE


def main() -> int:
    print(NOTICE, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
