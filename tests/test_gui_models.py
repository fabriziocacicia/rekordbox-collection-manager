"""Tests for GUI models, backend helpers, and view components."""

import os
import unittest
from unittest.mock import patch

# Set offscreen platform for headless Qt testing
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from rekordbox_collection_manager.edit_play_count import (
    search_tracks,
    set_track_play_count,
    update_track_play_count,
)
from rekordbox_collection_manager.gui.chip import DJChipsContainer
from rekordbox_collection_manager.gui.history_detail_view import HistoryDetailView
from rekordbox_collection_manager.gui.history_view import (
    HistoryView,
    LocationDelegate,
    LocationLineEdit,
)
from rekordbox_collection_manager.gui.play_count_view import PlayCountView
from rekordbox_collection_manager.gui.tracks_view import TracksView
from rekordbox_collection_manager.rename_history import (
    batch_update_history_records,
    fetch_history_records,
)

# Shared QApplication instance for Qt unit tests
app = QApplication.instance()
if app is None:
    app = QApplication([])


class TestDatabaseHelpers(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    ArtistID VARCHAR(255),
                    SrcArtistName VARCHAR(255),
                    SearchStr VARCHAR(255),
                    DJPlayCount INTEGER,
                    FolderPath VARCHAR(255),
                    FileNameL VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0,
                    updated_at VARCHAR(255)
                );
            """)
            conn.exec_driver_sql("""
                CREATE TABLE djmdHistory (
                    ID VARCHAR(255) PRIMARY KEY,
                    Name VARCHAR(255),
                    ParentID VARCHAR(255),
                    Attribute INTEGER,
                    DateCreated VARCHAR(255),
                    Seq INTEGER,
                    UUID VARCHAR(255),
                    rb_data_status INTEGER DEFAULT 0,
                    rb_local_data_status INTEGER DEFAULT 0,
                    rb_local_deleted INTEGER DEFAULT 0,
                    rb_local_synced INTEGER DEFAULT 1,
                    created_at VARCHAR(255),
                    updated_at VARCHAR(255)
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdContent (ID, Title, SrcArtistName, SearchStr, DJPlayCount, rb_local_deleted)
                VALUES 
                    ('1', 'Titanium', 'David Guetta', 'titanium', 5, 0),
                    ('2', 'One More Time', 'Daft Punk', 'one more time', 2, 0);
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdHistory (ID, Name, ParentID, Attribute, DateCreated, Seq, rb_local_deleted)
                VALUES 
                    ('root', 'root', NULL, 1, '2026-01-01', 0, 0),
                    ('2026', '2026', 'root', 1, '2026-01-01', 1, 0),
                    ('202608', '8', '2026', 1, '2026-08-01', 8, 0),
                    ('h1', 'HISTORY 2026-08-10', '202608', 0, '2026-08-10', 1, 0),
                    ('h2', 'HISTORY 2026-08-20', '202608', 0, '2026-08-20', 2, 0);
            """)

    def test_set_track_play_count(self):
        old_val, new_val = set_track_play_count(self.engine, "1", 42)
        self.assertEqual(old_val, 5)
        self.assertEqual(new_val, 42)

        # Floor at zero test
        old_val, new_val = set_track_play_count(self.engine, "1", -10)
        self.assertEqual(old_val, 42)
        self.assertEqual(new_val, 0)

    def test_batch_update_history_records(self):
        records = fetch_history_records(self.engine)
        self.assertEqual(len(records), 2)

        updates = [
            {
                "record": records[0],
                "new_name": "HISTORY 2026-08-12 @ Fabric",
                "new_date": "2026-08-12",
            },
            {
                "record": records[1],
                "new_name": "HISTORY 2026-09-05 @ Amnesia",
                "new_date": "2026-09-05",
            },
        ]

        stats = batch_update_history_records(self.engine, updates, auto_realign=True)
        self.assertEqual(stats["updated_count"], 2)

        updated_records = fetch_history_records(self.engine)
        names = {r["name"] for r in updated_records}
        self.assertIn("HISTORY 2026-08-12 @ Fabric", names)
        self.assertIn("HISTORY 2026-09-05 @ Amnesia", names)


class TestHistoryView(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdHistory (
                    ID VARCHAR(255) PRIMARY KEY,
                    Name VARCHAR(255),
                    ParentID VARCHAR(255),
                    Attribute INTEGER,
                    DateCreated VARCHAR(255),
                    Seq INTEGER,
                    UUID VARCHAR(255),
                    rb_data_status INTEGER DEFAULT 0,
                    rb_local_data_status INTEGER DEFAULT 0,
                    rb_local_deleted INTEGER DEFAULT 0,
                    rb_local_synced INTEGER DEFAULT 1,
                    created_at VARCHAR(255),
                    updated_at VARCHAR(255)
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdHistory (ID, Name, ParentID, Attribute, DateCreated, Seq, rb_local_deleted)
                VALUES 
                    ('root', 'root', NULL, 1, '2026-01-01', 0, 0),
                    ('2026', '2026', 'root', 1, '2026-01-01', 1, 0),
                    ('202608', '8', '2026', 1, '2026-08-01', 8, 0),
                    ('h1', 'HISTORY 2026-08-10', '202608', 0, '2026-08-10', 1, 0),
                    ('h2', 'HISTORY 2026-08-20 @ Space', '202608', 0, '2026-08-20', 2, 0);
            """)
        self.records = fetch_history_records(self.engine)
        self.view = HistoryView()
        self.view.set_data(self.engine, self.records)

    def test_initial_table_population(self):
        self.assertEqual(self.view.table.rowCount(), 2)
        self.assertEqual(len(self.view.staged_edits), 0)
        self.assertFalse(self.view.save_btn.isEnabled())

    def test_inline_editing_stages_changes(self):
        # Edit name of row 0
        name_item = self.view.table.item(0, 2)
        name_item.setText("HISTORY 2026-08-10 @ Fabric VIP")
        self.view._on_cell_changed(0, 2)

        self.assertEqual(len(self.view.staged_edits), 1)
        self.assertTrue(self.view.save_btn.isEnabled())
        self.assertTrue(self.view.discard_btn.isEnabled())
        status_item = self.view.table.item(0, 0)
        self.assertEqual(status_item.text(), "● Staged")

    def test_search_filter(self):
        self.view.search_input.setText("Space")
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.table.item(0, 2).text(), "HISTORY 2026-08-20")
        self.assertEqual(self.view.table.item(0, 3).text(), "Space")

    def test_inline_editing_location_and_djs(self):
        # Edit location of row 0
        loc_item = self.view.table.item(0, 3)
        rec_id = loc_item.data(Qt.ItemDataRole.UserRole)
        loc_item.setText("Amnesia")
        self.view._on_cell_changed(0, 3)
        self.assertEqual(len(self.view.staged_edits), 1)
        self.assertIn("Amnesia", self.view.staged_edits[rec_id]["name"])

        # Edit played with of row 0
        art_item = self.view.table.item(0, 4)
        art_item.setText("Carl Cox")
        self.view._on_cell_changed(0, 4)
        self.assertIn("Amnesia", self.view.staged_edits[rec_id]["name"])
        self.assertIn("Carl Cox", self.view.staged_edits[rec_id]["name"])

    def test_folder_tree_arrow_key_navigation_updates_table(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        records = [
            {"id": "h1", "name": "HISTORY 2026-08-10", "date": "2026-08-10", "is_deleted": False},
            {"id": "h2", "name": "HISTORY 2026-09-15 @ Amnesia", "date": "2026-09-15", "is_deleted": False},
        ]
        self.view.set_data(self.engine, records)

        # Initially All Sessions is selected and current
        self.assertEqual(self.view.active_folder_filter, "active_all")
        self.assertEqual(self.view.table.rowCount(), 2)
        self.assertIsNotNone(self.view.folder_tree.currentItem())
        self.assertEqual(self.view.folder_tree.currentItem().data(0, Qt.ItemDataRole.UserRole), "active_all")

        # Press Down arrow to navigate to Year (2026)
        key_down = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        self.view.folder_tree.keyPressEvent(key_down)
        self.assertEqual(self.view.active_folder_filter, "active_year_2026")
        self.assertEqual(self.view.table.rowCount(), 2)

        # Press Down arrow to navigate to September (202609)
        self.view.folder_tree.keyPressEvent(key_down)
        self.assertEqual(self.view.active_folder_filter, "active_month_202609")
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.table.item(0, 1).text(), "2026-09-15")

        # Press Down arrow to navigate to August (202608)
        self.view.folder_tree.keyPressEvent(key_down)
        self.assertEqual(self.view.active_folder_filter, "active_month_202608")
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.table.item(0, 1).text(), "2026-08-10")

        # Press Up arrow to navigate back to September (202609)
        key_up = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
        self.view.folder_tree.keyPressEvent(key_up)
        self.assertEqual(self.view.active_folder_filter, "active_month_202609")
        self.assertEqual(self.view.table.rowCount(), 1)
        self.assertEqual(self.view.table.item(0, 1).text(), "2026-09-15")

    def test_confirm_unsaved_changes_handles_table_staged_edits(self):
        loc_item = self.view.table.item(0, 3)
        rec_id = loc_item.data(Qt.ItemDataRole.UserRole)
        loc_item.setText("Circoloco")
        self.view._on_cell_changed(0, 3)
        self.assertEqual(len(self.view.staged_edits), 1)

        with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.view.confirm_unsaved_changes())
        self.assertEqual(len(self.view.staged_edits), 1)

        with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.view.confirm_unsaved_changes())
        self.assertEqual(len(self.view.staged_edits), 0)

        loc_item = self.view.table.item(0, 3)
        rec_id = loc_item.data(Qt.ItemDataRole.UserRole)
        loc_item.setText("DC10")
        self.view._on_cell_changed(0, 3)
        with patch("rekordbox_collection_manager.gui.history_view.is_rekordbox_running", return_value=False), \
             patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(self.view.confirm_unsaved_changes())
        self.assertEqual(len(self.view.staged_edits), 0)
        with self.engine.connect() as conn:
            saved_name = conn.exec_driver_sql(
                "SELECT Name FROM djmdHistory WHERE ID = :id",
                {"id": rec_id},
            ).fetchone()[0]
        self.assertIn("DC10", saved_name)


class TestPlayCountView(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        with self.engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    ArtistID VARCHAR(255),
                    SrcArtistName VARCHAR(255),
                    SearchStr VARCHAR(255),
                    DJPlayCount INTEGER,
                    FolderPath VARCHAR(255),
                    FileNameL VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0,
                    updated_at VARCHAR(255)
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdContent (ID, Title, SrcArtistName, SearchStr, DJPlayCount, rb_local_deleted)
                VALUES 
                    ('1', 'Titanium', 'David Guetta', 'titanium', 5, 0),
                    ('2', 'One More Time', 'Daft Punk', 'one more time', 0, 0);
            """)
        self.view = PlayCountView()
        self.view.engine = self.engine
        # Synchronously populate records for test
        self.view.records = search_tracks(self.engine, "")
        self.view._populate_table()

    def test_table_populated(self):
        self.assertEqual(self.view.table.rowCount(), 2)
        self.assertEqual(self.view.table.columnCount(), 6)
        status_item = self.view.table.item(0, 0)
        self.assertEqual(status_item.text(), "Clean")

    def _find_row_by_track_id(self, track_id: str) -> int:
        for r in range(self.view.table.rowCount()):
            if self.view.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == track_id:
                return r
        raise ValueError(f"Track ID {track_id} not found in table")

    def test_stepper_and_delta_stages_changes(self):
        self.view._apply_track_delta("1", 1)
        row_idx = self._find_row_by_track_id("1")
        count_item = self.view.table.item(row_idx, 3)
        status_item = self.view.table.item(row_idx, 0)

        # UI updated
        self.assertEqual(count_item.text(), "6")
        self.assertEqual(status_item.text(), "● Staged")
        self.assertIn("1", self.view.staged_edits)
        self.assertEqual(self.view.staged_edits["1"]["new_count"], 6)
        self.assertTrue(self.view.save_btn.isEnabled())
        self.assertTrue(self.view.discard_btn.isEnabled())
        self.assertIn("1 track modified", self.view.status_label.text())

        # DB is untouched in staging phase
        with self.engine.connect() as conn:
            val = conn.exec_driver_sql("SELECT DJPlayCount FROM djmdContent WHERE ID = '1'").fetchone()[0]
            self.assertEqual(val, 5)

        # Applying delta back to original un-stages it
        self.view._apply_track_delta("1", -1)
        self.assertEqual(count_item.text(), "5")
        self.assertEqual(status_item.text(), "Clean")
        self.assertNotIn("1", self.view.staged_edits)
        self.assertFalse(self.view.save_btn.isEnabled())
        self.assertFalse(self.view.discard_btn.isEnabled())

    def test_discard_changes(self):
        self.view._apply_track_delta("1", 2)
        self.assertIn("1", self.view.staged_edits)

        with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            self.view._on_discard_changes()

        row_idx = self._find_row_by_track_id("1")
        self.assertEqual(self.view.table.item(row_idx, 3).text(), "5")
        self.assertEqual(self.view.table.item(row_idx, 0).text(), "Clean")
        self.assertEqual(len(self.view.staged_edits), 0)
        self.assertFalse(self.view.save_btn.isEnabled())

    def test_save_all_changes(self):
        self.view._apply_track_delta("1", 3)
        self.assertEqual(self.view.staged_edits["1"]["new_count"], 8)

        with patch("rekordbox_collection_manager.gui.play_count_view.is_rekordbox_running", return_value=False), \
             patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Save), \
             patch("PySide6.QtWidgets.QMessageBox.information"):
            self.view._on_save_success(1)

        self.assertEqual(len(self.view.staged_edits), 0)
        row_idx = self._find_row_by_track_id("1")
        self.assertEqual(self.view.table.item(row_idx, 3).text(), "8")
        self.assertEqual(self.view.table.item(row_idx, 0).text(), "Clean")

    def test_row_highlighting_persists_across_repopulate(self):
        self.view._apply_track_delta("1", 1)
        self.view._populate_table()
        row_idx = self._find_row_by_track_id("1")
        self.assertEqual(self.view.table.item(row_idx, 0).text(), "● Staged")
        self.assertEqual(self.view.table.item(row_idx, 3).text(), "6")

    def test_play_count_column_read_only(self):
        row_idx = self._find_row_by_track_id("1")
        count_item = self.view.table.item(row_idx, 3)
        self.assertFalse(bool(count_item.flags() & Qt.ItemFlag.ItemIsEditable))

    def _click_header_and_wait(self, col: int) -> None:
        self.view._on_header_section_clicked(col)
        if self.view.active_search_worker:
            self.view.active_search_worker.wait(2000)
            app.processEvents()

    def test_header_sort_by_play_count(self):
        # Initial: track 1 has 5 plays, track 2 has 0 plays
        # First click on Play Count (col 3) -> Descending (highest plays first)
        self._click_header_and_wait(3)
        self.assertEqual(self.view.table.item(0, 1).text(), "Titanium")
        self.assertEqual(self.view.table.item(0, 3).text(), "5")
        self.assertEqual(self.view.table.item(1, 1).text(), "One More Time")
        self.assertEqual(self.view.table.item(1, 3).text(), "0")

        # Second click -> Ascending (lowest plays first)
        self._click_header_and_wait(3)
        self.assertEqual(self.view.table.item(0, 1).text(), "One More Time")
        self.assertEqual(self.view.table.item(0, 3).text(), "0")
        self.assertEqual(self.view.table.item(1, 1).text(), "Titanium")
        self.assertEqual(self.view.table.item(1, 3).text(), "5")

    def test_header_sort_by_title_and_artist(self):
        # Click Title (col 1) -> Ascending (One More Time before Titanium)
        self._click_header_and_wait(1)
        self.assertEqual(self.view.table.item(0, 1).text(), "One More Time")
        self.assertEqual(self.view.table.item(1, 1).text(), "Titanium")

        # Click Title again -> Descending
        self._click_header_and_wait(1)
        self.assertEqual(self.view.table.item(0, 1).text(), "Titanium")
        self.assertEqual(self.view.table.item(1, 1).text(), "One More Time")

        # Click Artist (col 2) -> Ascending (Daft Punk before David Guetta)
        self._click_header_and_wait(2)
        self.assertEqual(self.view.table.item(0, 2).text(), "Daft Punk")
        self.assertEqual(self.view.table.item(1, 2).text(), "David Guetta")

    def test_header_sort_by_status(self):
        # Stage track 2
        self.view._apply_track_delta("2", 1)
        # Click Status (col 0) -> Staged first
        self._click_header_and_wait(0)
        self.assertEqual(self.view.table.item(0, 0).text(), "● Staged")
        self.assertEqual(self.view.table.item(0, 1).text(), "One More Time")
        self.assertEqual(self.view.table.item(1, 0).text(), "Clean")
        self.assertEqual(self.view.table.item(1, 1).text(), "Titanium")

    def test_confirm_unsaved_changes_save_discard_cancel(self):
        self.view._apply_track_delta("1", 2)
        with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.view.confirm_unsaved_changes())
        self.assertIn("1", self.view.staged_edits)

        with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.view.confirm_unsaved_changes())
        self.assertEqual(len(self.view.staged_edits), 0)
        self.assertEqual(self.view.table.item(self._find_row_by_track_id("1"), 3).text(), "5")

        self.view._apply_track_delta("1", 3)
        with patch("rekordbox_collection_manager.gui.play_count_view.is_rekordbox_running", return_value=False), \
             patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(self.view.confirm_unsaved_changes())
        self.assertEqual(len(self.view.staged_edits), 0)
        with self.engine.connect() as conn:
            val = conn.exec_driver_sql("SELECT DJPlayCount FROM djmdContent WHERE ID = '1'").fetchone()[0]
        self.assertEqual(val, 8)



class TestAssets(unittest.TestCase):
    def test_asset_path_resolution(self):
        from rekordbox_collection_manager.gui.assets import get_app_icon, get_asset_path

        icon_path = get_asset_path("icon.png")
        self.assertIsNotNone(icon_path)
        self.assertTrue(os.path.exists(icon_path))

        icon = get_app_icon()
        self.assertFalse(icon.isNull())

    def test_macos_metadata(self):
        from rekordbox_collection_manager.gui.assets import get_asset_path
        from rekordbox_collection_manager.gui.macos import (
            setup_macos_app_metadata,
            update_macos_menu_title,
        )

        # Should execute safely without throwing exceptions
        setup_macos_app_metadata(
            app_name="Rekordbox Collection Manager",
            icon_path=get_asset_path("icon.png"),
        )
        update_macos_menu_title("Rekordbox Collection Manager")


class TestMainWindowSidebar(unittest.TestCase):
    def setUp(self):
        from rekordbox_collection_manager.gui.main_window import MainWindow

        with patch.object(MainWindow, "load_database"), patch.object(MainWindow, "_check_rekordbox_status"):
            self.window = MainWindow(initial_db_path=None)

    def tearDown(self):
        self.window.safety_timer.stop()
        self.window.close()

    def test_sidebar_initial_state(self):
        self.assertFalse(self.window.is_sidebar_collapsed)
        self.assertEqual(self.window.sidebar_frame.width(), 200)
        self.assertEqual(self.window.btn_tracks.text(), "🎵  Tracks")
        self.assertEqual(self.window.btn_playlists.text(), "📁  Playlists")
        self.assertEqual(self.window.btn_tags.text(), "🏷️  Tags")
        self.assertEqual(self.window.btn_history.text(), "🕒  History Sessions")
        self.assertEqual(self.window.btn_play_count.text(), "🔢  Play Counts")
        self.assertEqual(self.window.btn_replace_file.text(), "🔄  Replace File")
        self.assertEqual(self.window.btn_analytics.text(), "📊  Analytics")
        self.assertEqual(self.window.btn_stores.text(), "🏪  Stores")
        self.assertEqual(self.window.btn_info.text(), "ℹ️  Collection Info")
        self.assertFalse(self.window.sidebar_section_label.isHidden())
        self.assertFalse(self.window.app_ver.isHidden())
        self.assertEqual(self.window.btn_collapse_sidebar.text(), "◀")

    def test_sidebar_collapse(self):
        self.window.set_sidebar_collapsed(True, animate=False)
        self.assertTrue(self.window.is_sidebar_collapsed)
        self.assertEqual(self.window.sidebar_frame.width(), 60)
        self.assertEqual(self.window.btn_tracks.text(), "🎵")
        self.assertEqual(self.window.btn_playlists.text(), "📁")
        self.assertEqual(self.window.btn_tags.text(), "🏷️")
        self.assertEqual(self.window.btn_history.text(), "🕒")
        self.assertEqual(self.window.btn_play_count.text(), "🔢")
        self.assertEqual(self.window.btn_replace_file.text(), "🔄")
        self.assertEqual(self.window.btn_analytics.text(), "📊")
        self.assertEqual(self.window.btn_stores.text(), "🏪")
        self.assertEqual(self.window.btn_info.text(), "ℹ️")
        self.assertTrue(self.window.sidebar_section_label.isHidden())
        self.assertTrue(self.window.app_ver.isHidden())
        self.assertEqual(self.window.btn_collapse_sidebar.text(), "▶")
        self.assertEqual(self.window.btn_tracks.toolTip(), "Tracks")
        self.assertEqual(self.window.btn_playlists.toolTip(), "Playlists")
        self.assertEqual(self.window.btn_tags.toolTip(), "Tags")
        self.assertEqual(self.window.btn_history.toolTip(), "History Sessions")
        self.assertEqual(self.window.btn_play_count.toolTip(), "Play Counts")
        self.assertEqual(self.window.btn_replace_file.toolTip(), "Replace File")
        self.assertEqual(self.window.btn_analytics.toolTip(), "Analytics")
        self.assertEqual(self.window.btn_stores.toolTip(), "Stores")
        self.assertEqual(self.window.btn_info.toolTip(), "Collection Info")

    def test_nav_click_stores_view_refresh_when_active(self):
        self.window.stacked_widget.setCurrentIndex(7)
        with patch.object(self.window.stores_view, "refresh") as mock_refresh:
            self.window._on_nav_clicked(7)
            mock_refresh.assert_called_once()

    def test_sidebar_expand(self):
        self.window.set_sidebar_collapsed(True, animate=False)
        self.window.set_sidebar_collapsed(False, animate=False)
        self.assertFalse(self.window.is_sidebar_collapsed)
        self.assertEqual(self.window.sidebar_frame.width(), 200)
        self.assertEqual(self.window.btn_tracks.text(), "🎵  Tracks")
        self.assertEqual(self.window.btn_playlists.text(), "📁  Playlists")
        self.assertEqual(self.window.btn_tags.text(), "🏷️  Tags")
        self.assertEqual(self.window.btn_history.text(), "🕒  History Sessions")
        self.assertFalse(self.window.sidebar_section_label.isHidden())
        self.assertFalse(self.window.app_ver.isHidden())
        self.assertEqual(self.window.btn_collapse_sidebar.text(), "◀")

    def test_sidebar_toggle(self):
        self.window.toggle_sidebar()
        self.assertTrue(self.window.is_sidebar_collapsed)
        self.window.toggle_sidebar()
        self.assertFalse(self.window.is_sidebar_collapsed)

    def test_nav_page_switching_while_collapsed(self):
        self.window.set_sidebar_collapsed(True, animate=False)
        self.assertEqual(self.window.stacked_widget.currentIndex(), 0)
        self.window.btn_playlists.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 1)
        self.window.btn_tags.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 2)
        self.window.btn_history.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 3)
        self.window.btn_play_count.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 4)
        self.window.btn_replace_file.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 5)
        self.window.btn_analytics.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 6)
        self.window.btn_stores.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 7)
        self.window.btn_info.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 8)
        self.window.btn_tracks.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 0)

    def test_open_tracks_filtered_by_store(self):
        # Start on Stores tab
        self.window.btn_stores.click()
        self.assertEqual(self.window.stacked_widget.currentIndex(), 7)

        # Trigger deep-link navigation
        with patch.object(self.window.tracks_view, "navigate_to_store_filter") as mock_nav:
            self.window.open_tracks_filtered_by_store("purchasable", "Beatport")
            self.assertEqual(self.window.stacked_widget.currentIndex(), 0)
            self.assertTrue(self.window.btn_tracks.isChecked())
            mock_nav.assert_called_once_with("purchasable", "Beatport")

    def test_main_window_open_history_session_navigation(self):
        # Nav setup has 9 tabs and index 3 is History Sessions
        self.assertEqual(len(self.window.nav_items), 9)
        self.assertEqual(self.window.nav_items[3]["title"], "History Sessions")
        self.assertEqual(self.window.btn_history.toolTip(), "History Sessions")

        with patch.object(self.window.history_view, "open_session_by_id") as mock_open:
            self.window.open_history_session("sess_123")
            self.assertEqual(self.window.stacked_widget.currentIndex(), 3)
            self.assertTrue(self.window.btn_history.isChecked())
            mock_open.assert_called_once_with("sess_123")

    def test_refresh_button_icon_and_action(self):
        from rekordbox_collection_manager.gui.assets import get_refresh_icon

        icon = get_refresh_icon()
        self.assertFalse(icon.isNull())
        self.assertIsNotNone(self.window.refresh_chip_btn)
        self.assertEqual(self.window.refresh_chip_btn.objectName(), "refreshChipBtn")
        self.assertFalse(self.window.refresh_chip_btn.icon().isNull())
        self.assertEqual(self.window.refresh_chip_btn.toolTip(), "Re-check Rekordbox running status")
        self.assertEqual(self.window.refresh_chip_btn.width(), 28)
        self.assertEqual(self.window.refresh_chip_btn.height(), 28)



class TestHistoryDetailView(unittest.TestCase):
    """Tests for the HistoryDetailView component."""

    def setUp(self):
        self.detail_view = HistoryDetailView()
        self.mock_data = {
            "history_id": "sess_101",
            "session": {
                "id": "sess_101",
                "name": "HISTORY 2026-08-14 @ Space Terrace",
                "date": "2026-08-14 18:30:00",
                "parent_id": "202608",
            },
            "tracks": [
                {
                    "track_no": 1,
                    "content_id": "c1",
                    "title": "Glue",
                    "artist": "Bicep",
                    "album": "Bicep",
                    "genre": "Breakbeat",
                    "key": "Am",
                    "bpm": 130.0,
                    "duration_sec": 269,
                    "duration_str": "4:29",
                    "play_count": 12,
                    "rating": 5,
                    "year": 2017,
                    "bitrate": 320,
                    "comment": "",
                    "folder_path": "/Music/bicep-glue.mp3",
                    "filename": "bicep-glue.mp3",
                    "played_at": "2026-08-14 18:35:00",
                },
                {
                    "track_no": 2,
                    "content_id": "c2",
                    "title": "Opal (Four Tet Remix)",
                    "artist": "Bicep",
                    "album": "Opal",
                    "genre": "Electronic",
                    "key": "Fm",
                    "bpm": 127.0,
                    "duration_sec": 494,
                    "duration_str": "8:14",
                    "play_count": 7,
                    "rating": 4,
                    "year": 2018,
                    "bitrate": 320,
                    "comment": "",
                    "folder_path": "/Music/opal.mp3",
                    "filename": "opal.mp3",
                    "played_at": "2026-08-14 18:40:00",
                },
            ],
            "stats": {
                "track_count": 2,
                "total_duration_sec": 763,
                "total_duration_str": "12m 43s",
                "bpm_min": 127.0,
                "bpm_max": 130.0,
                "bpm_avg": 128.5,
                "top_genres": [("Breakbeat", 1), ("Electronic", 1)],
                "top_keys": [("Am", 1), ("Fm", 1)],
            },
        }

    def test_detail_view_rendering(self):
        self.detail_view._on_data_loaded(self.mock_data)

        self.assertEqual(self.detail_view.session_title_label.text(), "HISTORY 2026-08-14")
        self.assertEqual(self.detail_view.location_val_label.text(), "Space Terrace")
        self.assertFalse(self.detail_view.location_chip.isHidden())
        self.assertFalse(self.detail_view.djs_chip.isHidden())
        self.assertEqual(self.detail_view.djs_container.get_djs(), [])
        self.assertEqual(self.detail_view.kpi_tracks.val_lbl.text(), "2 tracks")
        self.assertEqual(self.detail_view.kpi_runtime.val_lbl.text(), "12m 43s")
        self.assertIn("127.0", self.detail_view.kpi_bpm.val_lbl.text())
        self.assertIn("130.0", self.detail_view.kpi_bpm.val_lbl.text())
        self.assertEqual(self.detail_view.table.rowCount(), 2)
        self.assertEqual(self.detail_view.table.columnCount(), 13)
        self.assertNotIn("Plays", self.detail_view.table.config.columns)

        # Check column 1 (Title)
        self.assertEqual(self.detail_view.table.item(0, 1).text(), "Glue")
        self.assertEqual(self.detail_view.table.item(1, 1).text(), "Opal (Four Tet Remix)")

        # Check column 2 (Artist)
        self.assertEqual(self.detail_view.table.item(0, 2).text(), "Bicep")

        # Check column 4 (Key)
        self.assertEqual(self.detail_view.table.item(0, 4).text(), "Am")
        self.assertEqual(self.detail_view.table.item(1, 4).text(), "Fm")

        # Check column 7 (Bitrate, shifted from 8 since Plays column was removed)
        self.assertEqual(self.detail_view.table.item(0, 7).text(), "320 kbps")

    def test_detail_view_filtering(self):
        self.detail_view._on_data_loaded(self.mock_data)
        self.assertEqual(self.detail_view.table.rowCount(), 2)

        # Filter for "Glue"
        self.detail_view.search_input.setText("Glue")
        self.assertEqual(self.detail_view.table.rowCount(), 1)
        self.assertEqual(self.detail_view.table.item(0, 1).text(), "Glue")

        # Clear filter
        self.detail_view.search_input.setText("")
        self.assertEqual(self.detail_view.table.rowCount(), 2)

    def test_detail_view_copy_tracklist(self):
        self.detail_view._on_data_loaded(self.mock_data)

        # Call copy tracklist
        self.detail_view._on_copy_tracklist()
        clipboard = QApplication.clipboard()
        if clipboard:
            text = clipboard.text()
            self.assertIn("01. Bicep - Glue", text)
            self.assertIn("02. Bicep - Opal (Four Tet Remix)", text)

    def test_detail_view_back_button(self):
        back_called = False

        def on_back():
            nonlocal back_called
            back_called = True

        self.detail_view.back_clicked.connect(on_back)
        self.detail_view.back_btn.click()
        self.assertTrue(back_called)

    def test_detail_view_djs_chips_rendering(self):
        data = dict(self.mock_data)
        data["session"] = {
            "id": "sess_102",
            "name": "HISTORY 2026-08-14 @ Space Terrace w Carl Cox, Marco Carola",
            "date": "2026-08-14 18:30:00",
            "parent_id": "202608",
        }
        self.detail_view._on_data_loaded(data)

        self.assertFalse(self.detail_view.djs_chip.isHidden())
        self.assertEqual(len(self.detail_view.djs_chips), 2)
        chip_names = [c.name for c in self.detail_view.djs_chips]
        self.assertEqual(chip_names, ["Carl Cox", "Marco Carola"])
        self.assertEqual(self.detail_view.djs_val_label.text(), "Carl Cox, Marco Carola")

    def test_detail_view_inline_location_editing(self):
        """Test adding, editing, and clearing location in HistoryDetailView."""
        self.detail_view.history_id = "sess_101"
        self.detail_view._on_data_loaded(self.mock_data)

        # Initially location is "Space Terrace"
        self.assertEqual(self.detail_view.current_location, "Space Terrace")
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

        # Start inline edit
        self.detail_view._start_location_edit()
        self.assertFalse(self.detail_view.location_edit_widget.isHidden())
        self.assertEqual(self.detail_view.location_input.text(), "Space Terrace")

        # Change location to "Amnesia"
        self.detail_view.location_input.setText("Amnesia")
        self.detail_view._commit_location_edit()

        self.assertEqual(self.detail_view.current_location, "Amnesia")
        self.assertEqual(self.detail_view.location_val_label.text(), "Amnesia")
        self.assertFalse(self.detail_view.bottom_bar.isHidden())

        # Discard changes reverts back to original "Space Terrace"
        self.detail_view._on_discard_clicked()
        self.assertEqual(self.detail_view.current_location, "Space Terrace")
        self.assertEqual(self.detail_view.location_val_label.text(), "Space Terrace")
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

        # Clear location
        self.detail_view._clear_location()
        self.assertEqual(self.detail_view.current_location, "")
        self.assertFalse(self.detail_view.location_add_btn.isHidden())
        self.assertFalse(self.detail_view.bottom_bar.isHidden())

    def test_detail_view_djs_addition_and_removal(self):
        """Test adding and removing DJ chips directly in HistoryDetailView."""
        self.detail_view.history_id = "sess_101"
        self.detail_view._on_data_loaded(self.mock_data)

        # Initially no DJs
        self.assertEqual(self.detail_view.djs_container.get_djs(), [])
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

        # Add a DJ
        self.detail_view._on_djs_changed(["Carl Cox"])
        self.assertEqual(self.detail_view.current_artist, "Carl Cox")
        self.assertFalse(self.detail_view.bottom_bar.isHidden())

        # Add second DJ
        self.detail_view.djs_container.set_djs(["Carl Cox", "Solomun"])
        self.detail_view._on_djs_changed(["Carl Cox", "Solomun"])
        self.assertEqual(self.detail_view.current_artist, "Carl Cox, Solomun")
        self.assertEqual(len(self.detail_view.djs_chips), 2)

        # Discard reverts back to empty
        self.detail_view._on_discard_clicked()
        self.assertEqual(self.detail_view.current_artist, "")
        self.assertEqual(self.detail_view.djs_container.get_djs(), [])
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

    def test_detail_view_inline_title_editing(self):
        """Test double-click renaming of session title in HistoryDetailView."""
        self.detail_view.history_id = "sess_101"
        self.detail_view._on_data_loaded(self.mock_data)

        # Verify initial display, cursor, and tooltip
        self.assertEqual(self.detail_view.session_title_label.text(), "HISTORY 2026-08-14")
        self.assertEqual(self.detail_view.session_title_label.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(self.detail_view.session_title_label.toolTip(), "Double-click to rename session")
        self.assertTrue(self.detail_view.title_edit_widget.isHidden())

        # Double-click triggers inline editing
        self.detail_view._on_title_double_clicked(None)
        self.assertFalse(self.detail_view.title_edit_widget.isHidden())
        self.assertTrue(self.detail_view.session_title_label.isHidden())
        self.assertEqual(self.detail_view.title_input.text(), "HISTORY 2026-08-14")

        # Cancel reverts without changing
        self.detail_view._cancel_title_edit()
        self.assertTrue(self.detail_view.title_edit_widget.isHidden())
        self.assertFalse(self.detail_view.session_title_label.isHidden())
        self.assertEqual(self.detail_view.session_title_label.text(), "HISTORY 2026-08-14")
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

        # Edit and commit a new name
        self.detail_view._start_title_edit()
        self.detail_view.title_input.setText("Summer Closing Party")
        self.detail_view._commit_title_edit()

        self.assertTrue(self.detail_view.title_edit_widget.isHidden())
        self.assertFalse(self.detail_view.session_title_label.isHidden())
        self.assertEqual(self.detail_view.base_name, "Summer Closing Party")
        self.assertEqual(self.detail_view.session_title_label.text(), "Summer Closing Party")
        self.assertFalse(self.detail_view.bottom_bar.isHidden())
        self.assertIn("Summer Closing Party", self.detail_view.staged_status_label.text())

        # Discard changes reverts back to original
        self.detail_view._on_discard_clicked()
        self.assertEqual(self.detail_view.base_name, "HISTORY 2026-08-14")
        self.assertEqual(self.detail_view.session_title_label.text(), "HISTORY 2026-08-14")
        self.assertTrue(self.detail_view.bottom_bar.isHidden())

        # Empty name submission does not overwrite
        self.detail_view._start_title_edit()
        self.detail_view.title_input.setText("   ")
        self.detail_view._commit_title_edit()
        self.assertEqual(self.detail_view.base_name, "HISTORY 2026-08-14")
        self.assertEqual(self.detail_view.session_title_label.text(), "HISTORY 2026-08-14")

        # When session is deleted, double-click does not activate edit mode
        self.detail_view.is_deleted = True
        self.detail_view._render_title()
        self.assertEqual(self.detail_view.session_title_label.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.assertEqual(self.detail_view.session_title_label.toolTip(), "")
        self.detail_view._on_title_double_clicked(None)
        self.assertTrue(self.detail_view.title_edit_widget.isHidden())


class TestHistoryViewDetailIntegration(unittest.TestCase):
    """Tests for HistoryView table actions and detail view integration."""

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdHistory (
                    ID VARCHAR(255) PRIMARY KEY,
                    Seq INTEGER,
                    Name VARCHAR(255),
                    Attribute INTEGER,
                    ParentID VARCHAR(255),
                    DateCreated VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdHistory VALUES 
                    ('h1', 1, 'HISTORY 2026-08-10', 0, '202608', '2026-08-10 12:00:00', 0),
                    ('h2', 2, 'HISTORY 2026-08-20', 0, '202608', '2026-08-20 12:00:00', 0);
            """)

        self.records = [
            {"id": "h1", "name": "HISTORY 2026-08-10", "date": "2026-08-10 12:00:00", "parent_id": "202608", "table": "djmdHistory"},
            {"id": "h2", "name": "HISTORY 2026-08-20", "date": "2026-08-20 12:00:00", "parent_id": "202608", "table": "djmdHistory"},
        ]
        self.history_view = HistoryView()
        self.patcher = patch.object(self.history_view.detail_view, "load_session")
        self.patcher.start()
        self.history_view.set_data(self.engine, self.records)

    def tearDown(self):
        self.patcher.stop()

    def test_table_has_seven_columns_including_location_and_played_with(self):
        self.assertEqual(self.history_view.table.columnCount(), 7)
        self.assertEqual(self.history_view.table.horizontalHeaderItem(2).text(), "Session Name")
        self.assertEqual(self.history_view.table.horizontalHeaderItem(3).text(), "Location")
        self.assertEqual(self.history_view.table.horizontalHeaderItem(4).text(), "Played With")
        self.assertEqual(self.history_view.table.horizontalHeaderItem(6).text(), "Actions")
        self.assertEqual(self.history_view.table.rowCount(), 2)

    def test_open_session_detail_and_back(self):
        # Initial page is 0 (Sessions list)
        self.assertEqual(self.history_view.stack.currentIndex(), 0)

        # Open detail for h1
        self.history_view._open_session_detail("h1")
        self.assertEqual(self.history_view.stack.currentIndex(), 1)
        self.assertEqual(self.history_view.current_detail_id, "h1")

        # Go back to sessions
        self.history_view._on_back_from_detail()
        self.assertEqual(self.history_view.stack.currentIndex(), 0)
        self.assertIsNone(self.history_view.current_detail_id)

    def test_double_click_row_opens_detail(self):
        # Double clicking column 0 (Status) should open detail view
        self.assertEqual(self.history_view.stack.currentIndex(), 0)
        self.history_view._on_cell_double_clicked(0, 0)
        self.assertEqual(self.history_view.stack.currentIndex(), 1)
        self.assertEqual(self.history_view.current_detail_id, "h1")

    def test_prev_next_session_navigation(self):
        self.history_view._open_session_detail("h1")
        self.assertEqual(self.history_view.current_detail_id, "h1")

        # Next session
        self.history_view._on_next_session()
        self.assertEqual(self.history_view.current_detail_id, "h2")

        # Prev session
        self.history_view._on_prev_session()
        self.assertEqual(self.history_view.current_detail_id, "h1")

    def test_history_view_chips_displayed_and_staged(self):
        records = [
            {
                "id": "h_test",
                "name": "HISTORY 2026-08-10 @ Fabric w Carl Cox, Marco Carola",
                "date": "2026-08-10 12:00:00",
                "parent_id": "202608",
                "table": "djmdHistory",
            },
        ]
        self.history_view.set_data(self.engine, records)
        self.assertEqual(self.history_view.table.rowCount(), 1)

        container = self.history_view.table.cellWidget(0, 4)
        self.assertIsInstance(container, DJChipsContainer)
        self.assertEqual(container.get_djs(), ["Carl Cox", "Marco Carola"])
        self.assertEqual(len(container.chips), 2)

        # Remove "Carl Cox" chip
        container._on_chip_delete("Carl Cox")
        self.assertEqual(container.get_djs(), ["Marco Carola"])
        self.assertIn("h_test", self.history_view.staged_edits)
        self.assertEqual(
            self.history_view.staged_edits["h_test"]["name"],
            "HISTORY 2026-08-10 @ Fabric w Marco Carola",
        )
        self.assertTrue(self.history_view.save_btn.isEnabled())

        # Add new custom DJ "Seth Troxler"
        container.input_edit.setText("Seth Troxler")
        container._on_input_return_pressed()
        self.assertEqual(container.get_djs(), ["Marco Carola", "Seth Troxler"])
        self.assertEqual(
            self.history_view.staged_edits["h_test"]["name"],
            "HISTORY 2026-08-10 @ Fabric w Marco Carola, Seth Troxler",
        )
        self.assertIn("Seth Troxler", self.history_view.all_available_djs)

    def test_dj_chips_container_custom_and_autocomplete(self):
        container = DJChipsContainer()
        container.set_available_djs(["Carl Cox", "Marco Carola"])
        container.set_djs(["Carl Cox"])
        self.assertEqual(container.get_djs(), ["Carl Cox"])

        # Autocomplete candidates exclude "Carl Cox"
        container.show_add_input()
        candidates = container.completer_model.stringList()
        self.assertIn("Marco Carola", candidates)
        self.assertNotIn("Carl Cox", candidates)

        # Type custom DJ
        container.input_edit.setText("The Martinez Brothers")
        container._on_input_return_pressed()
        self.assertEqual(container.get_djs(), ["Carl Cox", "The Martinez Brothers"])
        self.assertEqual(container.chips[1].scheme_name, "amber")

    def test_dj_completer_popup_width(self):
        container = DJChipsContainer()
        self.assertGreaterEqual(container.completer.popup().minimumWidth(), 240)

        # When set with a long DJ candidate, popup minimum width expands dynamically
        long_dj = "Genesis Breyer P-Orridge & The Master Musicians of Jajouka"
        container.set_available_djs(["Gene", long_dj])
        container.show_add_input()
        self.assertGreater(container.completer.popup().minimumWidth(), 240)

        # Typing a short prefix like "gen" does not collapse input sizeHint below placeholder
        container.input_edit.setText("gen")
        self.assertGreaterEqual(container.input_edit.sizeHint().width(), 80)

    def test_location_pool_and_case_normalization(self):
        records = [
            {
                "id": "h_loc1",
                "name": "HISTORY 2026-08-10 @ Fabric w Carl Cox",
                "date": "2026-08-10 12:00:00",
                "parent_id": "202608",
                "table": "djmdHistory",
            },
            {
                "id": "h_loc2",
                "name": "HISTORY 2026-08-15 @ Amnesia Ibiza",
                "date": "2026-08-15 12:00:00",
                "parent_id": "202608",
                "table": "djmdHistory",
            },
        ]
        self.history_view.set_data(self.engine, records)
        self.assertEqual(
            self.history_view.get_all_available_locations(),
            ["Amnesia Ibiza", "Fabric"],
        )
        self.assertIn("Fabric", self.history_view.all_available_locations)
        self.assertIn("Amnesia Ibiza", self.history_view.all_available_locations)

        # Delegate is installed on column 3
        delegate = self.history_view.table.itemDelegateForColumn(3)
        self.assertIsInstance(delegate, LocationDelegate)

        # Show view and open editor via table.edit
        self.history_view.show()
        self.history_view.table.edit(self.history_view.table.model().index(0, 3))
        app.processEvents()

        editor = next(
            (c for c in self.history_view.table.findChildren(LocationLineEdit) if c.isVisible()),
            None,
        )
        self.assertIsNotNone(editor)
        self.assertIsNotNone(editor.completer())
        candidates = editor.completer().model().stringList()
        self.assertEqual(candidates, ["Amnesia Ibiza", "Fabric"])

        # Test completer activation on editor commits location
        editor.completer().activated.emit("Amnesia Ibiza")
        app.processEvents()
        self.assertEqual(self.history_view.table.item(0, 3).text(), "Amnesia Ibiza")
        self.assertIn("h_loc1", self.history_view.staged_edits)
        self.assertEqual(
            self.history_view.staged_edits["h_loc1"]["name"],
            "HISTORY 2026-08-10 @ Amnesia Ibiza w Carl Cox",
        )

    def test_location_custom_entry_and_registration(self):
        records = [
            {
                "id": "h_loc1",
                "name": "HISTORY 2026-08-10 @ Fabric",
                "date": "2026-08-10 12:00:00",
                "parent_id": "202608",
                "table": "djmdHistory",
            },
        ]
        self.history_view.set_data(self.engine, records)
        delegate = self.history_view.table.itemDelegateForColumn(3)

        editor = delegate.createEditor(
            self.history_view.table,
            None,
            self.history_view.table.model().index(0, 3),
        )
        # Type custom new location and setModelData
        editor.setText("Printworks London")
        delegate.setModelData(
            editor,
            self.history_view.table.model(),
            self.history_view.table.model().index(0, 3),
        )
        self.assertEqual(self.history_view.table.item(0, 3).text(), "Printworks London")
        self.assertIn("Printworks London", self.history_view.all_available_locations)
        self.assertIn("Printworks London", self.history_view.get_all_available_locations())
        self.assertEqual(
            self.history_view.staged_edits["h_loc1"]["name"],
            "HISTORY 2026-08-10 @ Printworks London",
        )

        # Test case normalization: typing lowercase "fabric" normalizes to existing "Fabric"
        editor.setText("fabric")
        delegate.setModelData(
            editor,
            self.history_view.table.model(),
            self.history_view.table.model().index(0, 3),
        )
        self.assertEqual(self.history_view.table.item(0, 3).text(), "Fabric")

        # Discarding changes rebuilds location pool back to original records
        self.history_view.staged_edits["dummy"] = {"name": "HISTORY @ BrandNewLoc"}
        self.history_view._rebuild_all_available_locations()
        self.assertIn("BrandNewLoc", self.history_view.all_available_locations)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.history_view._on_discard_changes()
        self.assertNotIn("BrandNewLoc", self.history_view.all_available_locations)

    def test_detail_view_metadata_updates_stage_in_history_view(self):
        """Test that edits made in HistoryDetailView stage and synchronize with HistoryView."""
        self.history_view._open_session_detail("h1")
        self.assertEqual(self.history_view.current_detail_id, "h1")
        # In this test suite setUp, load_session was mocked with patcher, so set history_id manually
        self.history_view.detail_view.history_id = "h1"
        self.history_view.detail_view.original_location = ""
        self.history_view.detail_view.original_artist = ""
        self.assertFalse(self.history_view.detail_view.location_chip.isHidden())
        self.assertFalse(self.history_view.detail_view.djs_chip.isHidden())

        # Initially h1 is not staged
        self.assertNotIn("h1", self.history_view.staged_edits)

        # In detail view, set location to "DC10" and DJ to "Seth Troxler"
        self.history_view.detail_view.location_input.setText("DC10")
        self.history_view.detail_view._commit_location_edit()
        self.history_view.detail_view._on_djs_changed(["Seth Troxler"])

        # Staged edits should be updated in HistoryView
        self.assertIn("h1", self.history_view.staged_edits)
        self.assertEqual(
            self.history_view.staged_edits["h1"]["name"],
            "HISTORY 2026-08-10 @ DC10 w Seth Troxler",
        )

        # Table row for h1 should be updated and marked as Staged
        self.assertEqual(self.history_view.table.item(0, 3).text(), "DC10")
        self.assertEqual(self.history_view.table.item(0, 4).text(), "Seth Troxler")
        self.assertEqual(self.history_view.table.item(0, 0).text(), "● Staged")

        # In detail view, also rename session base name
        self.history_view.detail_view._start_title_edit()
        self.history_view.detail_view.title_input.setText("Opening Festival Set")
        self.history_view.detail_view._commit_title_edit()

        # Staged edits should be updated in HistoryView with new base name
        self.assertIn("h1", self.history_view.staged_edits)
        self.assertEqual(
            self.history_view.staged_edits["h1"]["name"],
            "Opening Festival Set @ DC10 w Seth Troxler",
        )
        self.assertEqual(self.history_view.table.item(0, 2).text(), "Opening Festival Set")

        # Discard from detail view
        self.history_view.detail_view._on_discard_clicked()
        self.assertNotIn("h1", self.history_view.staged_edits)
        self.assertEqual(self.history_view.table.item(0, 0).text(), "Clean")
        self.assertEqual(self.history_view.table.item(0, 2).text(), "HISTORY 2026-08-10")


class TestTracksView(unittest.TestCase):
    """Unit tests for the TracksView component."""

    def setUp(self):
        self.view = TracksView()
        self.mock_records = [
            {
                "id": "1",
                "content_id": "1",
                "title": "Titanium",
                "artist": "David Guetta",
                "album": "Nothing But the Beat",
                "genre": "Dance",
                "key": "8A",
                "bpm": 126.0,
                "duration_sec": 245,
                "duration_str": "4:05",
                "play_count": 5,
                "rating": 5,
                "year": 2011,
                "bitrate": 320,
                "file_type": "MP3",
                "tags": ["Electro", "Club"],
                "playlists": ["Mainstage - BP", "Festival"],
                "folder_name": "Music",
                "folder_dir": "/Music",
                "file_name": "Titanium.mp3",
                "file_path": "/Music/Titanium.mp3",
                "folder_path": "/Music/Titanium.mp3",
                "filename": "Titanium.mp3",
                "location_display": "Music/Titanium.mp3",
            },
            {
                "id": "2",
                "content_id": "2",
                "title": "One More Time",
                "artist": "Daft Punk",
                "album": "Discovery",
                "genre": "French House",
                "key": "11B",
                "bpm": 123.0,
                "duration_sec": 320,
                "duration_str": "5:20",
                "play_count": 0,
                "rating": 4,
                "year": 2001,
                "bitrate": 320,
                "file_type": "AIFF",
                "tags": ["French Touch"],
                "playlists": [],
                "folder_name": "Music",
                "folder_dir": "/Music",
                "file_name": "OneMoreTime.aiff",
                "file_path": "/Music/OneMoreTime.aiff",
                "comment": "",
                "folder_path": "/Music/OneMoreTime.aiff",
                "filename": "OneMoreTime.aiff",
                "location_display": "Music/OneMoreTime.aiff",
            },
        ]

    def tearDown(self):
        self.view.cleanup()
        self.view.close()

    def test_tracks_view_initial_ui(self):
        self.assertEqual(self.view.tracks_header_label.text(), "TRACKS")
        self.assertEqual(self.view.table.columnCount(), 15)
        expected_headers = [
            "#",
            "Title",
            "Artist",
            "Key",
            "BPM",
            "Time",
            "Plays",
            "Bitrate",
            "Type",
            "Purchased At",
            "Buy At",
            "Tags",
            "Playlists",
            "Folder",
            "File Name",
        ]
        for idx, text in enumerate(expected_headers):
            self.assertEqual(self.view.table.horizontalHeaderItem(idx).text(), text)

        self.assertIsNotNone(self.view.table.itemDelegateForColumn(8))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(9))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(10))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(11))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(12))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(13))
        self.assertIsNotNone(self.view.table.itemDelegateForColumn(14))

        self.assertEqual(self.view.filter_combo.count(), 3)
        self.assertEqual(self.view.filter_combo.itemText(0), "All Tracks")
        self.assertEqual(self.view.filter_combo.itemText(1), "Played Tracks (> 0)")
        self.assertEqual(self.view.filter_combo.itemText(2), "Unplayed (0)")
        # Under 2500 tracks, limit_combo is hidden and defaults to All Tracks
        self.assertTrue(self.view.limit_combo.isHidden())
        self.assertEqual(self.view.limit_combo.currentText(), "All Tracks")

    def test_tracks_view_dynamic_limit_logic(self):
        # 1. Less than or equal to 2500 tracks -> Hidden, 'All Tracks'
        self.view.update_limit_options(1500)
        self.assertTrue(self.view.limit_combo.isHidden())
        self.assertEqual(self.view.limit_combo.count(), 1)
        self.assertEqual(self.view.limit_combo.itemText(0), "All Tracks")

        # 2. Between 2501 and 5000 tracks -> Shown, ['Limit: 2500', 'All Tracks'], default 2500
        self.view.update_limit_options(4000)
        self.assertFalse(self.view.limit_combo.isHidden())
        self.assertEqual(self.view.limit_combo.count(), 2)
        self.assertEqual(self.view.limit_combo.itemText(0), "Limit: 2500")
        self.assertEqual(self.view.limit_combo.itemText(1), "All Tracks")
        self.assertEqual(self.view.limit_combo.currentIndex(), 0)

        # 3. Between 5001 and 7500 tracks -> Shown, ['Limit: 2500', 'Limit: 5000', 'All Tracks']
        self.view.update_limit_options(6000)
        self.assertFalse(self.view.limit_combo.isHidden())
        self.assertEqual(self.view.limit_combo.count(), 3)
        self.assertEqual(self.view.limit_combo.itemText(0), "Limit: 2500")
        self.assertEqual(self.view.limit_combo.itemText(1), "Limit: 5000")
        self.assertEqual(self.view.limit_combo.itemText(2), "All Tracks")
        self.assertEqual(self.view.limit_combo.currentIndex(), 0)

        # 4. Over 10000 tracks
        self.view.update_limit_options(11000)
        self.assertFalse(self.view.limit_combo.isHidden())
        self.assertEqual(self.view.limit_combo.count(), 5)
        self.assertEqual(self.view.limit_combo.itemText(0), "Limit: 2500")
        self.assertEqual(self.view.limit_combo.itemText(1), "Limit: 5000")
        self.assertEqual(self.view.limit_combo.itemText(2), "Limit: 7500")
        self.assertEqual(self.view.limit_combo.itemText(3), "Limit: 10000")
        self.assertEqual(self.view.limit_combo.itemText(4), "All Tracks")
        self.assertEqual(self.view.limit_combo.currentIndex(), 0)

    def test_tracks_view_population_and_read_only(self):
        self.view.records = list(self.mock_records)
        self.view._populate_table()

        self.assertEqual(self.view.table.rowCount(), 2)

        # Check Row 0
        self.assertEqual(self.view.table.item(0, 0).text(), "1")
        self.assertEqual(self.view.table.item(0, 1).text(), "Titanium")
        self.assertEqual(self.view.table.item(0, 2).text(), "David Guetta")
        self.assertEqual(self.view.table.item(0, 3).text(), "8A")
        self.assertEqual(self.view.table.item(0, 4).text(), "126.0")
        self.assertEqual(self.view.table.item(0, 5).text(), "4:05")
        self.assertEqual(self.view.table.item(0, 6).text(), "5")
        self.assertEqual(self.view.table.item(0, 7).text(), "320 kbps")
        self.assertEqual(self.view.table.item(0, 8).text(), "MP3")
        self.assertEqual(self.view.table.item(0, 9).text(), "—")
        self.assertEqual(self.view.table.item(0, 10).text(), "—")
        self.assertEqual(self.view.table.item(0, 11).text(), "Electro, Club")
        self.assertEqual(self.view.table.item(0, 11).data(Qt.ItemDataRole.UserRole), ["Electro", "Club"])
        self.assertEqual(self.view.table.item(0, 12).text(), "Mainstage - BP, Festival")
        self.assertEqual(self.view.table.item(0, 12).data(Qt.ItemDataRole.UserRole), ["Mainstage - BP", "Festival"])
        self.assertEqual(self.view.table.item(0, 13).text(), "Music")
        self.assertEqual(self.view.table.item(0, 13).data(Qt.ItemDataRole.UserRole), "/Music")
        self.assertEqual(self.view.table.item(0, 14).text(), "Titanium.mp3")
        self.assertEqual(self.view.table.item(0, 14).data(Qt.ItemDataRole.UserRole), "/Music/Titanium.mp3")

        # Verify all items in Row 0 are read-only (not editable)
        for col in range(15):
            item = self.view.table.item(0, col)
            self.assertIsNotNone(item)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)

        # Check Row 1
        self.assertEqual(self.view.table.item(1, 0).text(), "2")
        self.assertEqual(self.view.table.item(1, 1).text(), "One More Time")
        self.assertEqual(self.view.table.item(1, 3).text(), "11B")
        self.assertEqual(self.view.table.item(1, 4).text(), "123.0")
        self.assertEqual(self.view.table.item(1, 6).text(), "0")
        self.assertEqual(self.view.table.item(1, 8).text(), "AIFF")
        self.assertEqual(self.view.table.item(1, 9).text(), "—")
        self.assertEqual(self.view.table.item(1, 10).text(), "—")
        self.assertEqual(self.view.table.item(1, 11).text(), "French Touch")
        self.assertEqual(self.view.table.item(1, 12).text(), "—")
        self.assertEqual(self.view.table.item(1, 13).text(), "Music")
        self.assertEqual(self.view.table.item(1, 14).text(), "OneMoreTime.aiff")

    def test_tracks_view_search_success_updates_header_and_table(self):
        self.view._on_search_success("test", self.mock_records)

        self.assertEqual(self.view.tracks_header_label.text(), "TRACKS (2)")
        self.assertEqual(self.view.table.rowCount(), 2)
        self.assertIn("Showing 2 tracks matching 'test'", self.view.status_label.text())

    def test_tracks_view_copy_tracklist(self):
        self.view.records = list(self.mock_records)
        self.view._on_copy_tracklist()

        clipboard = QApplication.clipboard()
        self.assertIsNotNone(clipboard)
        text = clipboard.text()
        self.assertIn("01. David Guetta - Titanium", text)
        self.assertIn("02. Daft Punk - One More Time", text)

    def test_tracks_view_folder_open_and_file_reveal_handlers(self):
        with patch("rekordbox_collection_manager.gui.tracks_view.open_in_folder", return_value=True) as mock_open:
            self.view._on_open_folder("/Music")
            mock_open.assert_called_once_with("/Music")
            self.assertIn("Opened folder", self.view.status_label.text())

        with patch("rekordbox_collection_manager.gui.tracks_view.reveal_in_file_manager", return_value=True) as mock_reveal:
            self.view._on_reveal_file("/Music/Titanium.mp3")
            mock_reveal.assert_called_once_with("/Music/Titanium.mp3")
            self.assertIn("Revealed in Finder", self.view.status_label.text())

    def test_tracks_view_format_multi_select_filter(self):
        self.view.format_filter_widget.set_items(["AIFF", "MP3", "WAV"])
        self.assertFalse(self.view.format_filter_widget.is_active())
        self.assertEqual(self.view.format_filter_widget.button.text(), "🎵 Format: All ▾")

        # Select AIFF
        self.view.format_filter_widget.set_selected(["AIFF"])
        self.assertTrue(self.view.format_filter_widget.is_active())
        self.assertEqual(self.view.format_filter_widget.get_selected(), ["AIFF"])
        self.assertEqual(self.view.format_filter_widget.button.text(), "🎵 Format: AIFF ▾")

        # Multi-select AIFF and MP3
        self.view.format_filter_widget.set_selected(["AIFF", "MP3"])
        self.assertTrue(self.view.format_filter_widget.is_active())
        self.assertEqual(self.view.format_filter_widget.get_selected(), ["AIFF", "MP3"])
        self.assertEqual(self.view.format_filter_widget.button.text(), "🎵 Format (2) ▾")

        # Reset filters clears format selection
        self.view._on_reset_filters()
        self.assertFalse(self.view.format_filter_widget.is_active())
        self.assertEqual(self.view.format_filter_widget.get_selected(), [])
        self.assertEqual(self.view.format_filter_widget.button.text(), "🎵 Format: All ▾")

    def test_tracks_view_format_filter_dynamically_populated_from_db(self):
        # Create an in-memory DB with only AIFF and MP3 tracks (no FLAC, WAV, OGG, etc.)
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    FileType INTEGER,
                    FileNameL VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdContent (ID, Title, FileType, FileNameL, rb_local_deleted)
                VALUES 
                    ('1', 'Track 1', 1, 'track1.mp3', 0),
                    ('2', 'Track 2', 12, 'track2.aiff', 0);
            """)

        self.view.engine = engine
        self.view.populate_filter_options()

        # Check that ONLY formats from DB are available in the popup
        available_formats = self.view.format_filter_widget.popup._all_items
        self.assertEqual(available_formats, ["AIFF", "MP3"])
        # Ensure generic/prefixed formats not in DB (FLAC, WAV, OGG, ALAC, AAC, etc.) are NOT present
        for unpresent_fmt in ["FLAC", "WAV", "OGG", "ALAC", "AAC", "M4A"]:
            self.assertNotIn(unpresent_fmt, available_formats)

    def test_tracks_view_key_filter_dynamically_populated_from_db(self):
        # Create an in-memory DB with keys in djmdKey, but only a subset used in djmdContent
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdKey (
                    ID VARCHAR(255) PRIMARY KEY,
                    ScaleName VARCHAR(255)
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdKey (ID, ScaleName)
                VALUES ('k1', '8A'), ('k2', '11B'), ('k3', '4A');
            """)
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    KeyID VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdContent (ID, Title, KeyID, rb_local_deleted)
                VALUES 
                    ('1', 'Track 1', 'k1', 0),
                    ('2', 'Track 2', 'k2', 0);
            """)

        self.view.engine = engine
        self.view.populate_filter_options()

        # Check that ONLY keys from active tracks in DB are available in the popup
        available_keys = self.view.key_filter_widget.popup._all_items
        self.assertEqual(available_keys, ["11B", "8A"])
        # Ensure generic/unused keys from djmdKey (e.g. 4A) are NOT present
        self.assertNotIn("4A", available_keys)
        # Ensure no "Key: " prefix exists on items
        for k in available_keys:
            self.assertFalse(k.startswith("Key: "))

        # Test multi-selection
        self.view.key_filter_widget.set_selected(["8A", "11B"])
        self.assertTrue(self.view.key_filter_widget.is_active())
        self.assertEqual(set(self.view.key_filter_widget.get_selected()), {"8A", "11B"})
        self.assertEqual(self.view.key_filter_widget.button.text(), "🎹 Key (2) ▾")

        # Reset clears key filter
        self.view._on_reset_filters()
        self.assertFalse(self.view.key_filter_widget.is_active())
        self.assertEqual(self.view.key_filter_widget.get_selected(), [])
        self.assertEqual(self.view.key_filter_widget.button.text(), "🎹 Key: All ▾")

    def test_tracks_view_not_filter_active_badge_and_reset(self):
        self.view.show()
        # 1. Initially no active filters
        self.assertFalse(self.view.playlist_filter_widget.is_active())
        self.assertFalse(self.view.tag_filter_widget.is_active())
        self.assertFalse(self.view.btn_reset_filters.isVisible())
        self.assertEqual(self.view.active_filters_badge.text(), "")

        # 2. Select Playlist in NOT mode
        self.view.playlist_filter_widget.set_selected(["Mainstage - BP"], match_mode="none")
        self.view._update_all_filter_styles()
        self.assertTrue(self.view.playlist_filter_widget.is_active())
        self.assertEqual(self.view.playlist_filter_widget.get_match_mode(), "none")
        self.assertEqual(self.view.playlist_filter_widget.button.text(), "📁 Playlists: NOT Mainstage - BP ▾")
        self.assertEqual(self.view.active_filters_badge.text(), "1 active")
        self.assertTrue(self.view.btn_reset_filters.isVisible())

        # 3. Also select Tag in NOT mode
        self.view.tag_filter_widget.set_selected(["Club", "Electro"], match_mode="none")
        self.view._update_all_filter_styles()
        self.assertTrue(self.view.tag_filter_widget.is_active())
        self.assertEqual(self.view.tag_filter_widget.get_match_mode(), "none")
        self.assertEqual(self.view.tag_filter_widget.button.text(), "🏷️ Tags (2 [NOT]) ▾")
        self.assertEqual(self.view.active_filters_badge.text(), "2 active")

        # 4. Reset filters
        self.view._on_reset_filters()
        self.assertFalse(self.view.playlist_filter_widget.is_active())
        self.assertEqual(self.view.playlist_filter_widget.get_match_mode(), "any")
        self.assertEqual(self.view.playlist_filter_widget.button.text(), "📁 Playlists: All ▾")
        self.assertFalse(self.view.tag_filter_widget.is_active())
        self.assertEqual(self.view.tag_filter_widget.get_match_mode(), "any")
        self.assertEqual(self.view.tag_filter_widget.button.text(), "🏷️ Tags: All ▾")
        self.assertEqual(self.view.active_filters_badge.text(), "")
        self.assertFalse(self.view.btn_reset_filters.isVisible())

    def test_tracks_view_execute_search_passes_not_match_modes(self):
        engine = create_engine("sqlite:///:memory:")
        self.view.engine = engine

        self.view.playlist_filter_widget.set_selected(["Festival"], match_mode="none")
        self.view.tag_filter_widget.set_selected(["Electro", "Club"], match_mode="none")

        self.view._execute_search()
        self.assertIsNotNone(self.view.active_search_worker)
        self.assertEqual(self.view.active_search_worker.playlist_filter, ["Festival"])
        self.assertEqual(self.view.active_search_worker.playlist_match_mode, "none")
        self.assertEqual(self.view.active_search_worker.tag_filter, ["Club", "Electro"])
        self.assertEqual(self.view.active_search_worker.tag_match_mode, "none")




class TestMainWindowDbBadge(unittest.TestCase):
    def setUp(self):
        from rekordbox_collection_manager.gui.main_window import MainWindow

        with patch.object(MainWindow, "load_database"), patch.object(MainWindow, "_check_rekordbox_status"):
            self.window = MainWindow(initial_db_path=None)

    def tearDown(self):
        self.window.safety_timer.stop()
        self.window.close()

    def test_db_badge_initialization(self):
        self.assertIsNotNone(self.window.db_badge)
        self.assertEqual(self.window.db_badge.objectName(), "dbBadge")
        self.assertEqual(self.window.db_badge.height(), 28)
        self.assertEqual(self.window.db_badge.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.assertIsNotNone(self.window.db_icon_label.pixmap())
        self.assertIn("Resolving", self.window.db_label.text())

    def test_db_badge_loaded_state(self):
        engine = create_engine("sqlite:///:memory:")
        with patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window, "trigger_sync"):
            self.window._on_db_loaded(
                engine=engine,
                path="/path/to/rekordbox/master.db",
                history_records=[],
                total_tracks=0,
            )
        self.assertIn("master.db", self.window.db_label.text())
        self.assertIn("rekordbox/", self.window.db_label.text())
        self.assertIn("/path/to/rekordbox/master.db", self.window.db_badge.toolTip())

    def test_db_badge_error_state(self):
        with patch.object(QMessageBox, "critical"):
            self.window._on_db_error("Connection failed")
        self.assertIn("DB Error", self.window.db_label.text())
        self.assertIn("Connection failed", self.window.db_badge.toolTip())

    def test_browse_db_rejects_export_library_preserves_active_db(self):
        from PySide6.QtWidgets import QFileDialog

        active_engine = create_engine("sqlite:///:memory:")
        active_path = "/path/to/rekordbox/master.db"
        with patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window, "trigger_sync"):
            self.window._on_db_loaded(
                engine=active_engine,
                path=active_path,
                history_records=[],
                total_tracks=12,
            )

        with patch.object(
            QFileDialog,
            "getOpenFileName",
            return_value=("/Volumes/USB/PIONEER/rekordbox/exportLibrary.db", ""),
        ), \
             patch.object(QMessageBox, "warning") as mock_warn, \
             patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker") as mock_worker:
            self.window._on_browse_db()

        mock_warn.assert_called_once()
        self.assertIn("master.db", mock_warn.call_args[0][2])
        mock_worker.assert_not_called()
        self.assertIs(self.window.engine, active_engine)
        self.assertEqual(self.window.db_path, active_path)
        self.assertIn("master.db", self.window.db_label.text())

    def test_db_error_preserves_active_master_db_on_failed_switch(self):
        active_engine = create_engine("sqlite:///:memory:")
        active_path = "/path/to/rekordbox/master.db"
        with patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window, "trigger_sync"):
            self.window._on_db_loaded(
                engine=active_engine,
                path=active_path,
                history_records=[],
                total_tracks=5,
            )

        with patch.object(QMessageBox, "warning") as mock_warn:
            self.window._on_db_error("Unsupported OneLibrary / exportLibrary.db schema")

        mock_warn.assert_called_once()
        self.assertIs(self.window.engine, active_engine)
        self.assertEqual(self.window.db_path, active_path)
        self.assertIn("master.db", self.window.db_label.text())
        self.assertNotIn("DB Error", self.window.db_label.text())

    def test_restore_dialog_rejects_export_library_folder(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        from rekordbox_collection_manager.gui.restore_dialog import RestoreDialog

        with tempfile.TemporaryDirectory() as tmp_dir:
            export_dir = Path(tmp_dir) / "usb_backup"
            export_dir.mkdir(parents=True)
            (export_dir / "exportLibrary.db").write_text("USB_DB")

            with patch("rekordbox_collection_manager.gui.restore_dialog.list_backups", return_value=[]), \
                 patch("rekordbox_collection_manager.gui.restore_dialog.is_rekordbox_running", return_value=False):
                dlg = RestoreDialog()
                try:
                    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(export_dir)), \
                         patch.object(QMessageBox, "warning") as mock_warn:
                        dlg._on_browse_custom_backup()

                    mock_warn.assert_called_once()
                    self.assertEqual(mock_warn.call_args[0][1], "Unsupported Database")
                    self.assertEqual(dlg.available_backups, [])
                finally:
                    dlg.close()

    def test_startup_export_library_does_not_retain_db_path(self):
        from rekordbox_collection_manager.gui.main_window import MainWindow

        with patch.object(MainWindow, "_check_rekordbox_status"), \
             patch.object(QMessageBox, "warning") as mock_warn:
            win = MainWindow(initial_db_path="/Volumes/USB/PIONEER/rekordbox/exportLibrary.db")
            try:
                mock_warn.assert_called_once()
                self.assertIsNone(win.db_path)
                self.assertIsNone(win.engine)
            finally:
                win.safety_timer.stop()
                win.close()

    def test_apply_db_badge_escapes_html_special_chars(self):
        self.window._apply_db_badge("/tmp/DJ <2026> & Sets/master.db")
        label_html = self.window.db_label.text()
        self.assertIn("DJ &lt;2026&gt; &amp; Sets/", label_html)
        self.assertNotIn("<2026>", label_html)

    def test_database_pixmap_and_icon_generators(self):
        from rekordbox_collection_manager.gui.assets import get_database_icon, get_database_pixmap

        pix = get_database_pixmap("#00a2ff", 14)
        self.assertFalse(pix.isNull())
        icon = get_database_icon("#00a2ff")
        self.assertFalse(icon.isNull())

    def _make_fake_loader_cls(self):
        from PySide6.QtCore import QObject, Signal

        created = []

        class _FakeLoader(QObject):
            success = Signal(object, str, list, int)
            error = Signal(str)
            finished = Signal()

            def __init__(self, db_path=None, parent=None):
                super().__init__(parent)
                self.db_path = db_path
                self.running = False
                created.append(self)

            def isRunning(self):
                return self.running

            def start(self):
                self.running = True

            def requestInterruption(self):
                pass

            def quit(self):
                pass

            def wait(self, ms=0):
                self.running = False
                self.finished.emit()
                return True

        return _FakeLoader, created

    def test_browse_db_aborts_when_unsaved_changes_cancelled(self):
        from PySide6.QtWidgets import QFileDialog

        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("/path/to/other/master.db", "")), \
             patch.object(curr_widget, "confirm_unsaved_changes", return_value=False) as mock_confirm, \
             patch.object(self.window, "load_database") as mock_load:
            self.window._on_browse_db()

        mock_confirm.assert_called_once()
        mock_load.assert_not_called()

    def test_browse_db_proceeds_when_unsaved_changes_confirmed(self):
        from PySide6.QtWidgets import QFileDialog

        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("/path/to/other/master.db", "")), \
             patch.object(curr_widget, "confirm_unsaved_changes", return_value=True) as mock_confirm, \
             patch.object(self.window, "load_database") as mock_load:
            self.window._on_browse_db()

        mock_confirm.assert_called_once()
        mock_load.assert_called_once_with("/path/to/other/master.db")

    def test_browse_db_proceeds_on_view_without_confirm_unsaved_changes(self):
        from PySide6.QtWidgets import QFileDialog

        # Switch to Collection Info tab (index 8), which has no confirm_unsaved_changes method
        self.window.stacked_widget.setCurrentIndex(8)
        curr_widget = self.window.stacked_widget.currentWidget()
        self.assertFalse(hasattr(curr_widget, "confirm_unsaved_changes"))

        with patch.object(QFileDialog, "getOpenFileName", return_value=("/path/to/other/master.db", "")), \
             patch.object(self.window, "load_database") as mock_load:
            self.window._on_browse_db()

        mock_load.assert_called_once_with("/path/to/other/master.db")

    def test_browse_db_cancel_file_dialog_does_not_prompt_unsaved_changes(self):
        from PySide6.QtWidgets import QFileDialog

        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), \
             patch.object(curr_widget, "confirm_unsaved_changes") as mock_confirm, \
             patch.object(self.window, "load_database") as mock_load:
            self.window._on_browse_db()

        mock_confirm.assert_not_called()
        mock_load.assert_not_called()

    def test_browse_db_export_library_does_not_prompt_unsaved_changes(self):
        from PySide6.QtWidgets import QFileDialog

        active_engine = create_engine("sqlite:///:memory:")
        active_path = "/path/to/rekordbox/master.db"
        with patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"), \
             patch.object(self.window, "trigger_sync"):
            self.window._on_db_loaded(
                engine=active_engine,
                path=active_path,
                history_records=[],
                total_tracks=12,
            )

        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(
            QFileDialog,
            "getOpenFileName",
            return_value=("/Volumes/USB/PIONEER/rekordbox/exportLibrary.db", ""),
        ), \
             patch.object(curr_widget, "confirm_unsaved_changes") as mock_confirm, \
             patch.object(QMessageBox, "warning") as mock_warn, \
             patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker") as mock_worker:
            self.window._on_browse_db()

        mock_confirm.assert_not_called()
        mock_warn.assert_called_once()
        mock_worker.assert_not_called()
        self.assertEqual(self.window.db_path, active_path)

    def test_restore_completed_reloads_restored_path_when_db_path_none(self):
        self.window.db_path = None
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"
        with patch.object(self.window, "load_database") as mock_load, \
             patch.object(self.window, "trigger_sync") as mock_sync:
            self.window._on_restore_completed(restored)

        mock_load.assert_called_once_with(restored, post_restore_sync=True)
        mock_sync.assert_not_called()

    def test_restore_completed_reloads_restored_path_when_different_from_current_db_path(self):
        self.window.db_path = "/tmp/other/master.db"
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"
        with patch.object(self.window, "load_database") as mock_load, \
             patch.object(self.window, "trigger_sync") as mock_sync:
            self.window._on_restore_completed(restored)

        mock_load.assert_called_once_with(restored, post_restore_sync=True)
        mock_sync.assert_not_called()

    def test_restore_completed_falls_back_to_current_db_path_when_empty(self):
        current = "/Users/dj/Library/Pioneer/rekordbox/master.db"
        self.window.db_path = current
        with patch.object(self.window, "load_database") as mock_load, \
             patch.object(self.window, "trigger_sync") as mock_sync:
            self.window._on_restore_completed("")

        mock_load.assert_called_once_with(current, post_restore_sync=True)
        mock_sync.assert_not_called()

    def test_restore_completed_triggers_sync_after_restored_db_loaded(self):
        fake_loader_cls, loaders = self._make_fake_loader_cls()
        self.window._initial_sync_done = True
        self.window.db_path = "/tmp/other/master.db"
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker", fake_loader_cls), \
             patch.object(self.window, "trigger_sync") as mock_sync, \
             patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"):
            self.window._on_restore_completed(restored)
            mock_sync.assert_not_called()
            self.assertEqual(len(loaders), 1)

            loaders[0].success.emit(create_engine("sqlite:///:memory:"), restored, [], 10)
            loaders[0].finished.emit()
            self.assertEqual(self.window.db_path, restored)
            mock_sync.assert_called_once_with(background=True, create_backup=False)

            mock_sync.reset_mock()
            self.window._on_db_loaded(
                engine=create_engine("sqlite:///:memory:"),
                path=restored,
                history_records=[],
                total_tracks=10,
            )
            mock_sync.assert_not_called()

    def test_restore_completed_when_initial_sync_not_done_uses_no_backup(self):
        fake_loader_cls, loaders = self._make_fake_loader_cls()
        self.window._initial_sync_done = False
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker", fake_loader_cls), \
             patch.object(self.window, "trigger_sync") as mock_sync, \
             patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"):
            self.window._on_restore_completed(restored)
            loaders[0].success.emit(create_engine("sqlite:///:memory:"), restored, [], 10)
            loaders[0].finished.emit()

        self.assertTrue(self.window._initial_sync_done)
        mock_sync.assert_called_once_with(background=True, create_backup=False)

    def test_restore_completed_error_does_not_leak_sync_to_next_load(self):
        fake_loader_cls, loaders = self._make_fake_loader_cls()
        self.window._initial_sync_done = True
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"
        other = "/tmp/other/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker", fake_loader_cls), \
             patch.object(self.window, "trigger_sync") as mock_sync, \
             patch.object(QMessageBox, "critical"), \
             patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"):
            self.window._on_restore_completed(restored)
            loaders[0].error.emit("Corrupt database")
            loaders[0].finished.emit()
            mock_sync.assert_not_called()

            self.window.load_database(other)
            loaders[1].success.emit(create_engine("sqlite:///:memory:"), other, [], 5)
            loaders[1].finished.emit()
            mock_sync.assert_not_called()

    def test_superseding_load_does_not_inherit_post_restore_sync_and_ignores_stale_loader(self):
        from unittest.mock import MagicMock

        fake_loader_cls, loaders = self._make_fake_loader_cls()
        self.window._initial_sync_done = True
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"
        other = "/tmp/other/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker", fake_loader_cls), \
             patch.object(self.window, "trigger_sync") as mock_sync, \
             patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"):
            self.window._on_restore_completed(restored)
            self.window.load_database(other)
            self.assertEqual(len(loaders), 2)

            # Simulate stale queued success arriving late from loader 1
            stale_engine = MagicMock()
            self.window._on_loader_success(loaders[0], stale_engine, restored, [], 10, post_restore_sync=True)
            stale_engine.dispose.assert_called_once()
            self.assertNotEqual(self.window.db_path, restored)
            mock_sync.assert_not_called()

            # Superseding loader 2 completes without inheriting post_restore_sync
            loaders[1].success.emit(create_engine("sqlite:///:memory:"), other, [], 5)
            loaders[1].finished.emit()
            self.assertEqual(self.window.db_path, other)
            mock_sync.assert_not_called()

    def test_rejected_export_library_does_not_cancel_inflight_restore_sync(self):
        fake_loader_cls, loaders = self._make_fake_loader_cls()
        self.window._initial_sync_done = True
        restored = "/Users/dj/Library/Pioneer/rekordbox/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.DatabaseLoaderWorker", fake_loader_cls), \
             patch.object(self.window, "trigger_sync") as mock_sync, \
             patch.object(QMessageBox, "warning") as mock_warn, \
             patch.object(self.window.history_view, "set_data"), \
             patch.object(self.window.tracks_view, "set_engine"), \
             patch.object(self.window.playlists_view, "set_engine"), \
             patch.object(self.window.tags_view, "set_engine"), \
             patch.object(self.window.play_count_view, "set_engine"), \
             patch.object(self.window.replace_file_view, "set_engine"), \
             patch.object(self.window.analytics_view, "set_engine"), \
             patch.object(self.window.stores_view, "set_engine"):
            self.window._on_restore_completed(restored)
            self.window.load_database("/Volumes/USB/PIONEER/rekordbox/exportLibrary.db")
            mock_warn.assert_called_once()

            loaders[0].success.emit(create_engine("sqlite:///:memory:"), restored, [], 10)
            loaders[0].finished.emit()
            self.assertEqual(self.window.db_path, restored)
            mock_sync.assert_called_once_with(background=True, create_backup=False)

    def _find_menu_action(self, text_substring: str):
        for menu_action in self.window.menuBar().actions():
            menu = menu_action.menu()
            if menu is None:
                continue
            for action in menu.actions():
                if text_substring in action.text():
                    return action
        self.fail(f"Menu action containing {text_substring!r} not found")

    def test_reload_db_aborts_when_unsaved_changes_cancelled(self):
        self.window.db_path = "/path/to/rekordbox/master.db"
        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(curr_widget, "confirm_unsaved_changes", return_value=False) as mock_confirm, \
             patch.object(self.window, "load_database") as mock_load:
            self._find_menu_action("Reload Database").trigger()

        mock_confirm.assert_called_once()
        mock_load.assert_not_called()

    def test_reload_db_proceeds_when_unsaved_changes_confirmed(self):
        self.window.db_path = "/path/to/rekordbox/master.db"
        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(curr_widget, "confirm_unsaved_changes", return_value=True) as mock_confirm, \
             patch.object(self.window, "load_database") as mock_load:
            self._find_menu_action("Reload Database").trigger()

        mock_confirm.assert_called_once()
        mock_load.assert_called_once_with("/path/to/rekordbox/master.db")

    def test_reload_db_proceeds_on_view_without_confirm_unsaved_changes(self):
        self.window.stacked_widget.setCurrentIndex(8)
        curr_widget = self.window.stacked_widget.currentWidget()
        self.assertFalse(hasattr(curr_widget, "confirm_unsaved_changes"))
        self.window.db_path = "/path/to/rekordbox/master.db"

        with patch.object(self.window, "load_database") as mock_load:
            self._find_menu_action("Reload Database").trigger()

        mock_load.assert_called_once_with("/path/to/rekordbox/master.db")

    def test_open_restore_dialog_aborts_when_unsaved_changes_cancelled(self):
        self.window.db_path = "/path/to/rekordbox/master.db"
        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(curr_widget, "confirm_unsaved_changes", return_value=False) as mock_confirm, \
             patch("rekordbox_collection_manager.gui.main_window.RestoreDialog") as mock_restore_dlg:
            self._find_menu_action("Restore from Backup").trigger()

        mock_confirm.assert_called_once()
        mock_restore_dlg.assert_not_called()

    def test_open_restore_dialog_proceeds_when_unsaved_changes_confirmed(self):
        self.window.db_path = "/path/to/rekordbox/master.db"
        curr_widget = self.window.stacked_widget.currentWidget()
        with patch.object(curr_widget, "confirm_unsaved_changes", return_value=True) as mock_confirm, \
             patch("rekordbox_collection_manager.gui.main_window.RestoreDialog") as mock_restore_dlg:
            self._find_menu_action("Restore from Backup").trigger()

        mock_confirm.assert_called_once()
        mock_restore_dlg.assert_called_once_with(
            parent=self.window,
            current_db_path="/path/to/rekordbox/master.db",
        )
        mock_restore_dlg.return_value.exec.assert_called_once()

    def test_open_restore_dialog_proceeds_on_view_without_confirm_unsaved_changes(self):
        self.window.stacked_widget.setCurrentIndex(8)
        curr_widget = self.window.stacked_widget.currentWidget()
        self.assertFalse(hasattr(curr_widget, "confirm_unsaved_changes"))
        self.window.db_path = "/path/to/rekordbox/master.db"

        with patch("rekordbox_collection_manager.gui.main_window.RestoreDialog") as mock_restore_dlg:
            self._find_menu_action("Restore from Backup").trigger()

        mock_restore_dlg.assert_called_once_with(
            parent=self.window,
            current_db_path="/path/to/rekordbox/master.db",
        )
        mock_restore_dlg.return_value.exec.assert_called_once()


class TestTracksTableWidget(unittest.TestCase):
    """Unit tests for the shared customizable TracksTableWidget."""

    def setUp(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            DEFAULT_HISTORY_COLUMNS,
            TrackColumn,
            TrackTableConfig,
            TracksTableWidget,
        )

        self.mock_tracks = [
            {
                "track_no": 10,
                "content_id": "c1",
                "title": "Breathe",
                "artist": "CamelPhat",
                "album": "Dark Matter",
                "genre": "Melodic House",
                "key": "4A",
                "bpm": 125.0,
                "duration_sec": 195,
                "duration_str": "3:15",
                "play_count": 8,
                "bitrate": 320,
                "file_type": "FLAC",
                "tags": ["Melodic", "Peak"],
                "playlists": ["Festival 2024"],
                "folder_name": "Melodic",
                "folder_dir": "/Music/Melodic",
                "file_name": "Breathe.flac",
                "file_path": "/Music/Melodic/Breathe.flac",
            },
            {
                "track_no": 11,
                "content_id": "c2",
                "title": "Glue",
                "artist": "Bicep",
                "album": "Bicep",
                "genre": "Breakbeat",
                "key": "Am",
                "bpm": 130.0,
                "duration_sec": 269,
                "duration_str": "4:29",
                "play_count": 3,
                "bitrate": 320,
                "file_type": "MP3",
                "tags": [],
                "playlists": [],
                "folder_name": "Breaks",
                "folder_dir": "/Music/Breaks",
                "file_name": "Glue.mp3",
                "file_path": "/Music/Breaks/Glue.mp3",
            },
        ]

    def test_table_collection_mode(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            TrackTableConfig,
            TracksTableWidget,
        )

        cfg = TrackTableConfig(
            columns=list(DEFAULT_COLLECTION_COLUMNS),
            index_mode="row_number",
            sorting_mode="server",
        )
        table = TracksTableWidget(config=cfg)
        self.assertEqual(table.columnCount(), len(DEFAULT_COLLECTION_COLUMNS))
        self.assertFalse(table.isSortingEnabled())

        table.set_tracks(self.mock_tracks)
        self.assertEqual(table.rowCount(), 2)
        # Row index mode: 1 and 2
        self.assertEqual(table.item(0, 0).text(), "1")
        self.assertEqual(table.item(1, 0).text(), "2")
        self.assertEqual(table.item(0, 1).text(), "Breathe")
        self.assertEqual(table.item(0, 2).text(), "CamelPhat")

    def test_table_history_mode(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_HISTORY_COLUMNS,
            TrackColumn,
            TrackTableConfig,
            TracksTableWidget,
        )

        cfg = TrackTableConfig(
            columns=list(DEFAULT_HISTORY_COLUMNS),
            index_mode="track_no",
            sorting_mode="client",
        )
        table = TracksTableWidget(config=cfg)
        self.assertEqual(table.columnCount(), 13)
        self.assertNotIn(TrackColumn.PLAYS, cfg.columns)
        self.assertTrue(table.isSortingEnabled())

        table.set_tracks(self.mock_tracks)
        self.assertEqual(table.rowCount(), 2)
        # Track sequence mode: 10 and 11
        self.assertEqual(table.item(0, 0).text(), "10")
        self.assertEqual(table.item(1, 0).text(), "11")
        # Column 3 is Album in history preset
        self.assertEqual(table.item(0, 3).text(), "Dark Matter")
        self.assertEqual(table.item(1, 3).text(), "Bicep")

    def test_table_sorting_signal_emission_in_server_mode(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            TrackTableConfig,
            TracksTableWidget,
        )

        cfg = TrackTableConfig(
            columns=list(DEFAULT_COLLECTION_COLUMNS),
            sorting_mode="server",
        )
        table = TracksTableWidget(config=cfg)

        received_sorts = []
        table.sort_requested.connect(lambda field, order: received_sorts.append((field, order)))

        # Simulate clicking BPM column (index 4 in collection columns)
        table._on_header_section_clicked(4)
        self.assertEqual(len(received_sorts), 1)
        self.assertEqual(received_sorts[0][0], "bpm")
        self.assertEqual(received_sorts[0][1], Qt.SortOrder.DescendingOrder)

    def test_table_copy_tracklist_formatting(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            TrackTableConfig,
            TracksTableWidget,
        )

        table = TracksTableWidget(config=TrackTableConfig(columns=list(DEFAULT_COLLECTION_COLUMNS)))
        table.set_tracks(self.mock_tracks)

        count = table.copy_tracklist_to_clipboard()
        self.assertEqual(count, 2)

        clipboard = QApplication.clipboard()
        self.assertIsNotNone(clipboard)
        text = clipboard.text()
        self.assertIn("01. CamelPhat - Breathe", text)
        self.assertIn("02. Bicep - Glue", text)

    def test_chip_badge_delegate_and_column_widths(self):
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            ChipBadgeDelegate,
            TrackColumn,
            TrackTableConfig,
            TracksTableWidget,
        )

        table = TracksTableWidget(config=TrackTableConfig(columns=list(DEFAULT_COLLECTION_COLUMNS)))
        tags_idx = list(DEFAULT_COLLECTION_COLUMNS).index(TrackColumn.TAGS)
        playlists_idx = list(DEFAULT_COLLECTION_COLUMNS).index(TrackColumn.PLAYLISTS)

        self.assertEqual(table.columnWidth(tags_idx), 220)
        self.assertEqual(table.columnWidth(playlists_idx), 270)

        delegate = ChipBadgeDelegate(
            bg_color=QColor(50, 50, 50),
            border_color=QColor(80, 80, 80),
            text_color=QColor(255, 255, 255),
        )

        # Test paint on QImage
        img = QImage(300, 40, QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        opt = QStyleOptionViewItem()
        opt.rect = table.rect()

        table.set_tracks(self.mock_tracks)
        model_idx = table.model().index(0, tags_idx)

        # Ensure delegate paint executes cleanly
        delegate.paint(painter, opt, model_idx)
        painter.end()

        # Test sizeHint
        hint = delegate.sizeHint(opt, model_idx)
        self.assertGreater(hint.width(), 0)
        self.assertEqual(hint.height(), 36)

    def test_large_collection_performance(self):
        import time
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            TrackTableConfig,
            TracksTableWidget,
        )

        cfg = TrackTableConfig(
            columns=list(DEFAULT_COLLECTION_COLUMNS),
            index_mode="row_number",
            sorting_mode="server",
        )
        table = TracksTableWidget(config=cfg)

        large_tracks = [
            {
                "id": str(i),
                "title": f"Track {i}",
                "artist": f"Artist {i % 100}",
                "album": f"Album {i % 50}",
                "key": "5A",
                "bpm": 124.0,
                "duration_sec": 180,
                "duration_str": "3:00",
                "play_count": i % 10,
                "bitrate": 320,
                "file_type": "AIFF",
                "tags": ["Tag1", "Tag2"],
                "playlists": ["PlaylistA"],
                "folder_name": "Folder",
                "folder_dir": "/Music/Folder",
                "file_name": f"Track_{i}.aiff",
                "file_path": f"/Music/Folder/Track_{i}.aiff",
            }
            for i in range(10000)
        ]

        t0 = time.perf_counter()
        table.set_tracks(large_tracks)
        elapsed_sec = time.perf_counter() - t0

        # Assert instantaneous population (< 0.1s for 10k rows)
        self.assertLess(elapsed_sec, 0.1, f"Table population took {elapsed_sec:.4f}s, expected < 0.1s")
        self.assertEqual(table.rowCount(), 10000)
        self.assertEqual(table.item(9999, 1).text(), "Track 9999")

        # Assert selection and scrolling are instant
        table.selectRow(5000)
        table.scrollToRow(5000)
        self.assertEqual(table.selected_rows(), [5000])


class TestTableChipInteractions(unittest.TestCase):
    """Unit tests for chip hover-to-delete and double-click to add tags/playlists in TracksTableWidget."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from rekordbox_collection_manager.gui.track_table import (
            DEFAULT_COLLECTION_COLUMNS,
            TrackTableConfig,
            TracksTableWidget,
        )
        self.mock_tracks = [
            {
                "id": "trk_1",
                "title": "Breathe",
                "artist": "CamelPhat",
                "album": "Dark Matter",
                "key": "8A",
                "bpm": 125.0,
                "duration_sec": 195,
                "duration_str": "3:15",
                "play_count": 12,
                "bitrate": 320,
                "file_type": "AIFF",
                "tags": ["Melodic", "Deep House"],
                "playlists": ["Peak Time", "Summer 2026"],
                "folder_name": "Melodic",
                "folder_dir": "/Music/Melodic",
                "file_name": "breathe.aiff",
                "file_path": "/Music/Melodic/breathe.aiff",
            },
            {
                "id": "trk_2",
                "title": "Glue",
                "artist": "Bicep",
                "album": "Bicep",
                "key": "6A",
                "bpm": 130.0,
                "duration_sec": 269,
                "duration_str": "4:29",
                "play_count": 5,
                "bitrate": 320,
                "file_type": "AIFF",
                "tags": [],
                "playlists": [],
                "folder_name": "Breaks",
                "folder_dir": "/Music/Breaks",
                "file_name": "glue.aiff",
                "file_path": "/Music/Breaks/glue.aiff",
            },
        ]
        self.table = TracksTableWidget(config=TrackTableConfig(columns=list(DEFAULT_COLLECTION_COLUMNS)))
        self.table.set_tracks(self.mock_tracks)
        self.table.set_available_playlists(["Peak Time", "Summer 2026", "Club Hits", "Warmup"])
        self.table.set_available_tags(["Melodic", "Deep House", "Techno", "Vocal"])
        self.table.show()

    def tearDown(self):
        if hasattr(self, "table") and self.table:
            self.table.close()

    def test_chip_badge_delegate_hover_detection(self):
        from PySide6.QtCore import QPoint, QRectF
        from PySide6.QtGui import QColor
        from rekordbox_collection_manager.gui.track_table import ChipBadgeDelegate

        delegate = ChipBadgeDelegate(
            bg_color=QColor(20, 184, 166, 38),
            border_color=QColor(45, 212, 191, 95),
            text_color=QColor("#5eead4"),
            removable=True,
        )
        cell_rect = QRectF(0, 0, 270, 36)
        items = ["Peak Time", "Summer 2026"]

        # 1. Point outside chips (empty space)
        name, is_chip, is_del = delegate.update_hover((0, 10), cell_rect, QPoint(250, 18), items)
        self.assertIsNone(name)
        self.assertFalse(is_chip)
        self.assertFalse(is_del)

        # 2. Point inside chip 0 body
        name, is_chip, is_del = delegate.update_hover((0, 10), cell_rect, QPoint(20, 18), items)
        self.assertEqual(name, "Peak Time")
        self.assertTrue(is_chip)
        self.assertFalse(is_del)

        # 3. Point inside chip 0 delete button (top right of chip 0)
        raw_w = delegate.fm.horizontalAdvance("Peak Time")
        chip_w = raw_w + 14
        btn_cx = 5 + chip_w - 2.0
        btn_cy = 8 + 2.0
        name, is_chip, is_del = delegate.update_hover((0, 10), cell_rect, QPoint(int(btn_cx), int(btn_cy)), items)
        self.assertEqual(name, "Peak Time")
        self.assertTrue(is_chip)
        self.assertTrue(is_del)
        self.assertEqual(delegate.delete_button_at_point(cell_rect, QPoint(int(btn_cx), int(btn_cy)), items), "Peak Time")

    def test_chip_badge_delegate_overflow_guarantee(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from rekordbox_collection_manager.gui.track_table import ChipBadgeDelegate

        delegate = ChipBadgeDelegate(
            bg_color=QColor(20, 184, 166, 38),
            border_color=QColor(45, 212, 191, 95),
            text_color=QColor("#5eead4"),
        )
        items = ["Organic", "Deep House", "House", "Electronica"]

        w_organic = delegate.fm.horizontalAdvance("Organic") + 14
        w_deep = delegate.fm.horizontalAdvance("Deep House") + 14
        w_house = delegate.fm.horizontalAdvance("House") + 14
        w_elec = delegate.fm.horizontalAdvance("Electronica") + 14
        w_rem1 = delegate.fm.horizontalAdvance("+1") + 8

        # Scenario 1: Available width fits 3 chips, but NOT 3 chips + "+1"
        w_3_chips = w_organic + 8 + w_deep + 8 + w_house
        w_3_chips_with_rem1 = w_3_chips + 8 + w_rem1
        # Set cell width such that w_3_chips fits, but w_3_chips_with_rem1 does NOT fit
        tight_avail_w = w_3_chips + 4
        cell_rect = QRectF(0, 0, tight_avail_w + 10, 36)

        layout = delegate._layout_chips(cell_rect, items)
        # Because "+1" cannot fit alongside 3 chips, it displays 2 chips and "+2",
        # guaranteeing that Electronica (and House) are NOT silently omitted without a counter.
        self.assertEqual(len(layout.chips), 2)
        self.assertEqual(layout.chips[0].text_str, "Organic")
        self.assertEqual(layout.chips[1].text_str, "Deep House")
        self.assertEqual(layout.rem_count, 2)
        self.assertEqual(layout.rem_str, "+2")
        self.assertIsNotNone(layout.rem_rect)
        self.assertLessEqual(layout.end_x, cell_rect.right() - 5)

        # Scenario 2: Widened cell allows 3 chips + "+1"
        wide_avail_w = w_3_chips_with_rem1 + 10
        wide_rect = QRectF(0, 0, wide_avail_w + 10, 36)
        wide_layout = delegate._layout_chips(wide_rect, items)
        self.assertEqual(len(wide_layout.chips), 3)
        self.assertEqual(wide_layout.rem_count, 1)
        self.assertEqual(wide_layout.rem_str, "+1")
        self.assertIsNotNone(wide_layout.rem_rect)
        self.assertLessEqual(wide_layout.end_x, wide_rect.right() - 5)

        # Scenario 3: Large cell allows all 4 chips
        all_avail_w = w_organic + 8 + w_deep + 8 + w_house + 8 + w_elec + 20
        all_rect = QRectF(0, 0, all_avail_w + 10, 36)
        all_layout = delegate._layout_chips(all_rect, items)
        self.assertEqual(len(all_layout.chips), 4)
        self.assertEqual(all_layout.rem_count, 0)
        self.assertEqual(all_layout.rem_str, "")
        self.assertIsNone(all_layout.rem_rect)
        self.assertLessEqual(all_layout.end_x, all_rect.right() - 5)

        # Scenario 4: Narrow cell shows "+4"
        narrow_rect = QRectF(0, 0, 60, 36)
        narrow_layout = delegate._layout_chips(narrow_rect, items)
        self.assertEqual(len(narrow_layout.chips), 0)
        self.assertEqual(narrow_layout.rem_count, 4)
        self.assertEqual(narrow_layout.rem_str, "+4")
        self.assertIsNotNone(narrow_layout.rem_rect)

        # Scenario 5: Single item that overflows gets elided rather than showing "+1"
        single_item = ["A Extremely Long Tag Name For Melodic Techno"]
        single_rect = QRectF(0, 0, 100, 36)
        single_layout = delegate._layout_chips(single_rect, single_item)
        self.assertEqual(len(single_layout.chips), 1)
        self.assertEqual(single_layout.rem_count, 0)
        self.assertIsNone(single_layout.rem_rect)
        self.assertTrue(single_layout.chips[0].display_str.endswith("…") or single_layout.chips[0].display_str.endswith("..."))

    def test_table_chip_add_editor_lifecycle(self):
        from PySide6.QtCore import QPoint, QRect
        from rekordbox_collection_manager.gui.track_table import TableChipAddEditor

        editor = TableChipAddEditor(self.table.viewport())
        target_rect = QRect(100, 5, 150, 24)

        editor.show_at(
            rect=target_rect,
            category="tags",
            row=0,
            col=self.table._tags_col_idx,
            existing_items=["Melodic", "Deep House"],
            available_items=["Melodic", "Deep House", "Techno", "Vocal"],
        )

        self.assertTrue(editor.isVisible())
        self.assertEqual(editor.category, "tags")
        # Candidates should exclude existing items
        candidates = editor.completer_model.stringList()
        self.assertEqual(candidates, ["Techno", "Vocal"])

        # Test selecting an item
        received = []
        editor.item_added.connect(lambda r, c, val: received.append((r, c, val)))
        editor._on_item_chosen("Techno")
        self.assertEqual(received, [(0, "tags", "Techno")])
        self.assertFalse(editor.isVisible())

    def test_table_chip_add_editor_tag_create_requested(self):
        from PySide6.QtCore import QRect
        from rekordbox_collection_manager.gui.track_table import TableChipAddEditor

        editor = TableChipAddEditor(self.table.viewport())
        target_rect = QRect(100, 5, 150, 24)

        editor.show_at(
            rect=target_rect,
            category="tags",
            row=0,
            col=self.table._tags_col_idx,
            existing_items=["Melodic"],
            available_items=["Melodic", "Techno"],
        )

        created_signals = []
        editor.tag_create_requested.connect(lambda r, tag: created_signals.append((r, tag)))

        # 1. Test textChanged adds Create option to completer
        editor.input_edit.setText("Afro Tech")
        candidates = editor.completer_model.stringList()
        self.assertIn('＋ Create "Afro Tech"...', candidates)

        # 2. Test returnPressed on custom tag triggers tag_create_requested
        editor._on_return_pressed()
        self.assertEqual(created_signals, [(0, "Afro Tech")])
        self.assertFalse(editor.isVisible())

    def test_table_chip_add_editor_playlist_create_requested(self):
        from PySide6.QtCore import QRect
        from rekordbox_collection_manager.gui.track_table import TableChipAddEditor

        editor = TableChipAddEditor(self.table.viewport())
        target_rect = QRect(100, 5, 150, 24)

        editor.show_at(
            rect=target_rect,
            category="playlists",
            row=0,
            col=self.table._playlist_col_idx,
            existing_items=["House"],
            available_items=["House", "Techno"],
        )

        created_signals = []
        editor.playlist_create_requested.connect(lambda r, pl: created_signals.append((r, pl)))

        # 1. Test textChanged adds Create option to completer
        editor.input_edit.setText("Ibiza 2026")
        candidates = editor.completer_model.stringList()
        self.assertIn('＋ Create "Ibiza 2026"...', candidates)

        # 2. Test returnPressed on custom playlist triggers playlist_create_requested
        editor._on_return_pressed()
        self.assertEqual(created_signals, [(0, "Ibiza 2026")])
        self.assertFalse(editor.isVisible())

    def test_double_click_on_empty_space_opens_editor(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMouseEvent

        col_idx = self.table._tags_col_idx
        # Row 1 has no tags -> clicking in center of cell is clicking empty space
        rect = self.table.visualRect(self.table.model().index(1, col_idx))
        click_pos = rect.center()

        event = QMouseEvent(
            QMouseEvent.Type.MouseButtonDblClick,
            click_pos,
            click_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        detail_signals = []
        self.table.track_detail_requested.connect(lambda t: detail_signals.append(t))

        self.table.mouseDoubleClickEvent(event)

        # Assert inline add editor opened
        self.assertTrue(self.table._chip_editor.isVisible())
        self.assertEqual(self.table._chip_editor.category, "tags")
        self.assertEqual(self.table._chip_editor.current_row, 1)

        # Assert track detail view was NOT triggered
        self.assertEqual(len(detail_signals), 0)

    def test_double_click_on_chip_does_not_open_detail_view(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMouseEvent

        col_idx = self.table._playlist_col_idx
        # Row 0 has playlists ["Peak Time", "Summer 2026"]
        rect = self.table.visualRect(self.table.model().index(0, col_idx))
        click_pos = QPoint(rect.x() + 20, rect.center().y())

        event = QMouseEvent(
            QMouseEvent.Type.MouseButtonDblClick,
            click_pos,
            click_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        detail_signals = []
        self.table.track_detail_requested.connect(lambda t: detail_signals.append(t))

        self.table.mouseDoubleClickEvent(event)

        # Assert track detail was NOT opened and editor was NOT opened
        self.assertEqual(len(detail_signals), 0)
        self.assertFalse(self.table._chip_editor.isVisible())

    def test_double_click_on_title_opens_detail_view(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMouseEvent
        from rekordbox_collection_manager.gui.track_table import TrackColumn

        title_col_idx = list(self.table.config.columns).index(TrackColumn.TITLE)
        rect = self.table.visualRect(self.table.model().index(0, title_col_idx))
        click_pos = rect.center()

        press_event = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            click_pos,
            click_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dbl_event = QMouseEvent(
            QMouseEvent.Type.MouseButtonDblClick,
            click_pos,
            click_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        detail_signals = []
        self.table.track_detail_requested.connect(lambda t: detail_signals.append(t))

        self.table.mousePressEvent(press_event)
        self.table.mouseDoubleClickEvent(dbl_event)

        # Assert track detail WAS opened for title double-click
        self.assertEqual(len(detail_signals), 1)
        self.assertEqual(detail_signals[0]["title"], "Breathe")

    def test_update_track_tags_and_playlists_in_model(self):
        from PySide6.QtCore import Qt

        self.table.update_track_tags(0, ["Melodic", "Deep House", "Progressive"])
        self.assertEqual(self.table.records[0]["tags"], ["Melodic", "Deep House", "Progressive"])

        idx = self.table.model().index(0, self.table._tags_col_idx)
        self.assertEqual(idx.data(Qt.ItemDataRole.UserRole), ["Melodic", "Deep House", "Progressive"])
        self.assertIn("Progressive", idx.data(Qt.ItemDataRole.DisplayRole))

    def test_stage_chip_addition_and_summary(self):
        self.assertFalse(self.table.has_staged_changes())
        self.assertFalse(self.table.bottom_bar.isVisible())

        # Stage adding a tag
        self.table._on_chip_item_added(0, "tags", "Techno")
        self.assertTrue(self.table.has_staged_changes())
        self.assertTrue(self.table.bottom_bar.isVisible())
        self.assertIn("Techno", self.table.records[0]["tags"])

        summary = self.table.get_staged_summary()
        self.assertIn("Breathe", summary)
        self.assertIn("Tags: +1 added", summary)
        self.assertIn("Unsaved modifications", self.table.staged_status_label.text())

        # Stage adding a playlist
        self.table._on_chip_item_added(0, "playlists", "Club Hits")
        self.assertIn("Club Hits", self.table.records[0]["playlists"])
        summary = self.table.get_staged_summary()
        self.assertIn("Playlists: +1 added", summary)

    def test_stage_chip_deletion_and_revert(self):
        # Stage deleting a tag
        self.table._on_chip_item_deleted(0, "tags", "Melodic")
        self.assertNotIn("Melodic", self.table.records[0]["tags"])
        self.assertTrue(self.table.has_staged_changes())

        # Adding it back should revert back to original state
        self.table._on_chip_item_added(0, "tags", "Melodic")
        self.assertFalse(self.table.has_staged_changes())
        self.assertFalse(self.table.bottom_bar.isVisible())

    def test_discard_changes(self):
        orig_tags = list(self.table.records[0]["tags"])
        orig_pls = list(self.table.records[0]["playlists"])

        self.table._on_chip_item_added(0, "tags", "Techno")
        self.table._on_chip_item_deleted(0, "playlists", "Peak Time")
        self.assertTrue(self.table.has_staged_changes())

        self.table.discard_changes()
        self.assertFalse(self.table.has_staged_changes())
        self.assertFalse(self.table.bottom_bar.isVisible())
        self.assertEqual(self.table.records[0]["tags"], orig_tags)
        self.assertEqual(self.table.records[0]["playlists"], orig_pls)

    def test_save_changes_rekordbox_running(self):
        self.table._on_chip_item_added(0, "tags", "Techno")
        with patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=True), \
             patch("rekordbox_collection_manager.gui.track_table.QMessageBox.warning") as mock_warn:
            saved = self.table.save_changes()
            self.assertFalse(saved)
            self.assertTrue(self.table.has_staged_changes())
            mock_warn.assert_called_once()

    def test_save_changes_success(self):
        from unittest.mock import MagicMock
        self.table.engine = MagicMock()
        self.table._on_chip_item_added(0, "tags", "Techno")
        self.table._on_chip_item_deleted(0, "playlists", "Peak Time")

        saved_signals = []
        self.table.db_saved.connect(lambda: saved_signals.append(True))

        with patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=False), \
             patch("rekordbox_collection_manager.gui.track_table.add_track_to_tag") as mock_add_tag, \
             patch("rekordbox_collection_manager.gui.track_table.remove_track_from_playlist") as mock_rm_pl:
            saved = self.table.save_changes()
            self.assertTrue(saved)
            mock_add_tag.assert_called_once_with(self.table.engine, "trk_1", "Techno")
            mock_rm_pl.assert_called_once_with(self.table.engine, "trk_1", "Peak Time")
            self.assertFalse(self.table.has_staged_changes())
            self.assertFalse(self.table.bottom_bar.isVisible())
            self.assertEqual(len(saved_signals), 1)

    def test_confirm_unsaved_changes_dialog(self):
        # When clean
        self.assertTrue(self.table.confirm_unsaved_changes())

        # When dirty - Cancel
        self.table._on_chip_item_added(0, "tags", "Techno")
        with patch("rekordbox_collection_manager.gui.track_table.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.table.confirm_unsaved_changes())
            self.assertTrue(self.table.has_staged_changes())

        # When dirty - Discard
        with patch("rekordbox_collection_manager.gui.track_table.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.table.confirm_unsaved_changes())
            self.assertFalse(self.table.has_staged_changes())

    def test_staged_badge_and_model_rendering(self):
        from PySide6.QtCore import Qt

        self.table._on_chip_item_added(0, "tags", "Techno")
        # Check delegate is_item_staged
        self.assertTrue(self.table._is_tag_item_staged((0, self.table._tags_col_idx), "Techno"))
        self.assertFalse(self.table._is_tag_item_staged((0, self.table._tags_col_idx), "Melodic"))

        # Check row staged background in model
        idx = self.table.model().index(0, 0)
        bg = self.table.model().data(idx, Qt.ItemDataRole.BackgroundRole)
        self.assertIsNotNone(bg)

        # Check tooltip in model
        tags_idx = self.table.model().index(0, self.table._tags_col_idx)
        tip = self.table.model().data(tags_idx, Qt.ItemDataRole.ToolTipRole)
        self.assertIn("Unsaved modifications", tip)

    def test_sync_saved_track(self):
        self.table._on_chip_item_added(0, "tags", "Techno")
        self.assertTrue(self.table.has_staged_changes())

        self.table.sync_saved_track({"id": "trk_1", "tags": ["Techno"]})
        self.assertFalse(self.table.has_staged_changes())

    def test_table_on_tag_create_requested_stages_and_emits_tag_created(self):
        from unittest.mock import MagicMock
        self.table.engine = MagicMock()

        tag_created_signals = []
        db_saved_signals = []
        self.table.tag_created.connect(tag_created_signals.append)
        self.table.db_saved.connect(db_saved_signals.append)

        mock_dialog_instance = MagicMock()
        mock_dialog_instance.exec.return_value = 1
        mock_dialog_instance.created_tag = {"id": "105", "name": "Deep Tech", "category_name": "Genre"}

        with patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=False), \
             patch("rekordbox_collection_manager.gui.track_table.CreateTagDialog", return_value=mock_dialog_instance):
            self.table._on_tag_create_requested(0, "Deep Tech")

        # Must emit tag_created but NOT db_saved (to prevent wiping staged edits prematurely)
        self.assertEqual(tag_created_signals, ["Deep Tech"])
        self.assertEqual(len(db_saved_signals), 0)

        # Must be staged on row 0
        self.assertTrue(self.table.has_staged_changes())
        self.assertIn("Deep Tech", self.table.records[0]["tags"])

    def test_tracks_view_toolbar_has_no_new_tag_or_playlist_buttons(self):
        from rekordbox_collection_manager.gui.tracks_view import TracksView

        view = TracksView()
        self.assertFalse(hasattr(view, "btn_new_tag"))
        self.assertFalse(hasattr(view, "btn_new_playlist"))
        self.assertTrue(hasattr(view, "copy_btn"))
        self.assertTrue(hasattr(view, "btn_toggle_filters"))
        view.close()

    def test_table_on_playlist_create_requested_stages_and_emits_playlist_created(self):
        from unittest.mock import MagicMock
        self.table.engine = MagicMock()

        playlist_created_signals = []
        db_saved_signals = []
        self.table.playlist_created.connect(playlist_created_signals.append)
        self.table.db_saved.connect(db_saved_signals.append)

        mock_dialog_instance = MagicMock()
        mock_dialog_instance.exec.return_value = 1
        mock_dialog_instance.created_playlist = {
            "id": "205",
            "name": "Ibiza Closing",
            "attribute": 0,
            "is_folder": False,
        }

        with patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=False), \
             patch("rekordbox_collection_manager.gui.track_table.CreatePlaylistDialog", return_value=mock_dialog_instance):
            self.table._on_playlist_create_requested(0, "Ibiza Closing")

        # Must emit playlist_created but NOT db_saved (to prevent wiping staged edits prematurely)
        self.assertEqual(playlist_created_signals, ["Ibiza Closing"])
        self.assertEqual(len(db_saved_signals), 0)

        # Must be staged on row 0
        self.assertTrue(self.table.has_staged_changes())
        self.assertIn("Ibiza Closing", self.table.records[0]["playlists"])

    def test_multi_select_search_filter(self):
        from rekordbox_collection_manager.gui.multi_select_filter import MultiSelectSearchFilter

        widget = MultiSelectSearchFilter(title="Tags", icon="🏷️", enable_match_mode=True)
        self.assertEqual(widget.button.text(), "🏷️ Tags: All ▾")
        self.assertFalse(widget.is_active())

        # Set items
        items = ["Acid House", "Afro House", "Deep House", "Tech House"]
        widget.set_items(items)
        self.assertEqual(widget.popup.list_widget.count(), 4)

        # Search filter in popup
        widget.popup.search_input.setText("afro")
        widget.popup._apply_filter()
        visible = [
            widget.popup.list_widget.item(i).text()
            for i in range(widget.popup.list_widget.count())
            if not widget.popup.list_widget.item(i).isHidden()
        ]
        self.assertEqual(visible, ["Afro House"])

        # Check item
        widget.set_selected(["Afro House"], match_mode="any")
        self.assertTrue(widget.is_active())
        self.assertEqual(widget.get_selected(), ["Afro House"])
        self.assertEqual(widget.button.text(), "🏷️ Tags: Afro House ▾")

        # Multi-select & Match Mode
        widget.set_selected(["Afro House", "Tech House"], match_mode="any")
        self.assertEqual(widget.get_match_mode(), "any")
        self.assertEqual(widget.button.text(), "🏷️ Tags (2 [ANY]) ▾")

        widget.popup._set_match_mode("all")
        self.assertEqual(widget.get_match_mode(), "all")
        self.assertEqual(widget.button.text(), "🏷️ Tags (2 [ALL]) ▾")

        # Test None (NOT) match mode
        self.assertTrue(hasattr(widget.popup, "btn_match_none"))
        self.assertEqual(widget.popup.btn_match_none.text(), "None (NOT)")
        self.assertEqual(widget.popup.btn_match_none.toolTip(), "Hide tracks matching ANY selected value")

        committed_modes = []
        widget.popup.selection_committed.connect(lambda sel, mode: committed_modes.append(mode))
        widget.popup.btn_match_none.click()
        self.assertEqual(widget.get_match_mode(), "none")
        self.assertIn("none", committed_modes)
        self.assertEqual(widget.button.text(), "🏷️ Tags (2 [NOT]) ▾")
        self.assertIn("Match: NOT - Exclude any", widget.button.toolTip())

        # Single item selected with NOT mode
        widget.set_selected(["Afro House"], match_mode="none")
        self.assertEqual(widget.button.text(), "🏷️ Tags: NOT Afro House ▾")

        # Clear selection resets to default 'any'
        widget.clear_selection()
        self.assertFalse(widget.is_active())
        self.assertEqual(widget.get_selected(), [])
        self.assertEqual(widget.get_match_mode(), "any")
        self.assertEqual(widget.button.text(), "🏷️ Tags: All ▾")

        # Test clicking behavior (never auto-unchecks)
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QPoint, QEvent

        widget.popup.search_input.clear()
        widget.popup._apply_filter()
        widget.popup.show()
        item0 = widget.popup.list_widget.item(0)
        self.assertEqual(item0.checkState(), Qt.CheckState.Unchecked)

        vp = widget.popup.list_widget.viewport()
        # 1. Click on checkbox (x=10, y=14) -> Checks
        p1 = QPoint(10, 14)
        press1 = QMouseEvent(QEvent.Type.MouseButtonPress, p1, p1, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        release1 = QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(vp, press1)
        QApplication.sendEvent(vp, release1)
        self.assertEqual(item0.checkState(), Qt.CheckState.Checked)

        # 2. Click on row text (x=60, y=14) -> Unchecks
        p2 = QPoint(60, 14)
        press2 = QMouseEvent(QEvent.Type.MouseButtonPress, p2, p2, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        release2 = QMouseEvent(QEvent.Type.MouseButtonRelease, p2, p2, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(vp, press2)
        QApplication.sendEvent(vp, release2)
        self.assertEqual(item0.checkState(), Qt.CheckState.Unchecked)

        widget.popup.close()
        widget.close()


class TestBuyAtStore(unittest.TestCase):
    """Unit tests for the 'Buy At' column in TracksTableWidget and TracksView."""

    def setUp(self):
        self.view = TracksView()

    def tearDown(self):
        self.view.cleanup()
        self.view.close()

    def test_buy_at_column_exists(self):
        from rekordbox_collection_manager.gui.track_table import TrackColumn, DEFAULT_COLLECTION_COLUMNS
        self.assertTrue(hasattr(TrackColumn, "BUY_AT"))
        self.assertEqual(TrackColumn.BUY_AT, "Buy At")
        self.assertIn(TrackColumn.BUY_AT, DEFAULT_COLLECTION_COLUMNS)

    def test_buy_at_column_visibility_toggle(self):
        from rekordbox_collection_manager.gui.track_table import TrackColumn
        # Initially, Buy At column should be hidden
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))

        # Switch purchase combo to 'purchasable'
        idx_purchasable = self.view.purchase_combo.findData("purchasable")
        self.assertGreater(idx_purchasable, -1)
        self.view.purchase_combo.setCurrentIndex(idx_purchasable)

        # Now Buy At should be visible, Purchased At should be hidden
        self.assertTrue(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))

        # Switch to 'purchased'
        idx_purchased = self.view.purchase_combo.findData("purchased")
        self.view.purchase_combo.setCurrentIndex(idx_purchased)
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertTrue(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))

        # Reset filters -> Buy At should be hidden again
        self.view.purchase_combo.setCurrentIndex(idx_purchasable)
        self.assertTrue(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.view._on_reset_filters()
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))

    def test_buy_at_table_rendering(self):
        from rekordbox_collection_manager.gui.track_table import TrackColumn
        records = [
            {
                "id": "1",
                "content_id": "1",
                "title": "Track 1",
                "artist": "Artist 1",
                "buy_at_store": "Bandcamp",
            },
            {
                "id": "2",
                "content_id": "2",
                "title": "Track 2",
                "artist": "Artist 2",
                "buy_at_store": None,
            },
        ]
        self.view.table.set_tracks(records)
        buy_at_col = list(self.view.table.config.columns).index(TrackColumn.BUY_AT)

        item_0 = self.view.table.item(0, buy_at_col)
        self.assertIsNotNone(item_0)
        self.assertEqual(item_0.text(), "🛒 Bandcamp")

        item_1 = self.view.table.item(1, buy_at_col)
        self.assertIsNotNone(item_1)
        self.assertEqual(item_1.text(), "—")

    def test_buy_at_cell_click_opens_dialog_and_updates_store(self):
        from unittest.mock import MagicMock
        from rekordbox_collection_manager.gui.track_table import TrackColumn

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, Commnt TEXT, updated_at DATETIME)"
            )
            conn.exec_driver_sql(
                "INSERT INTO djmdContent (ID, Commnt) VALUES ('42', '')"
            )

        self.view.table.set_engine(engine)
        records = [
            {
                "id": "42",
                "content_id": "42",
                "title": "Track 42",
                "artist": "Artist 42",
                "buy_at_store": None,
                "comment": "",
            }
        ]
        self.view.table.set_tracks(records)
        buy_at_col = list(self.view.table.config.columns).index(TrackColumn.BUY_AT)

        # Mock SelectStoreDialog
        mock_dlg = MagicMock()
        mock_dlg.exec.return_value = 1
        mock_dlg.selected_store = "Qobuz"

        with patch("rekordbox_collection_manager.gui.track_detail_view.SelectStoreDialog", return_value=mock_dlg), \
             patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=False):
            self.view.table._open_buy_at_store_dialog(0)

        # Record in table updated
        self.assertEqual(self.view.table.records[0]["buy_at_store"], "Qobuz")
        self.assertEqual(self.view.table.records[0]["comment"], "Buy at qobuz.com")
        self.assertEqual(self.view.table.item(0, buy_at_col).text(), "🛒 Qobuz")

        # Database updated
        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT Commnt FROM djmdContent WHERE ID = '42'").mappings().first()
            self.assertEqual(row["Commnt"], "Buy at qobuz.com")

    def test_buy_at_cell_click_clears_store(self):
        from unittest.mock import MagicMock
        from rekordbox_collection_manager.gui.track_table import TrackColumn

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, Commnt TEXT, updated_at DATETIME)"
            )
            conn.exec_driver_sql(
                "INSERT INTO djmdContent (ID, Commnt) VALUES ('42', 'Buy at Beatport.com')"
            )

        self.view.table.set_engine(engine)
        records = [
            {
                "id": "42",
                "content_id": "42",
                "title": "Track 42",
                "artist": "Artist 42",
                "buy_at_store": "Beatport",
                "comment": "Buy at Beatport.com",
            }
        ]
        self.view.table.set_tracks(records)
        buy_at_col = list(self.view.table.config.columns).index(TrackColumn.BUY_AT)

        mock_dlg = MagicMock()
        mock_dlg.exec.return_value = 1
        mock_dlg.selected_store = None
        mock_dlg.cleared = True

        with patch("rekordbox_collection_manager.gui.track_detail_view.SelectStoreDialog", return_value=mock_dlg), \
             patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=False):
            self.view.table._open_buy_at_store_dialog(0)

        self.assertIsNone(self.view.table.records[0]["buy_at_store"])
        self.assertEqual(self.view.table.records[0]["comment"], "")
        self.assertEqual(self.view.table.item(0, buy_at_col).text(), "—")

        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT Commnt FROM djmdContent WHERE ID = '42'").mappings().first()
            self.assertEqual(row["Commnt"], "")

    def test_buy_at_blocked_when_rekordbox_running(self):
        from unittest.mock import MagicMock
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, Commnt TEXT, updated_at DATETIME)"
            )
            conn.exec_driver_sql(
                "INSERT INTO djmdContent (ID, Commnt) VALUES ('42', '')"
            )

        self.view.table.set_engine(engine)
        records = [
            {
                "id": "42",
                "content_id": "42",
                "title": "Track 42",
                "artist": "Artist 42",
                "buy_at_store": None,
                "comment": "",
            }
        ]
        self.view.table.set_tracks(records)

        with patch("rekordbox_collection_manager.gui.track_table.is_rekordbox_running", return_value=True), \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            self.view.table._set_track_buy_store(0, "Beatport")
            mock_warn.assert_called_once()

        # Database unchanged
        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT Commnt FROM djmdContent WHERE ID = '42'").mappings().first()
            self.assertEqual(row["Commnt"], "")

    def test_buy_at_sorting(self):
        from rekordbox_collection_manager.gui.track_table import TrackColumn, TracksTableWidget, TrackTableConfig
        from rekordbox_collection_manager.edit_play_count import search_tracks

        records = [
            {"id": "1", "title": "Track A", "buy_at_store": "Traxsource", "comment": "Buy at Traxsource.com"},
            {"id": "2", "title": "Track B", "buy_at_store": "Bandcamp", "comment": "Buy at Bandcamp.com"},
            {"id": "3", "title": "Track C", "buy_at_store": None, "comment": ""},
        ]
        cfg = TrackTableConfig(
            columns=[TrackColumn.TITLE, TrackColumn.BUY_AT],
            index_mode="row_number",
            sorting_mode="client",
        )
        table = TracksTableWidget(config=cfg)
        table.set_tracks(records)

        # Sort client-side by BUY_AT ascending
        buy_at_col = cfg.columns.index(TrackColumn.BUY_AT)
        table._model.sort(buy_at_col, Qt.SortOrder.AscendingOrder)
        sorted_stores = [r.get("buy_at_store") for r in table.records]
        # None sorts first as "", then Bandcamp, then Traxsource
        self.assertEqual(sorted_stores, [None, "Bandcamp", "Traxsource"])

        # Test server-side search_tracks sorting
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, Title TEXT, Commnt TEXT, DJPlayCount INT DEFAULT 0)"
            )
            conn.exec_driver_sql(
                "INSERT INTO djmdContent (ID, Title, Commnt, DJPlayCount) VALUES "
                "('1', 'Alpha', 'Buy at Traxsource.com', 5), "
                "('2', 'Beta', 'Buy at Bandcamp.com', 5)"
            )
        res = search_tracks(engine, sort_by="buy_at_store", sort_order="asc", limit=10)
        self.assertEqual(res[0]["title"], "Beta")
        self.assertEqual(res[1]["title"], "Alpha")

    def test_store_filter_visibility_on_purchasable(self):
        # Default: All Statuses -> store filter widget hidden
        self.assertTrue(self.view.store_filter_widget.isHidden())

        # Switch to purchasable -> store filter widget visible
        idx_purchasable = self.view.purchase_combo.findData("purchasable")
        self.view.purchase_combo.setCurrentIndex(idx_purchasable)
        self.assertFalse(self.view.store_filter_widget.isHidden())

        # Switch to purchased -> store filter widget visible
        idx_purchased = self.view.purchase_combo.findData("purchased")
        self.view.purchase_combo.setCurrentIndex(idx_purchased)
        self.assertFalse(self.view.store_filter_widget.isHidden())

        # Switch to downloaded -> store filter widget hidden
        idx_downloaded = self.view.purchase_combo.findData("downloaded")
        self.view.purchase_combo.setCurrentIndex(idx_downloaded)
        self.assertTrue(self.view.store_filter_widget.isHidden())

    def test_navigate_to_store_filter(self):
        from rekordbox_collection_manager.gui.track_table import TrackColumn

        # 1. Navigate to purchasable at Beatport
        self.view.navigate_to_store_filter("purchasable", "Beatport")
        self.assertEqual(self.view.purchase_combo.currentData(), "purchasable")
        self.assertEqual(self.view.store_filter_widget.get_selected(), ["Beatport"])
        self.assertFalse(self.view.filter_panel.isHidden())
        self.assertTrue(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))
        self.assertEqual(self.view.active_filters_badge.text(), "2 active")

        # 2. Navigate to purchased at Bandcamp
        self.view.navigate_to_store_filter("purchased", "Bandcamp")
        self.assertEqual(self.view.purchase_combo.currentData(), "purchased")
        self.assertEqual(self.view.store_filter_widget.get_selected(), ["Bandcamp"])
        self.assertTrue(self.view.table.is_column_visible(TrackColumn.PURCHASED_AT))
        self.assertFalse(self.view.table.is_column_visible(TrackColumn.BUY_AT))
        self.assertEqual(self.view.active_filters_badge.text(), "2 active")



if __name__ == "__main__":
    unittest.main()




