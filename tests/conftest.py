"""Pytest configuration and global fixtures."""

import gc
import os

# Force headless Qt platform before any test module instantiates QApplication
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from rekordbox_collection_manager.gui.workers import wait_for_retired_workers


@pytest.fixture(autouse=True)
def cleanup_gui_workers():
    """Ensure all background worker threads are drained and Qt cycles collected on the main thread."""
    yield
    wait_for_retired_workers(timeout_ms=1000)
    gc.collect()
