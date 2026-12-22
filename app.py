"""Compatibility entry point for container platforms that still invoke app.py."""
from main import main

if __name__ == "__main__":
    raise SystemExit(main())
