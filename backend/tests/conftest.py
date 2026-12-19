"""Keep integration tests off the driver’s active trip, camera archive and settings."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    from app.config import ROOT_DIR, Settings, settings

    sandbox = TemporaryDirectory(prefix="tibet-mock-", ignore_cleanup_errors=True)
    config.add_cleanup(sandbox.cleanup)
    root = Path(sandbox.name)
    trips = root / "trips"
    trips.mkdir()
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setattr(Settings, "db_path", property(lambda self: root / "g318_roadbook.db"))
    patch.setattr(Settings, "trips_dir", property(lambda self: trips))
    patch.setattr(settings, "run_mode", "mock_g318")
    patch.setattr(settings, "trip_id", "202701_xian_lhasa_g318")
    patch.syspath_prepend(str(ROOT_DIR / "scripts"))
    from build_g318_roadbook import build_database

    build_database(settings.db_path)
