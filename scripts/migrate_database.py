"""Initialize or upgrade a road trip database without starting the application."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.database import DEFAULT_DB, migrate_database  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    print(f"{args.db} -> v{migrate_database(args.db)}")
