"""Unit tests for Turso Cloud Sync Engine, Daemon, and Custom Manager GUI integration."""

import os
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, text

from rekordbox_collection_manager.turso_sync import (
    SyncResult,
    TursoQueryResult,
    is_turso_configured,
    run_sync_cycle,
)
from rekordbox_collection_manager.gui.workers import SyncWorker


def test_sync_result_truthiness_and_attributes():
    res_ok = SyncResult(success=True, applied_events=3, stats={"tracks": 10}, message="OK")
    assert bool(res_ok) is True
    assert res_ok.success is True
    assert res_ok.applied_events == 3
    assert res_ok.stats == {"tracks": 10}
    assert res_ok.message == "OK"
    assert "success=True" in repr(res_ok)

    res_fail = SyncResult(success=False, applied_events=0, message="Failed")
    assert bool(res_fail) is False
    assert res_fail.success is False
    assert res_fail.applied_events == 0


def test_is_turso_configured(monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", "https://my-test-db.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "secret-token")
    assert is_turso_configured() is True

    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    # Patch get_turso_credentials to simulate missing credentials
    with patch("rekordbox_collection_manager.turso_sync.get_turso_credentials", side_effect=ValueError("No credentials")):
        assert is_turso_configured() is False


def test_run_sync_cycle_unconfigured(monkeypatch):
    with patch("rekordbox_collection_manager.turso_sync.is_turso_configured", return_value=False):
        res = run_sync_cycle()
        assert bool(res) is False
        assert "not configured" in res.message


def test_run_sync_cycle_rekordbox_running():
    with patch("rekordbox_collection_manager.turso_sync.is_turso_configured", return_value=True), \
         patch("rekordbox_collection_manager.turso_sync.is_rekordbox_running", return_value=True):
        res = run_sync_cycle(force=False)
        assert bool(res) is False
        assert "Rekordbox is currently running" in res.message

        # With force=True, it proceeds beyond the running check
        with patch("rekordbox_collection_manager.turso_sync.create_turso_client") as mock_client:
            mock_client.side_effect = RuntimeError("Stop execution here")
            res_forced = run_sync_cycle(force=True, db_path="/nonexistent/path/db.db")
            # Fails on db path or connection, not on rekordbox running check
            assert "Rekordbox is currently running" not in res_forced.message


def test_run_sync_cycle_full_success(tmp_path):
    fake_db = tmp_path / "master.db"
    fake_db.touch()

    mock_client = MagicMock()
    mock_stats = {"tracks": 42, "playlists": 5, "tags": 12}

    engine = create_engine(f"sqlite:///{fake_db}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, Title TEXT);"))
        conn.execute(text("INSERT INTO djmdContent (ID, Title) VALUES ('1', 'Test Track');"))

    with patch("rekordbox_collection_manager.turso_sync.is_turso_configured", return_value=True), \
         patch("rekordbox_collection_manager.turso_sync.is_rekordbox_running", return_value=False), \
         patch("rekordbox_collection_manager.turso_sync.create_turso_client", return_value=mock_client), \
         patch("rekordbox_collection_manager.turso_sync._get_sync_state_path", return_value=str(tmp_path / "sync_state.json")), \
         patch("rekordbox_collection_manager.turso_sync.create_database_backup", return_value={"backup_folder": str(tmp_path / "backups")}) as mock_backup, \
         patch("rekordbox_collection_manager.turso_sync.apply_changelog_events", return_value=2) as mock_apply, \
         patch("rekordbox_collection_manager.turso_sync.export_collection_to_turso", return_value=mock_stats) as mock_export:

        res = run_sync_cycle(db_path=str(fake_db), engine=engine, create_backup=True)

        assert res.success is True
        assert res.applied_events == 2
        assert res.stats == mock_stats
        mock_backup.assert_called_once()
        mock_apply.assert_called_once()
        mock_export.assert_called_once()


os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication

def get_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_sync_worker_thread(tmp_path):
    get_qapp()
    fake_db = tmp_path / "master.db"
    fake_db.touch()

    worker = SyncWorker(db_path=str(fake_db), force=False, create_backup=False)

    received_results = []
    received_errors = []

    worker.success.connect(lambda res: received_results.append(res))
    worker.error.connect(lambda err: received_errors.append(err))

    fake_result = SyncResult(success=True, applied_events=1, stats={"tracks": 10}, message="OK")

    with patch("rekordbox_collection_manager.turso_sync.run_sync_cycle", return_value=fake_result):
        worker.run()

    assert len(received_results) == 1
    assert received_results[0].success is True
    assert received_results[0].applied_events == 1
    assert len(received_errors) == 0


def test_views_have_db_saved_signals():
    get_qapp()
    from rekordbox_collection_manager.gui.history_view import HistoryView
    from rekordbox_collection_manager.gui.play_count_view import PlayCountView
    from rekordbox_collection_manager.gui.playlists_view import PlaylistsView
    from rekordbox_collection_manager.gui.replace_file_view import ReplaceFileView
    from rekordbox_collection_manager.gui.tags_view import TagsView
    from rekordbox_collection_manager.gui.track_detail_view import TrackDetailView
    from rekordbox_collection_manager.gui.tracks_view import TracksView

    hv = HistoryView()
    pv = PlaylistsView()
    tv = TagsView()
    trv = TracksView()
    pcv = PlayCountView()
    rfv = ReplaceFileView()
    tdv = TrackDetailView()

    assert hasattr(hv, "db_saved")
    assert hasattr(pv, "db_saved")
    assert hasattr(tv, "db_saved")
    assert hasattr(trv, "db_saved")
    assert hasattr(pcv, "db_saved")
    assert hasattr(rfv, "db_saved")
    assert hasattr(tdv, "db_saved")


def test_main_window_sync_triggers(tmp_path):
    get_qapp()
    from rekordbox_collection_manager.gui.main_window import MainWindow

    fake_db = tmp_path / "master.db"
    fake_db.touch()

    with patch.object(MainWindow, "load_database"), \
         patch("rekordbox_collection_manager.gui.main_window.is_turso_configured", return_value=True), \
         patch("rekordbox_collection_manager.gui.main_window.is_rekordbox_running", return_value=False):

        window = MainWindow(initial_db_path=str(fake_db))

        with patch.object(window, "trigger_sync") as mock_trigger:
            window._on_db_saved()
            mock_trigger.assert_called_once_with(background=True, create_backup=True)

        # Test initial load triggers sync
        window._initial_sync_done = False
        with patch.object(window, "trigger_sync") as mock_trigger:
            window._on_db_loaded(
                engine=create_engine("sqlite:///:memory:"),
                path=str(fake_db),
                history_records=[],
                total_tracks=10,
            )
            assert window._initial_sync_done is True
            mock_trigger.assert_called_once_with(background=True, create_backup=True)

        # Test closeEvent terminates active workers cleanly
        from PySide6.QtGui import QCloseEvent
        window.closeEvent(QCloseEvent())


def test_apply_changelog_events_play_count_and_reorder(tmp_path):
    from rekordbox_collection_manager.turso_sync import apply_changelog_events, TursoQueryResult
    import json

    db_file = tmp_path / "test_events.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID TEXT PRIMARY KEY,
                Title TEXT,
                Rating INTEGER,
                DJPlayCount INTEGER,
                Commnt TEXT,
                updated_at TEXT
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdContent (ID, Title, Rating, DJPlayCount, Commnt)
            VALUES ('t1', 'Track 1', 0, 5, '');
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID TEXT PRIMARY KEY,
                PlaylistID TEXT,
                ContentID TEXT,
                TrackNo INTEGER,
                created_at TEXT,
                updated_at TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo)
            VALUES 
                ('sp1', 'pl1', 't1', 1),
                ('sp2', 'pl1', 't2', 2);
        """))

    events = [
        # Event 1: UPDATE_TRACK with dj_play_count
        {
            "id": "e1",
            "action": "UPDATE_TRACK",
            "payload": json.dumps({"track_id": "t1", "rating": 4, "dj_play_count": 8, "comment": "Peak time"}),
        },
        # Event 2: UPDATE_PLAY_COUNT
        {
            "id": "e2",
            "action": "UPDATE_PLAY_COUNT",
            "payload": json.dumps({"track_id": "t1", "count": 12}),
        },
        # Event 3: UPDATE_PLAYLIST_ORDER
        {
            "id": "e3",
            "action": "UPDATE_PLAYLIST_ORDER",
            "payload": json.dumps({"playlist_id": "pl1", "track_ids": ["t2", "t1"]}),
        },
    ]

    mock_client = MagicMock()
    # Mock return for SELECT id, action, payload FROM changelog_events
    rows = [[e["id"], e["action"], e["payload"]] for e in events]
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 3

    with engine.connect() as conn:
        track = conn.execute(text("SELECT DJPlayCount, Rating, Commnt FROM djmdContent WHERE ID = 't1';")).fetchone()
        assert track[0] == 12
        assert track[1] == 4
        assert track[2] == "Peak time"

        pl_t2 = conn.execute(text("SELECT TrackNo FROM djmdSongPlaylist WHERE PlaylistID = 'pl1' AND ContentID = 't2';")).scalar()
        pl_t1 = conn.execute(text("SELECT TrackNo FROM djmdSongPlaylist WHERE PlaylistID = 'pl1' AND ContentID = 't1';")).scalar()
        assert pl_t2 == 1
        assert pl_t1 == 2


def test_build_multi_row_insert():
    from rekordbox_collection_manager.turso_sync import _build_multi_row_insert

    # Empty rows
    sql, params = _build_multi_row_insert("test_tbl", ["a", "b"], [])
    assert sql == ""
    assert params == []

    # Multiple rows
    sql, params = _build_multi_row_insert("tracks", ["id", "title"], [["1", "Track 1"], ["2", "Track 2"]])
    assert sql == "INSERT OR REPLACE INTO tracks (id, title) VALUES (?, ?), (?, ?);"
    assert params == ["1", "Track 1", "2", "Track 2"]


def test_sync_state_cache(tmp_path, monkeypatch):
    from rekordbox_collection_manager.turso_sync import get_last_sync_state, save_sync_state

    cache_file = tmp_path / "sync_state.json"
    monkeypatch.setattr("rekordbox_collection_manager.turso_sync._get_sync_state_path", lambda: str(cache_file))

    assert get_last_sync_state() == {}

    test_db = tmp_path / "master.db"
    test_db.write_text("dummy")

    stats = {"tracks": 100, "playlists": 5}
    save_sync_state(str(test_db), stats)

    state = get_last_sync_state()
    assert state.get("db_path") == str(test_db.resolve())
    assert state.get("stats") == stats
    assert state.get("db_size") == len("dummy")


def test_run_sync_cycle_skips_when_up_to_date(tmp_path, monkeypatch):
    fake_db = tmp_path / "master.db"
    fake_db.write_text("test database content")

    cache_file = tmp_path / "sync_state.json"
    monkeypatch.setattr("rekordbox_collection_manager.turso_sync._get_sync_state_path", lambda: str(cache_file))

    from rekordbox_collection_manager.turso_sync import save_sync_state
    mock_stats = {"tracks": 42, "playlists": 5}
    save_sync_state(str(fake_db), mock_stats)

    mock_client = MagicMock()
    # 0 pending changelog events
    mock_client.execute.return_value = TursoQueryResult(cols=["count"], rows=[(0,)])

    with patch("rekordbox_collection_manager.turso_sync.is_turso_configured", return_value=True), \
         patch("rekordbox_collection_manager.turso_sync.is_rekordbox_running", return_value=False), \
         patch("rekordbox_collection_manager.turso_sync.create_turso_client", return_value=mock_client), \
         patch("rekordbox_collection_manager.turso_sync.create_database_backup") as mock_backup, \
         patch("rekordbox_collection_manager.turso_sync.apply_changelog_events") as mock_apply, \
         patch("rekordbox_collection_manager.turso_sync.export_collection_to_turso") as mock_export:

        res = run_sync_cycle(db_path=str(fake_db), force=False, create_backup=True)

        assert res.success is True
        assert "no changes detected" in res.message
        assert res.stats == mock_stats
        # Neither backup nor apply nor export should be called when up-to-date!
        mock_backup.assert_not_called()
        mock_apply.assert_not_called()
        mock_export.assert_not_called()


def test_sync_worker_progress_signal(tmp_path):
    get_qapp()
    worker = SyncWorker(db_path=str(tmp_path / "master.db"))

    progress_calls = []
    worker.progress.connect(lambda stage, curr, tot: progress_calls.append((stage, curr, tot)))

    mock_result = SyncResult(success=True, stats={"tracks": 10}, message="OK")

    def fake_run_sync_cycle(**kwargs):
        cb = kwargs.get("progress_cb")
        if cb:
            cb("tracks", 5, 10)
            cb("tracks", 10, 10)
        return mock_result

    with patch("rekordbox_collection_manager.turso_sync.run_sync_cycle", side_effect=fake_run_sync_cycle):
        worker.run()

    assert len(progress_calls) == 2
    assert progress_calls[0] == ("tracks", 5, 10)
    assert progress_calls[1] == ("tracks", 10, 10)


def test_apply_changelog_create_history_session(tmp_path):
    import json
    fake_db = tmp_path / "master.db"
    engine = create_engine(f"sqlite:///{fake_db}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdHistory (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER,
                ParentID VARCHAR(255),
                DateCreated VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongHistory (
                ID VARCHAR(255) PRIMARY KEY,
                HistoryID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                DJPlayCount INTEGER DEFAULT 5,
                updated_at DATETIME,
                rb_local_deleted TINYINT(1) DEFAULT 0
            );
        """))
        conn.execute(text("INSERT INTO djmdContent (ID, Title, DJPlayCount) VALUES ('c1', 'Track 1', 3);"))
        conn.execute(text("INSERT INTO djmdContent (ID, Title, DJPlayCount) VALUES ('c2', 'Track 2', 0);"))

    mock_client = MagicMock()
    payload = {
        "session_id": "sess_test_101",
        "session_name": "HISTORY 2026-10-02 @ Fabric w Alex",
        "date_created": "2026-10-02 23:00:00",
        "location": "Fabric",
        "collaborators": "Alex",
        "increment_play_counts": True,
        "tracks": [
            {"track_id": "c1", "track_no": 1, "played_at": "2026-10-02 23:05:00"},
            {"track_id": "c2", "track_no": 2, "played_at": "2026-10-02 23:12:00"},
        ]
    }
    event_row = ("evt_1", "CREATE_HISTORY_SESSION", json.dumps(payload), "2026-10-02T23:30:00Z")
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[event_row]
    )

    from rekordbox_collection_manager.turso_sync import apply_changelog_events
    processed = apply_changelog_events(engine, mock_client)

    assert processed == 1

    with engine.connect() as conn:
        # Check folders created
        year_row = conn.execute(text("SELECT ID, ParentID, Attribute FROM djmdHistory WHERE ID = '2026';")).fetchone()
        assert year_row is not None
        assert year_row[1] == "root"
        assert year_row[2] == 1

        month_row = conn.execute(text("SELECT ID, ParentID, Attribute FROM djmdHistory WHERE ID = '202610';")).fetchone()
        assert month_row is not None
        assert month_row[1] == "2026"
        assert month_row[2] == 1

        import uuid as uuid_mod
        from rekordbox_collection_manager.utils import (
            REKORDBOX_INT32_ID_MAX,
            REKORDBOX_INT32_ID_MIN,
            is_valid_rekordbox_numeric_id,
        )

        # Check session created with positive 32-bit numeric ID and UUIDv4
        sess_row = conn.execute(
            text("SELECT ID, Name, ParentID, Attribute, UUID, rb_data_status FROM djmdHistory WHERE Attribute = 0;")
        ).fetchone()
        assert sess_row is not None
        sess_id = str(sess_row[0])
        assert is_valid_rekordbox_numeric_id(sess_id)
        assert REKORDBOX_INT32_ID_MIN <= int(sess_id) <= REKORDBOX_INT32_ID_MAX
        assert sess_row[1] == "HISTORY 2026-10-02 @ Fabric w Alex"
        assert sess_row[2] == "202610"
        assert sess_row[3] == 0
        assert uuid_mod.UUID(str(sess_row[4])).version == 4
        assert sess_row[5] == 0

        # Check tracks inserted in djmdSongHistory with UUIDv4 in ID and UUID
        songs = conn.execute(
            text("SELECT ID, HistoryID, ContentID, TrackNo, UUID, rb_data_status FROM djmdSongHistory WHERE HistoryID = :hid ORDER BY TrackNo ASC;"),
            {"hid": sess_id},
        ).fetchall()
        assert len(songs) == 2
        for song in songs:
            assert uuid_mod.UUID(str(song[0])).version == 4
            assert uuid_mod.UUID(str(song[4])).version == 4
            assert song[5] == 0
        assert songs[0][2] == "c1"
        assert songs[0][3] == 1
        assert songs[1][2] == "c2"
        assert songs[1][3] == 2

        # Check play counts incremented
        c1_count = conn.execute(text("SELECT DJPlayCount FROM djmdContent WHERE ID = 'c1';")).scalar()
        c2_count = conn.execute(text("SELECT DJPlayCount FROM djmdContent WHERE ID = 'c2';")).scalar()
        assert c1_count == 4  # 3 + 1
        assert c2_count == 1  # 0 + 1


def test_export_prunes_unbound_playlist_tracks_in_turso(tmp_path):
    """Verify that export_collection_to_turso prunes πagged-Unbound playlist_tracks prior to upload."""
    from rekordbox_collection_manager.turso_sync import export_collection_to_turso
    from rekordbox_collection_manager.unbound_playlist import UNBOUND_PLAYLIST_NAME

    db_path = tmp_path / "master.db"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            text("""
                CREATE TABLE djmdPlaylist (
                    ID VARCHAR(255) PRIMARY KEY,
                    Seq INTEGER,
                    Name VARCHAR(255),
                    Attribute INTEGER DEFAULT 0,
                    ParentID VARCHAR(255),
                    SmartList TEXT,
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("""
                CREATE TABLE djmdSongPlaylist (
                    ID VARCHAR(255) PRIMARY KEY,
                    PlaylistID VARCHAR(255),
                    ContentID VARCHAR(255),
                    TrackNo INTEGER,
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    SrcArtistName VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('c1', 'Track 1', 'Artist 1', 0);")
        )
        conn.execute(
            text("""
                INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted)
                VALUES ('pl_unbound_99', 99, :name, 0, 'root', 0);
            """),
            {"name": UNBOUND_PLAYLIST_NAME},
        )
        conn.execute(
            text("""
                INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted)
                VALUES ('sp_u1', 'pl_unbound_99', 'c1', 1, 0);
            """)
        )

    mock_client = MagicMock()
    executed_statements = []

    def fake_execute(stmt, params=None):
        executed_statements.append(stmt)
        return TursoQueryResult(cols=[], rows=[])

    mock_client.execute.side_effect = fake_execute

    export_collection_to_turso(engine, mock_client)

    # Verify that DELETE FROM playlist_tracks WHERE playlist_id = 'pl_unbound_99' was executed
    prune_stmt = "DELETE FROM playlist_tracks WHERE playlist_id = 'pl_unbound_99';"
    assert any(prune_stmt in stmt for stmt in executed_statements)


def test_export_excludes_cue_analysis_playlist():
    """Verify that export_collection_to_turso filters out Rekordbox 7 CUE Analysis Playlist."""
    from rekordbox_collection_manager.turso_sync import export_collection_to_turso

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    SrcArtistName VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("""
                CREATE TABLE djmdPlaylist (
                    ID VARCHAR(255) PRIMARY KEY,
                    Seq INTEGER,
                    Name VARCHAR(255),
                    Attribute INTEGER DEFAULT 0,
                    ParentID VARCHAR(255),
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("""
                CREATE TABLE djmdSongPlaylist (
                    ID VARCHAR(255) PRIMARY KEY,
                    PlaylistID VARCHAR(255),
                    ContentID VARCHAR(255),
                    TrackNo INTEGER,
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
        )
        conn.execute(
            text("INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('c1', 'Track 1', 'Artist 1', 0);")
        )
        conn.execute(
            text("""
                INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted)
                VALUES 
                    ('pl_real', 1, 'Real Playlist', 0, 'root', 0),
                    ('200000', 99, 'CUE Analysis Playlist', 0, 'root', 0);
            """)
        )
        conn.execute(
            text("""
                INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted)
                VALUES 
                    ('sp_real', 'pl_real', 'c1', 1, 0),
                    ('sp_cue', '200000', 'c1', 1, 0);
            """)
        )

    mock_client = MagicMock()
    executed_statements = []

    def fake_execute(stmt, params=None):
        executed_statements.append((stmt, params))
        return TursoQueryResult(cols=[], rows=[])

    mock_client.execute.side_effect = fake_execute

    export_collection_to_turso(engine, mock_client)

    # Check all executed statements and parameters
    for stmt, params in executed_statements:
        assert "200000" not in stmt
        assert "CUE Analysis Playlist" not in stmt
        if params:
            for p in params:
                assert p != "200000"
                assert p != "CUE Analysis Playlist"

    # Verify that Real Playlist WAS exported
    assert any("pl_real" in stmt or (params and "pl_real" in params) for stmt, params in executed_statements)


def test_run_sync_cycle_rejects_export_library_fail_fast():
    from rekordbox_collection_manager.turso_sync import run_sync_cycle

    with patch("rekordbox_collection_manager.turso_sync.is_turso_configured", return_value=True), \
         patch("rekordbox_collection_manager.turso_sync.is_rekordbox_running", return_value=False), \
         patch("rekordbox_collection_manager.turso_sync.create_turso_client") as mock_client, \
         patch("rekordbox_collection_manager.turso_sync.create_database_backup") as mock_backup:
        res = run_sync_cycle(db_path="/Volumes/USB/PIONEER/exportLibrary.db")

    assert res.success is False
    assert "master.db" in res.message
    mock_client.assert_not_called()
    mock_backup.assert_not_called()


def test_apply_changelog_create_playlist_enforces_int32_id_uuid_and_root_parent(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events
    from rekordbox_collection_manager.utils import (
        REKORDBOX_INT32_ID_MAX,
        REKORDBOX_INT32_ID_MIN,
        is_valid_rekordbox_numeric_id,
    )

    db_file = tmp_path / "test_create_playlist.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                Attribute INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        # Seed a uint32_max row to ensure MAX(CAST(ID AS INTEGER)) + 1 cannot overflow
        conn.execute(text("""
            INSERT INTO djmdPlaylist (ID, Name, ParentID, Seq, Attribute, rb_local_deleted)
            VALUES ('4294967295', 'Existing Max', 'root', 1, 0, 0);
        """))

    rows = [
        ("evt_pl1", "CREATE_PLAYLIST", json.dumps({"name": "Root None"}), "2026-10-02T10:00:00Z"),
        ("evt_pl2", "CREATE_PLAYLIST", json.dumps({"name": "Root Empty", "parent_id": ""}), "2026-10-02T10:01:00Z"),
        ("evt_pl3", "CREATE_PLAYLIST", json.dumps({"name": "Nested", "parent_id": "12345"}), "2026-10-02T10:02:00Z"),
    ]
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 3

    with engine.connect() as conn:
        created = conn.execute(
            text("SELECT ID, Name, ParentID, UUID, rb_data_status FROM djmdPlaylist WHERE ID != '4294967295' ORDER BY Name;")
        ).fetchall()
        assert len(created) == 3
        by_name = {r[1]: r for r in created}

        for name, expected_parent in [("Root None", "root"), ("Root Empty", "root"), ("Nested", "12345")]:
            pl_id, _, parent_id, uuid_val, data_status = by_name[name]
            assert is_valid_rekordbox_numeric_id(pl_id)
            assert REKORDBOX_INT32_ID_MIN <= int(pl_id) <= REKORDBOX_INT32_ID_MAX
            assert parent_id == expected_parent
            assert uuid_mod.UUID(str(uuid_val)).version == 4
            assert data_status == 0


def test_apply_changelog_add_to_playlist_and_set_track_tags_enforce_junction_uuids(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_junction_uuids.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongMyTag (
                ID VARCHAR(255) PRIMARY KEY,
                ContentID VARCHAR(255),
                MyTagID VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))

    rows = [
        ("evt_sp", "ADD_TO_PLAYLIST", json.dumps({"playlist_id": "1001", "track_id": "2001"}), "2026-10-02T10:00:00Z"),
        ("evt_st", "SET_TRACK_TAGS", json.dumps({"track_id": "2001", "tag_ids": ["3001", "3002"]}), "2026-10-02T10:01:00Z"),
    ]
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 2

    with engine.connect() as conn:
        sp_rows = conn.execute(text("SELECT ID, UUID, rb_data_status FROM djmdSongPlaylist;")).fetchall()
        assert len(sp_rows) == 1
        assert uuid_mod.UUID(str(sp_rows[0][0])).version == 4
        assert uuid_mod.UUID(str(sp_rows[0][1])).version == 4
        assert sp_rows[0][2] == 0

        smt_rows = conn.execute(text("SELECT ID, UUID, rb_data_status FROM djmdSongMyTag;")).fetchall()
        assert len(smt_rows) == 2
        for row in smt_rows:
            assert uuid_mod.UUID(str(row[0])).version == 4
            assert uuid_mod.UUID(str(row[1])).version == 4
            assert row[2] == 0


def test_apply_changelog_create_history_session_ios_uuid_and_replay_idempotency(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events
    from rekordbox_collection_manager.utils import (
        REKORDBOX_INT32_ID_MAX,
        REKORDBOX_INT32_ID_MIN,
        is_valid_rekordbox_numeric_id,
    )

    db_file = tmp_path / "test_history_ios_uuid.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdHistory (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER,
                ParentID VARCHAR(255),
                DateCreated VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongHistory (
                ID VARCHAR(255) PRIMARY KEY,
                HistoryID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                DJPlayCount INTEGER DEFAULT 0,
                updated_at DATETIME,
                rb_local_deleted TINYINT(1) DEFAULT 0
            );
        """))
        conn.execute(text("INSERT INTO djmdContent (ID, Title, DJPlayCount) VALUES ('c1', 'Track 1', 3);"))

    ios_uuid_upper = "550E8400-E29B-41D4-A716-446655440000"
    payload = {
        "session_id": ios_uuid_upper,
        "session_name": "HISTORY 2026-10-02 @ Club",
        "date_created": "2026-10-02 23:00:00",
        "increment_play_counts": True,
        "tracks": [{"track_id": "c1", "track_no": 1, "played_at": "2026-10-02 23:05:00"}],
    }
    rows = [
        ("evt_1", "CREATE_HISTORY_SESSION", json.dumps(payload), "2026-10-02T23:30:00Z"),
        ("evt_2", "CREATE_HISTORY_SESSION", json.dumps(payload), "2026-10-02T23:31:00Z"),
    ]
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 2

    with engine.connect() as conn:
        sessions = conn.execute(
            text("SELECT ID, UUID, rb_data_status FROM djmdHistory WHERE Attribute = 0;")
        ).fetchall()
        assert len(sessions) == 1
        sess_id, sess_uuid, sess_status = sessions[0]
        assert is_valid_rekordbox_numeric_id(sess_id)
        assert REKORDBOX_INT32_ID_MIN <= int(sess_id) <= REKORDBOX_INT32_ID_MAX
        assert sess_id != ios_uuid_upper
        assert sess_uuid == ios_uuid_upper.lower()
        assert sess_status == 0

        sh_rows = conn.execute(
            text("SELECT ID, HistoryID, UUID, rb_data_status FROM djmdSongHistory;")
        ).fetchall()
        assert len(sh_rows) == 1
        assert uuid_mod.UUID(str(sh_rows[0][0])).version == 4
        assert sh_rows[0][1] == sess_id
        assert uuid_mod.UUID(str(sh_rows[0][2])).version == 4
        assert sh_rows[0][3] == 0

        play_count = conn.execute(text("SELECT DJPlayCount FROM djmdContent WHERE ID = 'c1';")).scalar()
        assert play_count == 4


def test_apply_changelog_create_history_session_preserves_valid_numeric_session_id(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_history_numeric.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdHistory (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER,
                ParentID VARCHAR(255),
                DateCreated VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongHistory (
                ID VARCHAR(255) PRIMARY KEY,
                HistoryID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255)
            );
        """))

    payload = {
        "session_id": "1234567890",
        "session_name": "HISTORY 2026-10-03",
        "date_created": "2026-10-03 22:00:00",
        "increment_play_counts": False,
        "tracks": [],
    }
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[("evt_num", "CREATE_HISTORY_SESSION", json.dumps(payload), "2026-10-03T22:05:00Z")],
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 1

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT ID, UUID FROM djmdHistory WHERE Attribute = 0;")
        ).fetchone()
        assert row is not None
        assert row[0] == "1234567890"
        assert uuid_mod.UUID(str(row[1])).version == 4


def test_apply_changelog_add_to_playlist_idempotent_and_reactivates_soft_deleted(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_add_pl_dedup.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        # Seed a soft-deleted junction row with empty UUID and rb_data_status=2
        conn.execute(text("""
            INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, UUID, rb_data_status, rb_local_deleted)
            VALUES ('old-sp-id', '1001', '2001', 1, '', 2, 1);
        """))

    rows = [
        ("evt_1", "ADD_TO_PLAYLIST", json.dumps({"playlist_id": "1001", "track_id": "2001"}), "2026-10-02T10:00:00Z"),
        ("evt_2", "ADD_TO_PLAYLIST", json.dumps({"playlist_id": "1001", "track_id": "2001"}), "2026-10-02T10:01:00Z"),
        ("evt_3", "ADD_TO_PLAYLIST", json.dumps({"playlist_id": "1001", "track_id": "2002"}), "2026-10-02T10:02:00Z"),
    ]
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 3

    with engine.connect() as conn:
        sp_rows = conn.execute(
            text("SELECT ID, ContentID, TrackNo, UUID, rb_data_status, rb_local_deleted FROM djmdSongPlaylist ORDER BY TrackNo ASC;")
        ).fetchall()
        assert len(sp_rows) == 2

        # Reactivated row (2001)
        assert sp_rows[0][0] == "old-sp-id"
        assert sp_rows[0][1] == "2001"
        assert uuid_mod.UUID(str(sp_rows[0][3])).version == 4
        assert sp_rows[0][4] == 0
        assert sp_rows[0][5] == 0

        # Fresh row (2002)
        assert sp_rows[1][1] == "2002"
        assert sp_rows[1][2] == 2
        assert uuid_mod.UUID(str(sp_rows[1][0])).version == 4
        assert uuid_mod.UUID(str(sp_rows[1][3])).version == 4
        assert sp_rows[1][4] == 0
        assert sp_rows[1][5] == 0


def test_apply_changelog_create_playlist_normalizes_name_and_parent_validation(tmp_path):
    import json
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_pl_validation.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                Attribute INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))

    rows = [
        ("evt_ok1", "CREATE_PLAYLIST", json.dumps({"name": "  Trimmed  ", "parent_id": "ROOT"}), "2026-10-02T10:00:00Z"),
        ("evt_ok2", "CREATE_PLAYLIST", json.dumps({"name": "Top Label", "parent_id": "Root (Top-level)"}), "2026-10-02T10:01:00Z"),
        ("evt_bad1", "CREATE_PLAYLIST", json.dumps({"name": "   "}), "2026-10-02T10:02:00Z"),
        ("evt_bad2", "CREATE_PLAYLIST", json.dumps({"name": "Bad Parent", "parent_id": "not-a-numeric-id"}), "2026-10-02T10:03:00Z"),
    ]
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=rows,
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 2

    with engine.connect() as conn:
        created = conn.execute(
            text("SELECT Name, ParentID FROM djmdPlaylist ORDER BY Name;")
        ).fetchall()
        assert created == [("Top Label", "root"), ("Trimmed", "root")]


def test_apply_changelog_set_track_tags_reactivates_and_matches_signed_unsigned_ids(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_tags_react.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdSongMyTag (
                ID VARCHAR(255) PRIMARY KEY,
                ContentID VARCHAR(255),
                MyTagID VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted INTEGER DEFAULT 0,
                rb_local_synced INTEGER DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        # Signed 32-bit twin of '4294967196' is '-100'
        conn.execute(text("""
            INSERT INTO djmdSongMyTag (ID, ContentID, MyTagID, UUID, rb_data_status, rb_local_deleted)
            VALUES ('existing-smt', '2001', '-100', '', 2, 1);
        """))

    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[("evt_tag", "SET_TRACK_TAGS", json.dumps({"track_id": "2001", "tag_ids": ["4294967196"]}), "2026-10-02T10:00:00Z")],
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 1

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT ID, MyTagID, UUID, rb_data_status, rb_local_deleted FROM djmdSongMyTag;")
        ).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "existing-smt"
        assert rows[0][1] == "-100"
        assert uuid_mod.UUID(str(rows[0][2])).version == 4
        assert rows[0][3] == 0
        assert rows[0][4] == 0


def test_apply_changelog_create_history_session_folder_id_collision_generates_int32_id(tmp_path):
    import json
    import uuid as uuid_mod
    from rekordbox_collection_manager.turso_sync import apply_changelog_events
    from rekordbox_collection_manager.utils import (
        REKORDBOX_INT32_ID_MAX,
        REKORDBOX_INT32_ID_MIN,
        is_valid_rekordbox_numeric_id,
    )

    db_file = tmp_path / "test_history_folder_collision.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdHistory (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER,
                ParentID VARCHAR(255),
                DateCreated VARCHAR(255),
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongHistory (
                ID VARCHAR(255) PRIMARY KEY,
                HistoryID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                UUID VARCHAR(255),
                rb_data_status INTEGER DEFAULT -1,
                rb_local_data_status INTEGER DEFAULT 0,
                rb_local_deleted TINYINT(1) DEFAULT 0,
                rb_local_synced TINYINT(1) DEFAULT 0,
                created_at DATETIME,
                updated_at DATETIME
            );
        """))

    payload = {
        "session_id": "202610",
        "session_name": "HISTORY 2026-10-05",
        "date_created": "2026-10-05 23:00:00",
        "increment_play_counts": False,
        "tracks": [{"track_id": "c1", "track_no": 1, "played_at": "2026-10-05 23:05:00"}],
    }
    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[("evt_fcol", "CREATE_HISTORY_SESSION", json.dumps(payload), "2026-10-05T23:30:00Z")],
    )

    processed = apply_changelog_events(engine, mock_client)
    assert processed == 1

    with engine.connect() as conn:
        month_row = conn.execute(
            text("SELECT ID, Attribute FROM djmdHistory WHERE ID = '202610';")
        ).fetchone()
        assert month_row is not None
        assert month_row[1] == 1

        sess_row = conn.execute(
            text("SELECT ID, UUID, rb_data_status FROM djmdHistory WHERE Attribute = 0;")
        ).fetchone()
        assert sess_row is not None
        sess_id = str(sess_row[0])
        assert sess_id != "202610"
        assert is_valid_rekordbox_numeric_id(sess_id)
        assert REKORDBOX_INT32_ID_MIN <= int(sess_id) <= REKORDBOX_INT32_ID_MAX
        assert uuid_mod.UUID(str(sess_row[1])).version == 4
        assert sess_row[2] == 0

        sh_rows = conn.execute(
            text("SELECT ID, HistoryID, UUID, rb_data_status FROM djmdSongHistory;")
        ).fetchall()
        assert len(sh_rows) == 1
        assert sh_rows[0][1] == sess_id
        assert sh_rows[0][3] == 0


class _FakeTursoClient:
    """In-memory SQLite fake implementing the TursoHttpClient execute/batch contract."""

    def __init__(self):
        import sqlite3

        self.conn = sqlite3.connect(":memory:")
        self.executed = []

    def execute(self, sql, args=None):
        self.executed.append((sql, list(args) if args is not None else None))
        cur = self.conn.cursor()
        cur.execute(sql, args or [])
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall() if cur.description else []
        self.conn.commit()
        return TursoQueryResult(cols=cols, rows=rows)

    def batch(self, statements):
        for sql, args in statements:
            self.execute(sql, args)


def test_export_prunes_locally_deleted_and_replaced_playlists_and_tracks():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    # Seed remote Turso state with active, hard-deleted, soft-deleted, replaced, and system playlists
    for pid, name in [
        ("pl_keep", "Keep Playlist"),
        ("pl_hard_deleted", "Hard Deleted"),
        ("pl_soft_deleted", "Soft Deleted"),
        ("pl_old_id", "Replaced Old ID"),
        ("200000", "CUE Analysis Playlist"),
    ]:
        fake_client.execute(
            "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES (?, ?, 'root', 1, 0, 0, '');",
            [pid, name],
        )
        fake_client.execute(
            "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES (?, ?, 't1', 1);",
            [f"pt_{pid}", pid],
        )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER DEFAULT 0,
                ParentID VARCHAR(255),
                SmartList TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text(
            "INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('t1', 'Track 1', 'Artist 1', 0);"
        ))
        conn.execute(text("""
            INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted)
            VALUES
                ('pl_keep', 1, 'Keep Playlist', 0, 'root', 0),
                ('pl_new_id', 2, 'Replaced New ID', 0, 'root', 0),
                ('pl_soft_deleted', 3, 'Soft Deleted', 0, 'root', 1),
                ('200000', 4, 'CUE Analysis Playlist', 0, 'root', 0);
        """))
        conn.execute(text("""
            INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted)
            VALUES
                ('sp_keep', 'pl_keep', 't1', 1, 0),
                ('sp_new', 'pl_new_id', 't1', 1, 0);
        """))

    stats = export_collection_to_turso(engine, fake_client)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert remote_pl_ids == {"pl_keep", "pl_new_id"}
    assert remote_pt_pl_ids == {"pl_keep", "pl_new_id"}
    assert stats["pruned_playlists"] == 4


def test_export_prunes_orphaned_playlist_tracks_without_parent_playlist_row():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    fake_client.execute(
        "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES ('pl_keep', 'Keep', 'root', 1, 0, 0, '');"
    )
    fake_client.execute(
        "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES ('pt_keep', 'pl_keep', 't1', 1);"
    )
    # Orphaned playlist_tracks row with no matching row in remote playlists
    fake_client.execute(
        "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES ('pt_orphan', 'pl_orphan', 't1', 1);"
    )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER DEFAULT 0,
                ParentID VARCHAR(255),
                SmartList TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text(
            "INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('t1', 'Track 1', 'Artist 1', 0);"
        ))
        conn.execute(text(
            "INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted) VALUES ('pl_keep', 1, 'Keep', 0, 'root', 0);"
        ))
        conn.execute(text(
            "INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted) VALUES ('sp_keep', 'pl_keep', 't1', 1, 0);"
        ))

    stats = export_collection_to_turso(engine, fake_client)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert remote_pt_pl_ids == {"pl_keep"}
    assert remote_pl_ids == {"pl_keep"}
    assert stats["pruned_playlists"] == 0


def test_export_prunes_stale_playlists_in_parameterized_chunks():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    fake_client.execute(
        "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES ('pl_active', 'Active', 'root', 1, 0, 0, '');"
    )
    fake_client.execute(
        "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES ('pt_active', 'pl_active', 't1', 1);"
    )
    for idx in range(450):
        pid = f"stale_{idx}"
        fake_client.execute(
            "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES (?, ?, 'root', 1, 0, 0, '');",
            [pid, f"Stale {idx}"],
        )
        fake_client.execute(
            "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES (?, ?, 't1', 1);",
            [f"pt_{pid}", pid],
        )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER DEFAULT 0,
                ParentID VARCHAR(255),
                SmartList TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text(
            "INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('t1', 'Track 1', 'Artist 1', 0);"
        ))
        conn.execute(text(
            "INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted) VALUES ('pl_active', 1, 'Active', 0, 'root', 0);"
        ))
        conn.execute(text(
            "INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted) VALUES ('sp_active', 'pl_active', 't1', 1, 0);"
        ))

    fake_client.executed.clear()
    stats = export_collection_to_turso(engine, fake_client)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert remote_pl_ids == {"pl_active"}
    assert remote_pt_pl_ids == {"pl_active"}
    assert stats["pruned_playlists"] == 450

    pt_deletes = [
        (sql, args)
        for sql, args in fake_client.executed
        if sql.startswith("DELETE FROM playlist_tracks WHERE playlist_id IN")
    ]
    pl_deletes = [
        (sql, args)
        for sql, args in fake_client.executed
        if sql.startswith("DELETE FROM playlists WHERE id IN")
    ]
    assert len(pt_deletes) > 1
    assert len(pl_deletes) > 1
    for sql, args in pt_deletes + pl_deletes:
        assert args is not None and 0 < len(args) <= 200
        assert "?" in sql
        assert "stale_" not in sql


def test_export_skips_playlist_pruning_on_empty_local_snapshot():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    for pid in ("pl_remote_1", "pl_remote_2"):
        fake_client.execute(
            "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES (?, ?, 'root', 1, 0, 0, '');",
            [pid, pid],
        )
        fake_client.execute(
            "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES (?, ?, 't1', 1);",
            [f"pt_{pid}", pid],
        )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER DEFAULT 0,
                ParentID VARCHAR(255),
                SmartList TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        # Zero active local playlists (only a soft-deleted row)
        conn.execute(text(
            "INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted) VALUES ('pl_soft', 1, 'Soft', 0, 'root', 1);"
        ))

    stats = export_collection_to_turso(engine, fake_client)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert remote_pl_ids == {"pl_remote_1", "pl_remote_2"}
    assert remote_pt_pl_ids == {"pl_remote_1", "pl_remote_2"}
    assert stats.get("pruned_playlists", 0) == 0


def test_export_skips_playlist_pruning_when_djmdPlaylist_table_missing():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    fake_client.execute(
        "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES ('pl_remote_1', 'Remote 1', 'root', 1, 0, 0, '');"
    )
    fake_client.execute(
        "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES ('pt_remote_1', 'pl_remote_1', 't1', 1);"
    )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text(
            "INSERT INTO djmdContent (ID, Title, SrcArtistName, rb_local_deleted) VALUES ('t1', 'Track 1', 'Artist 1', 0);"
        ))

    stats = export_collection_to_turso(engine, fake_client)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert remote_pl_ids == {"pl_remote_1"}
    assert remote_pt_pl_ids == {"pl_remote_1"}
    assert stats.get("pruned_playlists", 0) == 0


def test_export_skips_playlist_pruning_when_cancelled_mid_export():
    from rekordbox_collection_manager.turso_sync import (
        export_collection_to_turso,
        init_turso_schema,
    )

    fake_client = _FakeTursoClient()
    init_turso_schema(fake_client)

    for pid in ("pl_0", "pl_stale"):
        fake_client.execute(
            "INSERT INTO playlists (id, name, parent_id, seq, is_folder, attribute, updated_at) VALUES (?, ?, 'root', 1, 0, 0, '');",
            [pid, pid],
        )
        fake_client.execute(
            "INSERT INTO playlist_tracks (id, playlist_id, track_id, track_no) VALUES (?, ?, 't1', 1);",
            [f"pt_{pid}", pid],
        )

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdContent (
                ID VARCHAR(255) PRIMARY KEY,
                Title VARCHAR(255),
                SrcArtistName VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Seq INTEGER,
                Name VARCHAR(255),
                Attribute INTEGER DEFAULT 0,
                ParentID VARCHAR(255),
                SmartList TEXT,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0
            );
        """))
        for idx in range(105):
            conn.execute(
                text(
                    "INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, rb_local_deleted) VALUES (:id, :seq, :name, 0, 'root', 0);"
                ),
                {"id": f"pl_{idx}", "seq": idx + 1, "name": f"Playlist {idx}"},
            )

    cancel_calls = 0

    def cancel_fn():
        nonlocal cancel_calls
        cancel_calls += 1
        return cancel_calls >= 2

    export_collection_to_turso(engine, fake_client, cancel_fn=cancel_fn)

    remote_pl_ids = {
        r[0] for r in fake_client.execute("SELECT id FROM playlists;").rows
    }
    remote_pt_pl_ids = {
        r[0] for r in fake_client.execute("SELECT DISTINCT playlist_id FROM playlist_tracks;").rows
    }
    assert "pl_stale" in remote_pl_ids
    assert "pl_stale" in remote_pt_pl_ids


def test_apply_changelog_delete_playlist_soft_deletes_playlist_and_songs(tmp_path):
    import json
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_delete_playlist.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                Attribute INTEGER,
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                PlaylistID VARCHAR(255),
                ContentID VARCHAR(255),
                TrackNo INTEGER,
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdPlaylist (ID, Name, ParentID, Seq, Attribute, rb_local_deleted)
            VALUES
                ('1001', 'Target Playlist', 'root', 1, 0, 0),
                ('1002', 'Keep Playlist', 'root', 2, 0, 0);
        """))
        conn.execute(text("""
            INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, rb_local_deleted)
            VALUES
                ('sp1', '1001', 't1', 1, 0),
                ('sp2', '1001', 't2', 2, 0),
                ('sp3', '1002', 't3', 1, 0);
        """))

    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[
            ("evt_del_pl1", "DELETE_PLAYLIST", json.dumps({"playlist_id": "1001"}), "2026-10-02T10:00:00Z"),
        ],
    )

    processed = apply_changelog_events(engine, mock_client)

    status_calls = {
        call.args[1][3]: (call.args[1][0], call.args[1][2])
        for call in mock_client.execute.call_args_list
        if len(call.args) >= 2 and isinstance(call.args[1], list)
    }
    assert status_calls["evt_del_pl1"][0] == "PROCESSED", (
        f"Expected PROCESSED, got {status_calls['evt_del_pl1']}"
    )
    assert status_calls["evt_del_pl1"][1] is None
    assert processed == 1

    with engine.connect() as conn:
        pl_1001 = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdPlaylist WHERE ID = '1001';")
        ).fetchone()
        pl_1002 = conn.execute(
            text("SELECT rb_local_deleted FROM djmdPlaylist WHERE ID = '1002';")
        ).fetchone()
        assert pl_1001[0] == 1
        assert pl_1001[1]
        assert pl_1002[0] == 0

        sp_1001 = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdSongPlaylist WHERE PlaylistID = '1001';")
        ).fetchall()
        sp_1002 = conn.execute(
            text("SELECT rb_local_deleted FROM djmdSongPlaylist WHERE PlaylistID = '1002';")
        ).fetchall()
        assert len(sp_1001) == 2
        assert all(row[0] == 1 and row[1] for row in sp_1001)
        assert len(sp_1002) == 1
        assert sp_1002[0][0] == 0


def test_apply_changelog_delete_playlist_without_song_playlist_table(tmp_path):
    import json
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_delete_playlist_no_junction.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdPlaylist (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                Attribute INTEGER,
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdPlaylist (ID, Name, ParentID, Seq, Attribute, rb_local_deleted)
            VALUES ('1001', 'Target Playlist', 'root', 1, 0, 0);
        """))

    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[
            ("evt_del_pl_no_sp", "DELETE_PLAYLIST", json.dumps({"playlist_id": "1001"}), "2026-10-02T10:00:00Z"),
        ],
    )

    processed = apply_changelog_events(engine, mock_client)

    status_calls = {
        call.args[1][3]: (call.args[1][0], call.args[1][2])
        for call in mock_client.execute.call_args_list
        if len(call.args) >= 2 and isinstance(call.args[1], list)
    }
    assert status_calls["evt_del_pl_no_sp"][0] == "PROCESSED", (
        f"Expected PROCESSED, got {status_calls['evt_del_pl_no_sp']}"
    )
    assert status_calls["evt_del_pl_no_sp"][1] is None
    assert processed == 1

    with engine.connect() as conn:
        deleted = conn.execute(
            text("SELECT rb_local_deleted FROM djmdPlaylist WHERE ID = '1001';")
        ).scalar()
        assert deleted == 1


def test_apply_changelog_delete_tag_soft_deletes_tag_and_song_tags_including_signed_unsigned_32bit(tmp_path):
    import json
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_delete_tag.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdMyTag (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            CREATE TABLE djmdSongMyTag (
                ID VARCHAR(255) PRIMARY KEY,
                ContentID VARCHAR(255),
                MyTagID VARCHAR(255),
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdMyTag (ID, Name, ParentID, Seq, rb_local_deleted)
            VALUES
                ('3001', 'Peak Time', 'root', 1, 0),
                ('-108819745', 'Signed Tag', 'root', 2, 0),
                ('3999', 'Keep Tag', 'root', 3, 0);
        """))
        conn.execute(text("""
            INSERT INTO djmdSongMyTag (ID, ContentID, MyTagID, rb_local_deleted)
            VALUES
                ('smt1', 'c1', '3001', 0),
                ('smt2', 'c2', '4186147551', 0),
                ('smt3', 'c3', '3999', 0);
        """))

    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[
            ("evt_del_tag1", "DELETE_TAG", json.dumps({"tag_id": "3001"}), "2026-10-02T10:00:00Z"),
            ("evt_del_tag2", "DELETE_TAG", json.dumps({"tag_id": "4186147551"}), "2026-10-02T10:01:00Z"),
        ],
    )

    processed = apply_changelog_events(engine, mock_client)

    status_calls = {
        call.args[1][3]: (call.args[1][0], call.args[1][2])
        for call in mock_client.execute.call_args_list
        if len(call.args) >= 2 and isinstance(call.args[1], list)
    }
    assert status_calls["evt_del_tag1"][0] == "PROCESSED", (
        f"Expected PROCESSED, got {status_calls['evt_del_tag1']}"
    )
    assert status_calls["evt_del_tag1"][1] is None
    assert status_calls["evt_del_tag2"][0] == "PROCESSED", (
        f"Expected PROCESSED, got {status_calls['evt_del_tag2']}"
    )
    assert status_calls["evt_del_tag2"][1] is None
    assert processed == 2

    with engine.connect() as conn:
        t_3001 = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdMyTag WHERE ID = '3001';")
        ).fetchone()
        t_signed = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdMyTag WHERE ID = '-108819745';")
        ).fetchone()
        t_keep = conn.execute(
            text("SELECT rb_local_deleted FROM djmdMyTag WHERE ID = '3999';")
        ).fetchone()
        assert t_3001[0] == 1 and t_3001[1]
        assert t_signed[0] == 1 and t_signed[1]
        assert t_keep[0] == 0

        smt1 = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdSongMyTag WHERE ID = 'smt1';")
        ).fetchone()
        smt2 = conn.execute(
            text("SELECT rb_local_deleted, updated_at FROM djmdSongMyTag WHERE ID = 'smt2';")
        ).fetchone()
        smt3 = conn.execute(
            text("SELECT rb_local_deleted FROM djmdSongMyTag WHERE ID = 'smt3';")
        ).fetchone()
        assert smt1[0] == 1 and smt1[1]
        assert smt2[0] == 1 and smt2[1]
        assert smt3[0] == 0


def test_apply_changelog_delete_tag_without_song_my_tag_table(tmp_path):
    import json
    from rekordbox_collection_manager.turso_sync import apply_changelog_events

    db_file = tmp_path / "test_delete_tag_no_junction.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE djmdMyTag (
                ID VARCHAR(255) PRIMARY KEY,
                Name VARCHAR(255),
                ParentID VARCHAR(255),
                Seq INTEGER,
                rb_local_deleted INTEGER DEFAULT 0,
                updated_at DATETIME
            );
        """))
        conn.execute(text("""
            INSERT INTO djmdMyTag (ID, Name, ParentID, Seq, rb_local_deleted)
            VALUES ('3001', 'Peak Time', 'root', 1, 0);
        """))

    mock_client = MagicMock()
    mock_client.execute.return_value = TursoQueryResult(
        cols=["id", "action", "payload", "created_at"],
        rows=[
            ("evt_del_tag_no_smt", "DELETE_TAG", json.dumps({"tag_id": "3001"}), "2026-10-02T10:00:00Z"),
        ],
    )

    processed = apply_changelog_events(engine, mock_client)

    status_calls = {
        call.args[1][3]: (call.args[1][0], call.args[1][2])
        for call in mock_client.execute.call_args_list
        if len(call.args) >= 2 and isinstance(call.args[1], list)
    }
    assert status_calls["evt_del_tag_no_smt"][0] == "PROCESSED", (
        f"Expected PROCESSED, got {status_calls['evt_del_tag_no_smt']}"
    )
    assert status_calls["evt_del_tag_no_smt"][1] is None
    assert processed == 1

    with engine.connect() as conn:
        deleted = conn.execute(
            text("SELECT rb_local_deleted FROM djmdMyTag WHERE ID = '3001';")
        ).scalar()
        assert deleted == 1



