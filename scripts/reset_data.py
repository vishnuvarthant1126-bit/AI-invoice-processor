"""Delete the local database and stored uploads (asks for confirmation).

    python scripts/reset_data.py          # interactive
    python scripts/reset_data.py --yes    # no prompt
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import load_settings  # noqa: E402


def main() -> None:
    s = load_settings()
    targets = [p for p in (s.db_path, s.uploads_dir) if p.exists()]
    if not targets:
        print("Nothing to delete.")
        return
    print("Will delete:\n  " + "\n  ".join(map(str, targets)))
    if "--yes" not in sys.argv and input("Type 'yes' to continue: ").strip().lower() != "yes":
        print("Cancelled.")
        return
    for p in targets:
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    for extra in s.data_dir.glob("invoices.db-*"):
        extra.unlink()
    print("Local data reset.")


if __name__ == "__main__":
    main()
