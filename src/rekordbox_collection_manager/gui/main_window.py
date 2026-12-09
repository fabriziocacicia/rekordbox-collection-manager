"""Main Application Window for Rekordbox Collection Manager."""

import html
import logging
import os
import shutil
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QSize, QTimer, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.engine import Engine

from rekordbox_collection_manager import __version__
from rekordbox_collection_manager.backup_restore import (
    create_database_backup,
    get_default_backup_dir,
)
from rekordbox_collection_manager.gui.assets import (
    get_app_icon,
    get_asset_path,
    get_database_pixmap,
    get_refresh_icon,
)
from rekordbox_collection_manager.gui.analytics_view import AnalyticsView
from rekordbox_collection_manager.gui.history_view import HistoryView
from rekordbox_collection_manager.gui.play_count_view import PlayCountView
from rekordbox_collection_manager.gui.playlists_view import PlaylistsView
from rekordbox_collection_manager.gui.replace_file_view import ReplaceFileView
from rekordbox_collection_manager.gui.restore_dialog import RestoreDialog
from rekordbox_collection_manager.gui.stores_view import StoresView
from rekordbox_collection_manager.gui.tags_view import TagsView
from rekordbox_collection_manager.gui.tracks_view import TracksView
from rekordbox_collection_manager.gui.theme import (
    COLOR_AMBER,
    COLOR_BLUE,
    COLOR_BORDER,
    COLOR_RED,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)
from rekordbox_collection_manager.gui.workers import (
    BackupWorker,
    DatabaseLoaderWorker,
    SyncWorker,
    UnboundPlaylistReconcileWorker,
    stop_worker,
    wait_for_retired_workers,
)
from rekordbox_collection_manager.turso_sync import (
    SyncResult,
    is_turso_configured,
    run_sync_cycle,
)
from rekordbox_collection_manager.utils import (
    get_default_master_db_path,
    is_export_library_path,
    is_rekordbox_running,
    open_in_folder,
    reveal_in_file_manager,
)

logger = logging.getLogger(__name__)


class CollapsibleSidebarFrame(QFrame):
    """Custom sidebar QFrame supporting smooth width property animation."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("sidebarFrame")
        self.setFixedWidth(200)

    def _get_sidebar_width(self) -> int:
        return self.width()

    def _set_sidebar_width(self, width: int) -> None:
        self.setFixedWidth(width)

    sidebarWidth = Property(int, _get_sidebar_width, _set_sidebar_width)


class InfoView(QWidget):
    """View displaying database metadata, backup options, and system status."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        title = QLabel("Database & Application Information")
        title.setStyleSheet(f"color: {COLOR_TEXT_PRIMARY}; font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setStyleSheet(
            f"background-color: #1a1a20; border: 1px solid {COLOR_BORDER}; "
            f'border-radius: 6px; padding: 12px; font-family: "Menlo", "Consolas", "Courier New"; font-size: 12px;'
        )
        layout.addWidget(self.info_text, stretch=1)

    def set_info(self, info_dict: Dict[str, Any]) -> None:
        lines = []
        for k, v in info_dict.items():
            lines.append(f"{k:<25}: {v}")
        self.info_text.setPlainText("\n".join(lines))


class MainWindow(QMainWindow):
    """Main application window container."""

    def __init__(self, initial_db_path: Optional[str] = None):
        super().__init__()
        self.setWindowTitle("Rekordbox Collection Manager")
        self.resize(1180, 780)
        self.setMinimumSize(960, 600)

        # Set Window Icon
        app_icon = get_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)

        self.db_path: Optional[str] = None
        self.engine: Optional[Engine] = None
        self.history_records: List[Dict[str, Any]] = []
        self.total_tracks: int = 0
        self.is_sidebar_collapsed: bool = False
        self._db_loader: Optional[DatabaseLoaderWorker] = None
        self._backup_worker: Optional[BackupWorker] = None
        self._sync_worker: Optional[SyncWorker] = None
        self._reconcile_worker: Optional[UnboundPlaylistReconcileWorker] = None
        self._sync_pending: bool = False
        self._initial_sync_done: bool = False
        self._skip_next_reconcile: bool = False
        self._dirty_views: Set[int] = set()
        self._uninitialized_views: Set[int] = set()

        self.nav_items = [
            {
                "id": 0,
                "icon": "🎵",
                "title": "Tracks",
            },
            {
                "id": 1,
                "icon": "📁",
                "title": "Playlists",
            },
            {
                "id": 2,
                "icon": "🏷️",
                "title": "Tags",
            },
            {
                "id": 3,
                "icon": "🕒",
                "title": "History Sessions",
            },
            {
                "id": 4,
                "icon": "🔢",
                "title": "Play Counts",
            },
            {
                "id": 5,
                "icon": "🔄",
                "title": "Replace File",
            },
            {
                "id": 6,
                "icon": "📊",
                "title": "Analytics",
            },
            {
                "id": 7,
                "icon": "🏪",
                "title": "Stores",
            },
            {
                "id": 8,
                "icon": "ℹ️",
                "title": "Collection Info",
            },
        ]

        # Safety monitor timer (checks every 3 seconds)
        self.safety_timer = QTimer(self)
        self.safety_timer.setInterval(3000)
        self.safety_timer.timeout.connect(self._check_rekordbox_status)

        self._init_ui()
        self.safety_timer.start()
        self._check_rekordbox_status()

        # Load database
        self.load_database(initial_db_path)

    def _init_ui(self) -> None:
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)

        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Header Frame (Logo, Safety Guard, DB Info, Backup)
        header_frame = QFrame()
        header_frame.setObjectName("headerFrame")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(16, 12, 16, 12)
        header_layout.setSpacing(14)

        # Brand Logo & Title
        icon_path = get_asset_path("icon.png")
        if icon_path and os.path.exists(icon_path):
            logo_label = QLabel()
            pix = QPixmap(icon_path).scaled(
                28,
                28,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            logo_label.setPixmap(pix)
            header_layout.addWidget(logo_label)

        brand_label = QLabel("Rekordbox Collection Manager")
        brand_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #ffffff; letter-spacing: -0.2px;")
        header_layout.addWidget(brand_label)

        # Safety Guard Chip
        self.safety_chip = QLabel("Checking Rekordbox...")
        self.safety_chip.setObjectName("safeBadge")
        header_layout.addWidget(self.safety_chip)

        self.refresh_chip_btn = QPushButton()
        self.refresh_chip_btn.setObjectName("refreshChipBtn")
        self.refresh_chip_btn.setToolTip("Re-check Rekordbox running status")
        self.refresh_chip_btn.setIcon(get_refresh_icon())
        self.refresh_chip_btn.setIconSize(QSize(15, 15))
        self.refresh_chip_btn.setFixedSize(28, 28)
        self.refresh_chip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_chip_btn.clicked.connect(self._check_rekordbox_status)
        header_layout.addWidget(self.refresh_chip_btn)

        header_layout.addStretch(1)

        # Active Database Chip (read-only status)
        self.db_badge = QFrame()
        self.db_badge.setObjectName("dbBadge")
        self.db_badge.setFixedHeight(28)
        self.db_badge.setToolTip("Active Rekordbox Database")

        db_badge_layout = QHBoxLayout(self.db_badge)
        db_badge_layout.setContentsMargins(9, 0, 11, 0)
        db_badge_layout.setSpacing(7)
        db_badge_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.db_icon_label = QLabel()
        self.db_icon_label.setFixedSize(14, 14)
        self.db_icon_label.setPixmap(get_database_pixmap(COLOR_AMBER, size=14))
        db_badge_layout.addWidget(self.db_icon_label)

        self.db_label = QLabel("Database: Resolving...")
        self.db_label.setTextFormat(Qt.TextFormat.RichText)
        self.db_label.setStyleSheet(f"color: {COLOR_TEXT_SECONDARY}; font-size: 11px;")
        db_badge_layout.addWidget(self.db_label)

        header_layout.addWidget(self.db_badge)

        # Quick Backup Button
        self.backup_btn = QPushButton("📦 Quick Backup")
        self.backup_btn.setToolTip("Create instant timestamped backup in ~/Music/rekordbox/Backups")
        self.backup_btn.clicked.connect(self._on_quick_backup)
        header_layout.addWidget(self.backup_btn)

        root_layout.addWidget(header_frame)

        # 2. Main Body Split (Sidebar on left, Stacked screens on right)
        body_widget = QWidget()
        body_layout = QHBoxLayout(body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        # Sidebar Frame
        self.sidebar_frame = CollapsibleSidebarFrame()
        sidebar_layout = QVBoxLayout(self.sidebar_frame)
        sidebar_layout.setContentsMargins(0, 8, 0, 8)
        sidebar_layout.setSpacing(4)

        # Sidebar Header Row (Section label + collapse arrow)
        self.sidebar_header = QWidget()
        self.sidebar_header_layout = QHBoxLayout(self.sidebar_header)
        self.sidebar_header_layout.setContentsMargins(14, 2, 8, 6)
        self.sidebar_header_layout.setSpacing(4)

        self.sidebar_section_label = QLabel("NAVIGATION")
        self.sidebar_section_label.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; font-size: 10px; font-weight: 700; letter-spacing: 0.8px;"
        )
        self.sidebar_header_layout.addWidget(self.sidebar_section_label, stretch=1)

        self.btn_collapse_sidebar = QPushButton("◀")
        self.btn_collapse_sidebar.setObjectName("sidebarCollapseBtn")
        self.btn_collapse_sidebar.setToolTip("Collapse sidebar (Cmd+B / Ctrl+B)")
        self.btn_collapse_sidebar.setFixedSize(26, 26)
        self.btn_collapse_sidebar.clicked.connect(self.toggle_sidebar)
        self.sidebar_header_layout.addWidget(self.btn_collapse_sidebar)

        sidebar_layout.addWidget(self.sidebar_header)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        self.nav_buttons: List[QPushButton] = []
        for item in self.nav_items:
            btn = QPushButton(f"{item['icon']}  {item['title']}")
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            btn.setToolTip(item["title"])
            if item["id"] == 0:
                btn.setChecked(True)
            self.nav_group.addButton(btn, item["id"])
            sidebar_layout.addWidget(btn)
            self.nav_buttons.append(btn)

        self.btn_tracks = self.nav_buttons[0]
        self.btn_playlists = self.nav_buttons[1]
        self.btn_tags = self.nav_buttons[2]
        self.btn_history = self.nav_buttons[3]
        self.btn_play_count = self.nav_buttons[4]
        self.btn_replace_file = self.nav_buttons[5]
        self.btn_analytics = self.nav_buttons[6]
        self.btn_stores = self.nav_buttons[7]
        self.btn_info = self.nav_buttons[8]

        sidebar_layout.addStretch(1)

        self.app_ver = QLabel(f"v{__version__}")
        self.app_ver.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 11px; padding: 12px;")
        sidebar_layout.addWidget(self.app_ver)

        self.nav_group.idClicked.connect(self._on_nav_clicked)
        body_layout.addWidget(self.sidebar_frame)

        # Global Shortcut for toggling sidebar
        self.sidebar_shortcut = QShortcut(QKeySequence("Ctrl+B"), self)
        self.sidebar_shortcut.activated.connect(self.toggle_sidebar)

        # Smooth sidebar width animation (drives both min and max width simultaneously)
        self.sidebar_anim = QPropertyAnimation(self.sidebar_frame, b"sidebarWidth", self)
        self.sidebar_anim.setDuration(150)
        self.sidebar_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.sidebar_anim.finished.connect(self._on_sidebar_anim_finished)

        # Stacked Pages
        self.stacked_widget = QStackedWidget()

        self.tracks_view = TracksView(self)
        self.tracks_view.notify_status.connect(self._show_status_message)
        self.tracks_view.open_history_session_requested.connect(self.open_history_session)
        self.tracks_view.open_playlist_requested.connect(self.open_playlist)
        self.tracks_view.open_tag_requested.connect(self.open_tag)
        self.stacked_widget.addWidget(self.tracks_view)

        self.playlists_view = PlaylistsView(self)
        self.playlists_view.notify_status.connect(self._show_status_message)
        self.playlists_view.open_history_session_requested.connect(self.open_history_session)
        self.playlists_view.open_playlist_requested.connect(self.open_playlist)
        self.playlists_view.open_tag_requested.connect(self.open_tag)
        self.playlists_view.replace_file_requested.connect(self.open_replace_file_for_track)
        self.stacked_widget.addWidget(self.playlists_view)

        self.tags_view = TagsView(self)
        self.tags_view.notify_status.connect(self._show_status_message)
        self.tags_view.open_history_session_requested.connect(self.open_history_session)
        self.tags_view.open_playlist_requested.connect(self.open_playlist)
        self.tags_view.open_tag_requested.connect(self.open_tag)
        self.tags_view.replace_file_requested.connect(self.open_replace_file_for_track)
        self.stacked_widget.addWidget(self.tags_view)

        self.history_view = HistoryView(self)
        self.history_view.notify_status.connect(self._show_status_message)
        self.history_view.request_reload.connect(lambda: self.load_database(self.db_path))
        self.history_view.open_playlist_requested.connect(self.open_playlist)
        self.history_view.open_tag_requested.connect(self.open_tag)
        self.stacked_widget.addWidget(self.history_view)

        self.play_count_view = PlayCountView(self)
        self.play_count_view.notify_status.connect(self._show_status_message)
        self.play_count_view.open_history_session_requested.connect(self.open_history_session)
        self.play_count_view.open_playlist_requested.connect(self.open_playlist)
        self.play_count_view.open_tag_requested.connect(self.open_tag)
        self.stacked_widget.addWidget(self.play_count_view)

        self.replace_file_view = ReplaceFileView(self)
        self.replace_file_view.notify_status.connect(self._show_status_message)
        self.replace_file_view.open_history_session_requested.connect(self.open_history_session)
        self.stacked_widget.addWidget(self.replace_file_view)

        self.analytics_view = AnalyticsView(self)
        self.analytics_view.notify_status.connect(self._show_status_message)
        self.analytics_view.open_history_session_requested.connect(self.open_history_session)
        self.analytics_view.open_playlist_requested.connect(self.open_playlist)
        self.analytics_view.open_tag_requested.connect(self.open_tag)
        self.analytics_view.replace_file_requested.connect(self.open_replace_file_for_track)
        self.stacked_widget.addWidget(self.analytics_view)

        self.stores_view = StoresView(self)
        self.stores_view.notify_status.connect(self._show_status_message)
        self.stores_view.open_tracks_by_store.connect(self.open_tracks_filtered_by_store)
        self.stacked_widget.addWidget(self.stores_view)

        self.tracks_view.replace_file_requested.connect(self.open_replace_file_for_track)
        self.history_view.replace_file_requested.connect(self.open_replace_file_for_track)
        self.play_count_view.replace_file_requested.connect(self.open_replace_file_for_track)

        # Database save signals -> trigger cloud sync
        self.tracks_view.db_saved.connect(self._on_db_saved)
        self.playlists_view.db_saved.connect(self._on_db_saved)
        self.tags_view.db_saved.connect(self._on_db_saved)
        self.history_view.db_saved.connect(self._on_db_saved)
        self.play_count_view.db_saved.connect(self._on_db_saved)
        self.replace_file_view.db_saved.connect(self._on_db_saved)
        self.analytics_view.db_saved.connect(self._on_db_saved)

        self.info_view = InfoView(self)
        self.stacked_widget.addWidget(self.info_view)

        body_layout.addWidget(self.stacked_widget, stretch=1)
        root_layout.addWidget(body_widget, stretch=1)

        # 3. Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Initializing Rekordbox Collection Manager...")

        # 4. Native Application Menu Bar
        self._setup_menu_bar()

    def _ensure_view_loaded(self, page_id: int) -> bool:
        """Lazily initialize a view with the active DB engine on first visit."""
        if self.engine is None or page_id not in self._uninitialized_views:
            return False
        self._uninitialized_views.discard(page_id)
        self._dirty_views.discard(page_id)
        if page_id == 0:
            self.tracks_view.set_engine(self.engine, total_tracks=self.total_tracks, db_path=self.db_path)
        elif page_id == 1:
            self.playlists_view.set_engine(self.engine, db_path=self.db_path)
        elif page_id == 2:
            self.tags_view.set_engine(self.engine, db_path=self.db_path)
        elif page_id == 3:
            self.history_view.set_data(self.engine, self.history_records, db_path=self.db_path)
        elif page_id == 4:
            self.play_count_view.set_engine(self.engine, db_path=self.db_path)
        elif page_id == 5:
            self.replace_file_view.set_engine(self.engine, db_path=self.db_path)
        elif page_id == 6:
            self.analytics_view.set_engine(self.engine, db_path=self.db_path)
        elif page_id == 7:
            self.stores_view.set_engine(self.engine, db_path=self.db_path)
        return True

    def _on_nav_clicked(self, page_id: int) -> None:
        curr = self.stacked_widget.currentIndex()
        if page_id != curr:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    if 0 <= curr < len(self.nav_buttons):
                        self.nav_buttons[curr].setChecked(True)
                    return

        just_loaded = self._ensure_view_loaded(page_id)

        if page_id == curr and not just_loaded:
            if page_id == 0 and hasattr(self.tracks_view, "reset_to_list"):
                self.tracks_view.reset_to_list()
                if hasattr(self.tracks_view, "refresh"):
                    self.tracks_view.refresh(preserve_scroll=False)
            elif page_id == 1 and hasattr(self.playlists_view, "reset_to_list"):
                self.playlists_view.reset_to_list()
            elif page_id == 2 and hasattr(self.tags_view, "reset_to_list"):
                self.tags_view.reset_to_list()
            elif page_id == 3 and hasattr(self.history_view, "reset_to_list"):
                self.history_view.reset_to_list()
            elif page_id == 4 and hasattr(self.play_count_view, "reset_to_list"):
                self.play_count_view.reset_to_list()
                if hasattr(self.play_count_view, "refresh"):
                    self.play_count_view.refresh(preserve_scroll=False)
            elif page_id == 7 and hasattr(self.stores_view, "refresh"):
                self.stores_view.refresh()

        # Refresh destination view if its database state is stale or on explicit reload
        if page_id == 0 and hasattr(self, "tracks_view"):
            if page_id in self._dirty_views:
                self.tracks_view.refresh(preserve_scroll=True)
                self._dirty_views.discard(0)
            elif not just_loaded and self.tracks_view.stack.currentIndex() == 1 and hasattr(self.tracks_view.detail_view, "reload_track"):
                if not self.tracks_view.detail_view.has_staged_changes():
                    self.tracks_view.detail_view.reload_track()
        elif page_id == 1 and hasattr(self, "playlists_view"):
            if not just_loaded:
                self.playlists_view.refresh(force_reload_tracks=True)
                self._dirty_views.discard(1)
            if is_turso_configured() and not is_rekordbox_running():
                self.trigger_sync(background=True, create_backup=False)
        elif page_id == 2 and hasattr(self, "tags_view"):
            if not just_loaded:
                self.tags_view.refresh(force_reload_tracks=True)
                self._dirty_views.discard(2)
        elif page_id == 4 and hasattr(self, "play_count_view"):
            if page_id in self._dirty_views:
                self.play_count_view.refresh(preserve_scroll=True)
                self._dirty_views.discard(4)
        elif page_id == 6 and hasattr(self, "analytics_view"):
            if page_id in self._dirty_views:
                self.analytics_view.refresh()
                self._dirty_views.discard(6)
        elif page_id == 7 and hasattr(self, "stores_view"):
            if page_id in self._dirty_views:
                self.stores_view.refresh()
                self._dirty_views.discard(7)

        self.stacked_widget.setCurrentIndex(page_id)

    def open_history_session(self, history_id: str) -> None:
        """Switch navigation to History tab and open the requested history session."""
        curr = self.stacked_widget.currentIndex()
        if curr != 3:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self._ensure_view_loaded(3)
        if self.nav_buttons and len(self.nav_buttons) > 3:
            self.nav_buttons[3].setChecked(True)
        self.stacked_widget.setCurrentIndex(3)
        self.history_view.open_session_by_id(history_id)

    def open_playlist(self, playlist_name_or_id: str) -> None:
        """Switch navigation to Playlists tab and select the requested playlist."""
        curr = self.stacked_widget.currentIndex()
        if curr != 1:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self._ensure_view_loaded(1)
        if self.nav_buttons and len(self.nav_buttons) > 1:
            self.nav_buttons[1].setChecked(True)
        self.stacked_widget.setCurrentIndex(1)
        self.playlists_view.open_playlist_by_id_or_name(playlist_name_or_id, force_reload=True)
        self._dirty_views.discard(1)

    def open_tag(self, tag_name_or_id: str) -> None:
        """Switch navigation to Tags tab and select the requested tag."""
        curr = self.stacked_widget.currentIndex()
        if curr != 2:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self._ensure_view_loaded(2)
        if self.nav_buttons and len(self.nav_buttons) > 2:
            self.nav_buttons[2].setChecked(True)
        self.stacked_widget.setCurrentIndex(2)
        self.tags_view.open_tag_by_id_or_name(tag_name_or_id, force_reload=True)
        self._dirty_views.discard(2)

    def open_replace_file_for_track(self, track_data: Dict[str, Any]) -> None:
        """Switch navigation to Replace File tab and preselect track."""
        curr = self.stacked_widget.currentIndex()
        if curr != 5:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self._ensure_view_loaded(5)
        if self.nav_buttons and len(self.nav_buttons) > 5:
            self.nav_buttons[5].setChecked(True)
        self.stacked_widget.setCurrentIndex(5)
        self.replace_file_view.preselect_track(track_data)

    def open_tracks_filtered_by_store(self, purchase_status: str, store_name: str) -> None:
        """Switch navigation to Tracks tab and apply store + purchase status filter."""
        curr = self.stacked_widget.currentIndex()
        if curr != 0:
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self._ensure_view_loaded(0)
        if self.nav_buttons and len(self.nav_buttons) > 0:
            self.nav_buttons[0].setChecked(True)
        self.stacked_widget.setCurrentIndex(0)
        self.tracks_view.navigate_to_store_filter(purchase_status, store_name)

    def toggle_sidebar(self) -> None:
        """Toggle sidebar between expanded and collapsed icon-only mode."""
        self.set_sidebar_collapsed(not self.is_sidebar_collapsed)

    def set_sidebar_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        """Set whether sidebar is collapsed to icon-only mode with smooth animation."""
        self.is_sidebar_collapsed = collapsed
        target_width = 60 if collapsed else 200
        start_width = self.sidebar_frame.width()

        if animate and self.isVisible():
            self.sidebar_anim.stop()

            if collapsed:
                # Prepare UI for closing: hide labels and switch to icons immediately
                # so the width can shrink with zero text layout reflow or clipping.
                self._apply_collapsed_ui()
            else:
                # Prepare UI for opening: update buttons, expand with icons first
                self.btn_collapse_sidebar.setText("◀")
                self.btn_collapse_sidebar.setToolTip("Collapse sidebar (Cmd+B / Ctrl+B)")

            self.sidebar_anim.setStartValue(start_width)
            self.sidebar_anim.setEndValue(target_width)
            self.sidebar_anim.start()
        else:
            self.sidebar_frame.setFixedWidth(target_width)
            if collapsed:
                self._apply_collapsed_ui()
            else:
                self._apply_expanded_ui()

    def _on_sidebar_anim_finished(self) -> None:
        """Finalize UI once animation completes."""
        target_width = 60 if self.is_sidebar_collapsed else 200
        self.sidebar_frame.setFixedWidth(target_width)

        if self.is_sidebar_collapsed:
            self._apply_collapsed_ui()
        else:
            self._apply_expanded_ui()

    def _apply_collapsed_ui(self) -> None:
        """Switch navigation to compact icon-only mode."""
        self.btn_collapse_sidebar.setText("▶")
        self.btn_collapse_sidebar.setToolTip("Expand sidebar (Cmd+B / Ctrl+B)")
        self.sidebar_section_label.setVisible(False)
        self.sidebar_header_layout.setContentsMargins(0, 2, 0, 4)
        self.sidebar_header_layout.setAlignment(self.btn_collapse_sidebar, Qt.AlignmentFlag.AlignCenter)
        self.app_ver.setVisible(False)

        for btn, item in zip(self.nav_buttons, self.nav_items):
            btn.setText(item["icon"])
            btn.setToolTip(item["title"])
            btn.setStyleSheet("text-align: center; padding: 11px 0px; font-size: 15px;")

    def _apply_expanded_ui(self) -> None:
        """Switch navigation to full expanded mode."""
        self.btn_collapse_sidebar.setText("◀")
        self.btn_collapse_sidebar.setToolTip("Collapse sidebar (Cmd+B / Ctrl+B)")
        self.sidebar_section_label.setVisible(True)
        self.sidebar_header_layout.setContentsMargins(14, 2, 8, 6)
        self.sidebar_header_layout.setAlignment(self.btn_collapse_sidebar, Qt.AlignmentFlag.AlignRight)
        self.app_ver.setVisible(True)

        for btn, item in zip(self.nav_buttons, self.nav_items):
            btn.setText(f"{item['icon']}  {item['title']}")
            btn.setToolTip(item["title"])
            btn.setStyleSheet("")

    def _check_rekordbox_status(self) -> None:
        """Periodic safety check to verify if Rekordbox application is running."""
        is_running = is_rekordbox_running()
        if is_running:
            self.safety_chip.setText("🔴 Rekordbox Running (Database Locked)")
            self.safety_chip.setObjectName("dangerBadge")
            self.safety_chip.setToolTip(
                "Rekordbox is open. Write actions are locked to prevent database corruption. "
                "Close Rekordbox (Cmd + Q) to safely commit changes."
            )
        else:
            self.safety_chip.setText("🟢 Rekordbox Closed (Safe)")
            self.safety_chip.setObjectName("safeBadge")
            self.safety_chip.setToolTip("Rekordbox is closed. Database modifications are safe to perform.")
        self.safety_chip.style().unpolish(self.safety_chip)
        self.safety_chip.style().polish(self.safety_chip)

    def _apply_db_badge(self, path: str) -> None:
        """Update header DB badge, tooltips, and window title for an active master.db path."""
        db_filename = os.path.basename(path)
        parent_dir = os.path.basename(os.path.dirname(path))
        safe_filename = html.escape(db_filename)
        safe_parent = html.escape(parent_dir)
        if safe_parent:
            display_html = (
                f'<span style="color: {COLOR_TEXT_MUTED}; font-size: 10px; font-weight: 700; letter-spacing: 0.5px;">DB</span>&nbsp;&nbsp;'
                f'<span style="color: {COLOR_TEXT_SECONDARY}; font-size: 11px;">{safe_parent}/</span>'
                f'<span style="color: {COLOR_TEXT_PRIMARY}; font-weight: 600; font-size: 11px;">{safe_filename}</span>'
            )
        else:
            display_html = (
                f'<span style="color: {COLOR_TEXT_MUTED}; font-size: 10px; font-weight: 700; letter-spacing: 0.5px;">DB</span>&nbsp;&nbsp;'
                f'<span style="color: {COLOR_TEXT_PRIMARY}; font-weight: 600; font-size: 11px;">{safe_filename}</span>'
            )

        self.db_icon_label.setPixmap(get_database_pixmap(COLOR_BLUE, size=14))
        self.db_label.setText(display_html)
        tip_text = f"Active Database:\n{path}"
        self.db_badge.setToolTip(tip_text)
        self.db_label.setToolTip(tip_text)

        self.setWindowTitle(f"Rekordbox Collection Manager — {db_filename}")
        if sys.platform == "darwin":
            try:
                self.setWindowFilePath(path)
            except Exception:
                pass

    def load_database(
        self,
        db_path: Optional[str] = None,
        *,
        post_restore_sync: bool = False,
    ) -> None:
        """Start background loader worker to open database."""
        if db_path and is_export_library_path(db_path):
            msg = (
                f"Cannot open '{os.path.basename(db_path)}':\n\n"
                "USB export (exportLibrary.db / OneLibrary) databases are not supported. "
                "Please select your primary Rekordbox desktop master.db database."
            )
            if self.engine is not None and self.db_path:
                self.status_bar.showMessage(
                    f"⚠️ Blocked unsupported {os.path.basename(db_path)}; kept {os.path.basename(self.db_path)}.",
                    5000,
                )
                QMessageBox.warning(
                    self,
                    "Unsupported Database",
                    f"{msg}\n\nYour currently loaded master.db remains active.",
                )
            else:
                self.setWindowTitle("Rekordbox Collection Manager")
                self.status_bar.showMessage(f"❌ Unsupported database: {os.path.basename(db_path)}")
                self.db_icon_label.setPixmap(get_database_pixmap(COLOR_RED, size=14))
                self.db_label.setText(
                    f'<span style="color: {COLOR_RED}; font-size: 11px; font-weight: 500;">DB Error</span>'
                )
                self.db_badge.setToolTip(f"Unsupported Database:\n{msg}")
                self.db_label.setToolTip(f"Unsupported Database:\n{msg}")
                QMessageBox.warning(self, "Unsupported Database", msg)
            return

        self.status_bar.showMessage("Opening Rekordbox database...")
        self.db_icon_label.setPixmap(get_database_pixmap(COLOR_AMBER, size=14))
        self.db_label.setText(
            f'<span style="color: {COLOR_AMBER}; font-size: 11px; font-weight: 500;">Connecting...</span>'
        )
        self.db_badge.setToolTip("Connecting to Rekordbox database...")
        self.db_label.setToolTip("Connecting to Rekordbox database...")

        if self._db_loader and self._db_loader.isRunning():
            stop_worker(self._db_loader, wait_ms=200)

        loader = DatabaseLoaderWorker(db_path, parent=None)
        self._db_loader = loader
        loader.success.connect(
            lambda engine, path, records, total, w=loader, prs=post_restore_sync: self._on_loader_success(
                w, engine, path, records, total, post_restore_sync=prs
            )
        )
        loader.error.connect(lambda err, w=loader: self._on_loader_error(w, err))
        loader.finished.connect(lambda w=loader: self._on_loader_finished(w))
        loader.start()

    def _on_loader_success(
        self,
        worker: DatabaseLoaderWorker,
        engine: Engine,
        path: str,
        history_records: List[Dict[str, Any]],
        total_tracks: int,
        *,
        post_restore_sync: bool = False,
    ) -> None:
        if self._db_loader is not worker:
            try:
                engine.dispose()
            except Exception:
                pass
            return
        self._on_db_loaded(
            engine,
            path,
            history_records,
            total_tracks,
            post_restore_sync=post_restore_sync,
        )

    def _on_loader_error(self, worker: DatabaseLoaderWorker, err_msg: str) -> None:
        if self._db_loader is not worker:
            return
        self._on_db_error(err_msg)

    def _on_loader_finished(self, worker: DatabaseLoaderWorker) -> None:
        if self._db_loader is worker:
            self._db_loader = None

    def _on_db_loaded(
        self,
        engine: Engine,
        path: str,
        history_records: List[Dict[str, Any]],
        total_tracks: int,
        *,
        post_restore_sync: bool = False,
    ) -> None:
        if self.engine is not None and self.engine is not engine:
            try:
                self.engine.dispose()
            except Exception:
                pass
        self.engine = engine
        self.db_path = path
        self.history_records = history_records
        self.total_tracks = total_tracks

        self._apply_db_badge(path)

        # Populate only the currently visible view immediately; defer hidden tabs until first visit
        self._dirty_views.clear()
        self._uninitialized_views = {0, 1, 2, 3, 4, 5, 6, 7}
        self._ensure_view_loaded(self.stacked_widget.currentIndex())

        active_hist = sum(1 for r in history_records if not r.get("is_deleted"))
        del_hist = sum(1 for r in history_records if r.get("is_deleted"))
        del_hist_str = f" ({del_hist} deleted)" if del_hist > 0 else ""

        self.info_view.set_info({
            "Database File": path,
            "Database Format": "Rekordbox master.db",
            "History Sessions Loaded": f"{active_hist}{del_hist_str}",
            "Total Collection Tracks": total_tracks,
            "Database File Size": f"{os.path.getsize(path) / (1024 * 1024):.2f} MB" if os.path.exists(path) else "N/A",
            "Last Loaded At": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })

        self.status_bar.showMessage(
            f"Database loaded: {active_hist} history sessions{del_hist_str}, {total_tracks} tracks.",
            5000,
        )

        # Trigger cloud sync after restore or initial load (DB loader already reconciled unbound playlist)
        if post_restore_sync:
            self._initial_sync_done = True
            self._skip_next_reconcile = True
            self.trigger_sync(background=True, create_backup=False)
        elif not self._initial_sync_done:
            self._initial_sync_done = True
            self._skip_next_reconcile = True
            self.trigger_sync(background=True, create_backup=True)

    def _on_db_error(self, err_msg: str) -> None:
        if self.engine is not None and self.db_path:
            self._apply_db_badge(self.db_path)
            self.status_bar.showMessage(
                f"⚠️ Database switch failed; kept {os.path.basename(self.db_path)}.",
                5000,
            )
            QMessageBox.warning(
                self,
                "Database Connection Error",
                f"Could not open selected database:\n\n{err_msg}\n\n"
                "Your currently loaded master.db remains active.",
            )
            return

        self.setWindowTitle("Rekordbox Collection Manager")
        self.status_bar.showMessage(f"❌ Database load error: {err_msg}")
        self.db_icon_label.setPixmap(get_database_pixmap(COLOR_RED, size=14))
        self.db_label.setText(
            f'<span style="color: {COLOR_RED}; font-size: 11px; font-weight: 500;">DB Error</span>'
        )
        tip_error = f"Database Error:\n{err_msg}"
        self.db_badge.setToolTip(tip_error)
        self.db_label.setToolTip(tip_error)
        QMessageBox.critical(
            self,
            "Database Connection Error",
            f"Could not open Rekordbox database:\n\n{err_msg}\n\n"
            "Please check that Rekordbox is closed and the path is valid.",
        )

    def _on_browse_db(self) -> None:
        """Prompt user to choose a database file."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Rekordbox master.db",
            os.path.expanduser("~"),
            "Rekordbox Database (*.db);;All Files (*)",
        )
        if not file_path:
            return
        if not is_export_library_path(file_path):
            curr_widget = self.stacked_widget.currentWidget()
            if curr_widget and hasattr(curr_widget, "confirm_unsaved_changes"):
                if not curr_widget.confirm_unsaved_changes():
                    return
        self.load_database(file_path)

    def _setup_menu_bar(self) -> None:
        """Set up native application menu bar (Database & View menus)."""
        menu_bar = self.menuBar()

        # --- 1. Database Menu ---
        db_menu = menu_bar.addMenu("&Database")

        act_switch_db = QAction("📁 Switch Database...", self)
        act_switch_db.setShortcut(QKeySequence.StandardKey.Open)
        act_switch_db.triggered.connect(self._on_browse_db)
        db_menu.addAction(act_switch_db)

        act_reload_db = QAction("🔄 Reload Database", self)
        act_reload_db.setShortcut(QKeySequence.StandardKey.Refresh)
        act_reload_db.triggered.connect(lambda: self.load_database(self.db_path))
        db_menu.addAction(act_reload_db)

        db_menu.addSeparator()

        act_backup = QAction("📦 Create Backup...", self)
        act_backup.setShortcut(QKeySequence("Ctrl+Shift+B"))
        act_backup.triggered.connect(self._on_quick_backup)
        db_menu.addAction(act_backup)

        act_restore = QAction("📥 Restore from Backup...", self)
        act_restore.triggered.connect(self._on_open_restore_dialog)
        db_menu.addAction(act_restore)

        db_menu.addSeparator()

        act_sync = QAction("☁️ Sync with Turso Cloud", self)
        act_sync.setShortcut(QKeySequence("Ctrl+Shift+S"))
        act_sync.triggered.connect(lambda: self.trigger_sync(background=True, create_backup=True, force=True))
        db_menu.addAction(act_sync)

        db_menu.addSeparator()

        act_reveal_db = QAction("📂 Reveal Database in Finder", self)
        act_reveal_db.triggered.connect(self._on_reveal_db_in_finder)
        db_menu.addAction(act_reveal_db)

        act_reveal_backups = QAction("🗂️ Reveal Backups in Finder", self)
        act_reveal_backups.triggered.connect(self._on_reveal_backups_in_finder)
        db_menu.addAction(act_reveal_backups)

    def _switch_to_tab(self, index: int) -> None:
        """Switch navigation to tab by index."""
        if 0 <= index < len(self.nav_buttons):
            self.nav_buttons[index].setChecked(True)
            self._on_nav_clicked(index)

    def _on_quick_backup(self) -> None:
        """Create a quick timestamped backup in ~/Music/rekordbox/Backups asynchronously."""
        if not self.db_path or not os.path.exists(self.db_path):
            QMessageBox.warning(self, "Backup Warning", "No valid database is currently open to back up.")
            return

        if self._backup_worker and self._backup_worker.isRunning():
            return

        self.backup_btn.setEnabled(False)
        self.backup_btn.setText("⏳ Backing up...")
        self.status_bar.showMessage("⏳ Creating backup snapshot in ~/Music/rekordbox/Backups...", 0)

        self._backup_worker = BackupWorker(db_path=self.db_path, parent=self)
        self._backup_worker.success.connect(self._on_backup_success)
        self._backup_worker.error.connect(self._on_backup_error)
        self._backup_worker.start()

    def _on_backup_success(self, res: Dict[str, Any]) -> None:
        self.backup_btn.setEnabled(True)
        self.backup_btn.setText("📦 Quick Backup")
        self.status_bar.showMessage(f"✅ Backup created in: {res['backup_folder']}", 7000)
        ans = QMessageBox.information(
            self,
            "Backup Successful",
            f"Collection snapshot successfully created!\n\n"
            f"Type: {res['type']}\n"
            f"Folder: {res['backup_folder']}\n"
            f"Size: {res['db_size_formatted']}",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Open,
            QMessageBox.StandardButton.Ok,
        )
        if ans == QMessageBox.StandardButton.Open:
            self._on_reveal_backups_in_finder()

    def _on_backup_error(self, err_msg: str) -> None:
        self.backup_btn.setEnabled(True)
        self.backup_btn.setText("📦 Quick Backup")
        self.status_bar.showMessage(f"❌ Backup failed: {err_msg}", 7000)
        QMessageBox.critical(self, "Backup Failed", f"Failed to create backup:\n{err_msg}")

    def _on_open_restore_dialog(self) -> None:
        """Open guided Restore dialog."""
        dlg = RestoreDialog(parent=self, current_db_path=self.db_path)
        dlg.restore_completed.connect(self._on_restore_completed)
        dlg.exec()

    def _on_restore_completed(self, restored_path: str) -> None:
        """Handle completion of restore operation and reload database."""
        self.status_bar.showMessage("✅ Collection restored. Reloading database...", 6000)
        self.load_database(restored_path or self.db_path, post_restore_sync=True)

    def _on_reveal_db_in_finder(self) -> None:
        """Reveal active database file in system file manager (Finder / Explorer)."""
        if self.db_path and os.path.exists(self.db_path):
            reveal_in_file_manager(self.db_path)
        else:
            QMessageBox.warning(self, "Reveal in Finder", "Database file not found on disk.")

    def _on_reveal_backups_in_finder(self) -> None:
        """Open default Backups folder in system file manager (Finder / Explorer)."""
        backup_dir = get_default_backup_dir()
        backup_dir.mkdir(parents=True, exist_ok=True)
        open_in_folder(str(backup_dir))

    def _show_status_message(self, msg: str) -> None:
        self.status_bar.showMessage(msg, 5000)

    def _on_db_saved(self) -> None:
        """Trigger background cloud sync after database modifications and refresh data across views."""
        curr_page = self.stacked_widget.currentIndex()
        all_data_views = {0, 1, 2, 4, 6, 7}  # 0: Tracks, 1: Playlists, 2: Tags, 4: Play Counts, 6: Analytics, 7: Stores
        self._dirty_views.update(all_data_views - {curr_page})

        # Eagerly pre-refresh tracks view in background if already initialized and has no unsaved edits
        if (
            curr_page != 0
            and 0 not in self._uninitialized_views
            and hasattr(self, "tracks_view")
            and hasattr(self.tracks_view, "refresh")
        ):
            if not self.tracks_view.table.has_staged_changes():
                self.tracks_view.refresh(preserve_scroll=True)
                self._dirty_views.discard(0)

        self.trigger_sync(background=True, create_backup=True)

    def trigger_sync(
        self,
        background: bool = True,
        create_backup: bool = True,
        force: bool = False,
    ) -> None:
        """Trigger a Turso cloud sync cycle using the unified sync engine."""
        skip_reconcile = self._skip_next_reconcile
        self._skip_next_reconcile = False
        rb_running = is_rekordbox_running()

        turso_configured = is_turso_configured()

        # Reconcile πagged-Unbound on sync trigger if Rekordbox is closed.
        # When Turso is configured and running in background, SyncWorker already reconciles.
        if not skip_reconcile and not rb_running and self.engine:
            if background:
                if not turso_configured:
                    if self._reconcile_worker and self._reconcile_worker.isRunning():
                        stop_worker(self._reconcile_worker, wait_ms=50)
                    rec_worker = UnboundPlaylistReconcileWorker(
                        engine=self.engine,
                        force=force,
                        create_backup=False,
                        parent=None,
                    )
                    self._reconcile_worker = rec_worker
                    rec_worker.finished.connect(
                        lambda: setattr(self, "_reconcile_worker", None)
                        if self._reconcile_worker is rec_worker
                        else None
                    )
                    rec_worker.start()
            else:
                try:
                    from rekordbox_collection_manager.unbound_playlist import reconcile_unbound_playlist
                    reconcile_unbound_playlist(engine=self.engine, force=force, create_backup=False)
                except Exception:
                    pass

        if not turso_configured:
            return

        if rb_running:
            self.status_bar.showMessage("☁️ Cloud sync deferred: Rekordbox is currently running.", 5000)
            return

        if not self.db_path:
            return

        if background:
            if self._sync_worker and self._sync_worker.isRunning():
                self._sync_pending = True
                return

            self.status_bar.showMessage("☁️ Checking Turso cloud sync...", 0)
            worker = SyncWorker(
                db_path=self.db_path,
                engine=self.engine,
                force=force,
                create_backup=create_backup,
                parent=None,
            )
            self._sync_worker = worker
            worker.progress.connect(self._on_sync_progress)
            worker.success.connect(self._on_sync_success)
            worker.error.connect(self._on_sync_error)
            worker.finished.connect(lambda: self._on_sync_finished(worker))
            worker.start()
        else:
            try:
                run_sync_cycle(
                    db_path=self.db_path,
                    engine=self.engine,
                    force=force,
                    create_backup=create_backup,
                )
            except Exception as e:
                logger.error("Error during cloud sync: %s", e)

    def _on_sync_progress(self, stage: str, current: int, total: int) -> None:
        if total > 0:
            pct = int((current / total) * 100)
            stage_name = stage.replace("_", " ")
            self.status_bar.showMessage(f"☁️ Syncing {stage_name} to cloud... {pct}% ({current}/{total})", 0)
        else:
            self.status_bar.showMessage(f"☁️ Syncing {stage} to cloud...", 0)

    def _on_sync_success(self, res: SyncResult) -> None:
        if "no changes detected" in res.message or "up to date" in res.message:
            msg = "☁️ Turso cloud is up to date."
        else:
            msg = f"☁️ Turso cloud sync complete ({res.stats.get('tracks', 0)} tracks, {res.stats.get('playlists', 0)} playlists synced)."
        if res.applied_events > 0:
            msg += f" Ingested {res.applied_events} change(s) from mobile."
            self.load_database(self.db_path)
        self.status_bar.showMessage(msg, 6000)

    def _on_sync_error(self, err_msg: str) -> None:
        self.status_bar.showMessage(f"☁️ Cloud sync notice: {err_msg}", 5000)

    def _on_sync_finished(self, worker: SyncWorker) -> None:
        if self._sync_worker is worker:
            self._sync_worker = None
        if self._sync_pending:
            self._sync_pending = False
            self.trigger_sync(background=True, create_backup=False)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Safely terminate active background workers before closing."""
        # Prompt user if there are unsaved modifications in any view
        views = [
            getattr(self, "tags_view", None),
            getattr(self, "playlists_view", None),
            getattr(self, "tracks_view", None),
            getattr(self, "history_view", None),
            getattr(self, "play_count_view", None),
            getattr(self, "replace_file_view", None),
        ]
        for v in views:
            if v is not None and hasattr(v, "confirm_unsaved_changes"):
                if not v.confirm_unsaved_changes():
                    event.ignore()
                    return

        if hasattr(self, "safety_timer"):
            self.safety_timer.stop()

        # Stop background workers on all child views
        views = [
            getattr(self, "tags_view", None),
            getattr(self, "playlists_view", None),
            getattr(self, "tracks_view", None),
            getattr(self, "history_view", None),
            getattr(self, "play_count_view", None),
            getattr(self, "replace_file_view", None),
            getattr(self, "analytics_view", None),
            getattr(self, "stores_view", None),
        ]
        for v in views:
            if v is not None:
                if hasattr(v, "cleanup"):
                    try:
                        v.cleanup()
                    except Exception:
                        pass
                for attr in (
                    "active_loader_worker",
                    "active_tracks_worker",
                    "active_sort_worker",
                    "active_worker",
                    "active_history_worker",
                    "active_search_worker",
                    "active_batch_worker",
                    "search_worker",
                    "inspect_worker",
                    "replace_worker",
                    "merge_worker",
                    "_worker",
                ):
                    w = getattr(v, attr, None)
                    if w is not None:
                        stop_worker(w, wait_ms=50)

                detail = getattr(v, "detail_view", None) or getattr(v, "track_detail_view", None)
                if detail is not None:
                    if hasattr(detail, "cleanup"):
                        try:
                            detail.cleanup()
                        except Exception:
                            pass
                    w = getattr(detail, "active_worker", None)
                    if w is not None:
                        stop_worker(w, wait_ms=50)

        if self._db_loader:
            stop_worker(self._db_loader, wait_ms=50)
            self._db_loader = None
        if self._backup_worker:
            stop_worker(self._backup_worker, wait_ms=50)
            self._backup_worker = None
        if self._sync_worker:
            stop_worker(self._sync_worker, wait_ms=50)
            self._sync_worker = None
        if self._reconcile_worker:
            stop_worker(self._reconcile_worker, wait_ms=50)
            self._reconcile_worker = None

        # Auto-reconcile πagged-Unbound on close if Rekordbox is not running
        try:
            from rekordbox_collection_manager.utils import is_rekordbox_running
            if not is_rekordbox_running() and self.engine:
                from rekordbox_collection_manager.unbound_playlist import reconcile_unbound_playlist
                reconcile_unbound_playlist(engine=self.engine, force=True, create_backup=False)
        except Exception:
            pass

        wait_for_retired_workers(timeout_ms=500)
        super().closeEvent(event)
