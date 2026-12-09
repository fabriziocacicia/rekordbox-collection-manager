"""Tests for rekordbox_collection_manager.utils."""

import argparse
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine

import rekordbox_collection_manager.utils as utils_mod
from rekordbox_collection_manager.utils import (
    BUY_STORE_COMMENT_TEMPLATES,
    KNOWN_STORES,
    MONTH_NAME_TO_INT,
    UnsupportedDatabaseError,
    build_exclude_streaming_clause,
    build_track_record,
    clean_session_name,
    compose_history_name,
    compose_played_with,
    ensure_rekordbox_not_running,
    extract_date_from_name,
    extract_embedded_artwork,
    extract_year_month_from_name_or_date,
    format_duration,
    format_rating_stars,
    get_buy_store_comment,
    get_rekordbox_timestamp,
    get_store_comment,
    install_rekordbox_artwork,
    is_aiff_track,
    is_export_library_path,
    is_mp3_track,
    is_purchased_path,
    is_purchased_track,
    is_rekordbox_running,
    is_replaceable_track,
    is_streaming_track,
    natural_sort_key,
    normalize_date_input,
    open_database,
    parse_buy_store_from_comment,
    parse_history_name,
    parse_month_number,
    parse_played_with,
    parse_session_paren_number,
    parse_store_from_comment,
    parse_year_month,
    resolve_db_path,
    update_track_comment,
    validate_master_db_path,
)


class TestUtils(unittest.TestCase):
    # --- Process / Running Checks ---

    def test_is_rekordbox_running_pgrep(self):
        with patch("shutil.which", return_value="/usr/bin/pgrep"), \
             patch("subprocess.run") as mock_sub:
            mock_sub.return_value = MagicMock(returncode=0, stdout="8888 rekordbox\n")
            self.assertTrue(is_rekordbox_running())

    def test_is_rekordbox_running_pgrep_ignores_self_and_tool(self):
        with patch("shutil.which", return_value="/usr/bin/pgrep"), \
             patch("subprocess.run") as mock_sub, \
             patch("psutil.process_iter", return_value=[]), \
             patch("rekordbox_collection_manager.utils.get_rekordbox_pid", return_value=0):
            current_pid = os.getpid()
            mock_sub.return_value = MagicMock(
                returncode=0,
                stdout=f"{current_pid} rekordbox\n9999 rekordbox-collection-manager\n",
            )
            self.assertFalse(is_rekordbox_running())

    def test_is_rekordbox_running_psutil_fallback(self):
        proc_mock = MagicMock()
        proc_mock.info = {"pid": 55555, "name": "rekordbox.exe"}

        with patch("shutil.which", return_value=None), \
             patch("psutil.process_iter", return_value=[proc_mock]):
            self.assertTrue(is_rekordbox_running())

    def test_is_rekordbox_running_not_found(self):
        with patch("shutil.which", return_value="/usr/bin/pgrep"), \
             patch("subprocess.run") as mock_sub, \
             patch("psutil.process_iter", return_value=[]), \
             patch("rekordbox_collection_manager.utils.get_rekordbox_pid", return_value=0):
            mock_sub.return_value = MagicMock(returncode=1, stdout="")
            self.assertFalse(is_rekordbox_running())

    def test_ensure_rekordbox_not_running_exits(self):
        with patch("rekordbox_collection_manager.utils.is_rekordbox_running", return_value=True):
            with self.assertRaises(SystemExit) as cm:
                ensure_rekordbox_not_running(force=False, exit_on_running=True)
            self.assertEqual(cm.exception.code, 1)

    def test_ensure_rekordbox_not_running_force_allowed(self):
        with patch("rekordbox_collection_manager.utils.is_rekordbox_running", return_value=True):
            # When force=True, it should not exit
            running = ensure_rekordbox_not_running(force=True, exit_on_running=True)
            self.assertTrue(running)

    def test_ensure_rekordbox_not_running_when_not_running(self):
        with patch("rekordbox_collection_manager.utils.is_rekordbox_running", return_value=False):
            running = ensure_rekordbox_not_running(force=False, exit_on_running=True)
            self.assertFalse(running)

    # --- Database & Path Resolution ---

    def test_get_rekordbox_timestamp(self):
        ts = get_rekordbox_timestamp()
        # Rekordbox UTC format: YYYY-MM-DD HH:MM:SS.mmm +00:00
        self.assertRegex(ts, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} \+00:00$")

    def test_is_export_library_path(self):
        self.assertTrue(is_export_library_path("exportLibrary.db"))
        self.assertTrue(is_export_library_path("/Volumes/USB/PIONEER/rekordbox/exportLibrary.db"))
        self.assertTrue(is_export_library_path("EXPORTLIBRARY.DB"))
        self.assertTrue(is_export_library_path("ExportLibrary.db"))

        self.assertFalse(is_export_library_path("master.db"))
        self.assertFalse(is_export_library_path("/Users/dj/Library/Pioneer/rekordbox/master.db"))
        self.assertFalse(is_export_library_path("master_export_backup.db"))
        self.assertFalse(is_export_library_path(""))
        self.assertFalse(is_export_library_path(None))

    def test_is_export_library_path_resolves_symlink(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "exportLibrary.db"
            target.write_text("USB_DB")
            symlink = Path(tmp_dir) / "master.db"
            symlink.symlink_to(target)
            self.assertTrue(is_export_library_path(str(symlink)))

    def test_validate_master_db_path(self):
        self.assertTrue(issubclass(UnsupportedDatabaseError, ValueError))
        validate_master_db_path("/Users/dj/Library/Pioneer/rekordbox/master.db")
        with self.assertRaises(UnsupportedDatabaseError) as ctx:
            validate_master_db_path("/Volumes/USB/PIONEER/rekordbox/exportLibrary.db")
        msg = str(ctx.exception)
        self.assertIn("master.db", msg)
        self.assertTrue("exportLibrary.db" in msg or "OneLibrary" in msg)

    def test_resolve_db_path_rejects_export_library(self):
        for candidate in ("exportLibrary.db", "/tmp/exportLibrary.db"):
            with self.assertRaises(UnsupportedDatabaseError):
                resolve_db_path(candidate, allow_prompt=False)
            with self.assertRaises(UnsupportedDatabaseError):
                resolve_db_path(candidate, allow_prompt=True)
            args = argparse.Namespace(db_path=candidate)
            with self.assertRaises(UnsupportedDatabaseError):
                resolve_db_path(args, allow_prompt=False)
            with self.assertRaises(UnsupportedDatabaseError):
                resolve_db_path(args, allow_prompt=True)

    def test_resolve_db_path_does_not_auto_detect_cwd_export_library(self):
        orig_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / "exportLibrary.db").write_text("USB_DB")
            master_file = tmp_path / "master.db"
            master_file.write_text("MASTER_DB")

            try:
                os.chdir(tmp_path)
                with patch(
                    "rekordbox_collection_manager.utils.get_default_master_db_path",
                    return_value=str(master_file),
                ):
                    self.assertEqual(
                        os.path.realpath(resolve_db_path(allow_prompt=False)),
                        os.path.realpath(str(master_file)),
                    )

                with patch(
                    "rekordbox_collection_manager.utils.get_default_master_db_path",
                    return_value=None,
                ):
                    with self.assertRaises(FileNotFoundError):
                        resolve_db_path(allow_prompt=False)
            finally:
                os.chdir(orig_cwd)

    def test_open_database_accepts_master_db_schema(self):
        from sqlalchemy.engine import Engine

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "master.db"
            seed_engine = create_engine(f"sqlite:///{db_path}")
            with seed_engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, Title TEXT);")
                conn.exec_driver_sql("INSERT INTO djmdContent (ID, Title) VALUES ('1', 'Test Track');")
            seed_engine.dispose()

            engine = open_database(str(db_path))
            try:
                self.assertIsInstance(engine, Engine)
                self.assertNotIsInstance(engine, tuple)
                with engine.connect() as conn:
                    title = conn.exec_driver_sql("SELECT Title FROM djmdContent WHERE ID = '1';").scalar()
                self.assertEqual(title, "Test Track")
            finally:
                engine.dispose()

    def test_open_database_rejects_export_library_filename(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "exportLibrary.db"
            seed_engine = create_engine(f"sqlite:///{db_path}")
            with seed_engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, Title TEXT);")
            seed_engine.dispose()

            with self.assertRaises(UnsupportedDatabaseError) as ctx:
                open_database(str(db_path))
            self.assertIn("master.db", str(ctx.exception))

    def test_open_database_rejects_renamed_onelibrary_schema(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "renamed_usb.db"
            seed_engine = create_engine(f"sqlite:///{db_path}")
            with seed_engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE content (content_id INTEGER PRIMARY KEY);")
                conn.exec_driver_sql("CREATE TABLE history (history_id INTEGER PRIMARY KEY);")
                conn.exec_driver_sql("CREATE TABLE history_content (history_id INTEGER, content_id INTEGER);")
            seed_engine.dispose()

            with self.assertRaises(UnsupportedDatabaseError) as ctx:
                open_database(str(db_path))
            msg = str(ctx.exception)
            self.assertIn("master.db", msg)
            self.assertTrue("exportLibrary.db" in msg or "OneLibrary" in msg)

    def test_open_database_rejects_unknown_schema(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "other.db"
            seed_engine = create_engine(f"sqlite:///{db_path}")
            with seed_engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE unrelated (id INTEGER);")
            seed_engine.dispose()

            with self.assertRaises(UnsupportedDatabaseError) as ctx:
                open_database(str(db_path))
            self.assertIn("master.db", str(ctx.exception))

    def test_open_database_rejects_corrupt_or_wrong_key_db(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "bad.db"
            db_path.write_bytes(b"not a valid sqlite or sqlcipher database at all!")

            with self.assertRaises(RuntimeError) as ctx:
                open_database(str(db_path))
            msg = str(ctx.exception)
            self.assertIn("master.db", msg)
            self.assertTrue("exportLibrary.db" in msg or "OneLibrary" in msg)

    def test_open_database_nonexistent_path_raises_without_creating_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing = Path(tmp_dir) / "missing_master.db"
            self.assertFalse(missing.exists())
            with self.assertRaises(FileNotFoundError):
                open_database(str(missing))
            self.assertFalse(missing.exists())

    def test_open_database_rejects_empty_plaintext_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            empty_db = Path(tmp_dir) / "empty.db"
            empty_db.write_bytes(b"")
            with self.assertRaises(UnsupportedDatabaseError) as ctx:
                open_database(str(empty_db))
            self.assertIn("master.db", str(ctx.exception))

    def test_resolve_db_path_interactive_prompt_rejects_export_library(self):
        with patch("rekordbox_collection_manager.utils.get_default_master_db_path", return_value=None), \
             patch("questionary.path") as mock_prompt:
            mock_prompt.return_value.ask.return_value = "/tmp/exportLibrary.db"
            with self.assertRaises(SystemExit) as cm:
                resolve_db_path(allow_prompt=True)
            self.assertEqual(cm.exception.code, 1)

    def test_removed_legacy_export_symbols(self):
        self.assertFalse(hasattr(utils_mod, "DEVICE_LIBRARY_PLUS_KEY"))
        self.assertFalse(hasattr(utils_mod, "detect_content_table"))
        self.assertFalse(hasattr(utils_mod, "detect_history_table"))

    def test_resolve_db_path_with_string_and_namespace(self):
        test_file = os.path.abspath("pyproject.toml")
        # Direct string
        self.assertEqual(resolve_db_path(test_file), test_file)

        # Namespace with db_path
        args_db = argparse.Namespace(db_path=test_file)
        self.assertEqual(resolve_db_path(args_db), test_file)

        # Namespace with db_path_flag
        args_flag = argparse.Namespace(db_path_flag=test_file, db_path=None)
        self.assertEqual(resolve_db_path(args_flag), test_file)

    # --- Date, Month & Text Utilities ---

    def test_month_name_to_int_coverage(self):
        self.assertEqual(MONTH_NAME_TO_INT["january"], 1)
        self.assertEqual(MONTH_NAME_TO_INT["august"], 8)
        self.assertEqual(MONTH_NAME_TO_INT["december"], 12)
        # Italian coverage
        self.assertEqual(MONTH_NAME_TO_INT["gennaio"], 1)
        self.assertEqual(MONTH_NAME_TO_INT["agosto"], 8)
        self.assertEqual(MONTH_NAME_TO_INT["dicembre"], 12)

    def test_parse_month_number(self):
        # 1. Check ID
        self.assertEqual(parse_month_number(None, id_val="202608"), 8)
        self.assertEqual(parse_month_number("Random", id_val="202612"), 12)

        # 2. Check Name if integer
        self.assertEqual(parse_month_number("8"), 8)
        self.assertEqual(parse_month_number("09"), 9)

        # 3. Check Name against English / Italian
        self.assertEqual(parse_month_number("August"), 8)
        self.assertEqual(parse_month_number("settembre"), 9)
        self.assertEqual(parse_month_number("nov"), 11)

        # 4. Check DateCreated
        self.assertEqual(parse_month_number("Folder", date_created="2026-05-10"), 5)

        # 5. Check Name with YYYY-MM
        self.assertEqual(parse_month_number("2026-07"), 7)

        # Fallback
        self.assertEqual(parse_month_number("Unknown"), 99)

    def test_parse_year_month(self):
        self.assertEqual(parse_year_month("2026-08-31 23:00:00"), (2026, 8))
        self.assertEqual(parse_year_month("2026/04/15"), (2026, 4))
        self.assertEqual(parse_year_month("2026.11"), (2026, 11))
        self.assertEqual(parse_year_month(None), (None, None))
        self.assertEqual(parse_year_month("invalid"), (None, None))

    def test_extract_date_from_name(self):
        self.assertEqual(
            extract_date_from_name("HISTORY 2026-07-06"),
            "2026-07-06",
        )
        self.assertEqual(
            extract_date_from_name("Set 2025/12/31 Session 1"),
            "2025-12-31",
        )
        self.assertIsNone(extract_date_from_name("Just a title without date"))
        self.assertIsNone(extract_date_from_name(None))

    def test_extract_year_month_from_name_or_date(self):
        # Prioritizes name
        self.assertEqual(
            extract_year_month_from_name_or_date("HISTORY 2026-08-01", "2026-09-01"),
            (2026, 8),
        )
        # Fallback to date_str
        self.assertEqual(
            extract_year_month_from_name_or_date("Untitled", "2026-10-15 12:00:00"),
            (2026, 10),
        )
        self.assertEqual(
            extract_year_month_from_name_or_date(None, None),
            (None, None),
        )

    def test_normalize_date_input(self):
        self.assertEqual(
            normalize_date_input("2026-08-31", "2026-09-14 16:50:22"),
            "2026-08-31 16:50:22",
        )
        self.assertEqual(
            normalize_date_input("2026-08-31 10:00:00", "2026-09-14 16:50:22"),
            "2026-08-31 10:00:00",
        )
        self.assertEqual(
            normalize_date_input("2026-08-31", "2026-09-14"),
            "2026-08-31",
        )

    def test_natural_sort_key(self):
        items = [
            "HISTORY 2026-08-01 (10)",
            "HISTORY 2026-08-01 (1)",
            "HISTORY 2026-08-01 (2)",
        ]
        sorted_items = sorted(items, key=natural_sort_key)
        self.assertEqual(
            sorted_items,
            [
                "HISTORY 2026-08-01 (1)",
                "HISTORY 2026-08-01 (2)",
                "HISTORY 2026-08-01 (10)",
            ],
        )
        self.assertEqual(natural_sort_key(None), [])

    def test_parse_session_paren_number(self):
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08"), -1)
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08 @ OZeta"), -1)
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08 (0)"), 0)
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08 (1)"), 1)
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08 (2) @ OZeta"), 2)
        self.assertEqual(parse_session_paren_number("HISTORY 2026-07-08 ( 3 )"), 3)
        self.assertEqual(parse_session_paren_number("Session (Live)"), -1)
        self.assertEqual(parse_session_paren_number(None), -1)
        self.assertEqual(parse_session_paren_number(""), -1)

    def test_clean_session_name(self):
        self.assertEqual(clean_session_name("HISTORY 2026-07-08"), "HISTORY 2026-07-08")
        self.assertEqual(clean_session_name("HISTORY 2026-07-08 (1)"), "HISTORY 2026-07-08")
        self.assertEqual(clean_session_name("HISTORY 2026-07-08 (1) @ OZeta"), "HISTORY 2026-07-08 @ OZeta")
        self.assertEqual(clean_session_name("HISTORY 2026-07-08 @ OZeta"), "HISTORY 2026-07-08 @ OZeta")
        self.assertEqual(clean_session_name("Session (Live)"), "Session (Live)")
        self.assertEqual(clean_session_name(None), "")
        self.assertEqual(clean_session_name(""), "")

    def test_parse_history_name(self):
        # 1. Base names only
        self.assertEqual(parse_history_name("HISTORY 2026-07-24"), ("HISTORY 2026-07-24", "", ""))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 (1)"), ("HISTORY 2026-07-24 (1)", "", ""))
        self.assertEqual(parse_history_name("Sunset Live"), ("Sunset Live", "", ""))

        # 2. Location only (@)
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 @ Fabric"), ("HISTORY 2026-07-24", "Fabric", ""))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 (1) @ Fabric"), ("HISTORY 2026-07-24 (1)", "Fabric", ""))
        self.assertEqual(parse_history_name("Club Night @ Space Ibiza"), ("Club Night", "Space Ibiza", ""))

        # 3. Artist only (w)
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 w Carl Cox"), ("HISTORY 2026-07-24", "", "Carl Cox"))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 (1) w Carl Cox"), ("HISTORY 2026-07-24 (1)", "", "Carl Cox"))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 w/ Carl Cox"), ("HISTORY 2026-07-24", "", "Carl Cox"))

        # 4. Location AND Artist (@ and w)
        self.assertEqual(
            parse_history_name("HISTORY 2026-07-24 @ Fabric w Carl Cox"),
            ("HISTORY 2026-07-24", "Fabric", "Carl Cox"),
        )
        self.assertEqual(
            parse_history_name("HISTORY 2026-07-24 (1) @ Fabric w Carl Cox"),
            ("HISTORY 2026-07-24 (1)", "Fabric", "Carl Cox"),
        )
        self.assertEqual(
            parse_history_name("HISTORY 2026-07-24 @ Space w/ Carl Cox & Friends"),
            ("HISTORY 2026-07-24", "Space", "Carl Cox & Friends"),
        )
        # Location with word starting with W
        self.assertEqual(
            parse_history_name("HISTORY 2026-07-24 @ Warehouse Project w Bicep"),
            ("HISTORY 2026-07-24", "Warehouse Project", "Bicep"),
        )

        # 5. Empty and edge cases
        self.assertEqual(parse_history_name(""), ("", "", ""))
        self.assertEqual(parse_history_name(None), ("", "", ""))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 @"), ("HISTORY 2026-07-24", "", ""))
        self.assertEqual(parse_history_name("HISTORY 2026-07-24 @ Club w"), ("HISTORY 2026-07-24", "Club", ""))

    def test_compose_history_name(self):
        # 1. Base only
        self.assertEqual(compose_history_name("HISTORY 2026-07-24"), "HISTORY 2026-07-24")
        self.assertEqual(compose_history_name("HISTORY 2026-07-24 (1)", "", ""), "HISTORY 2026-07-24 (1)")

        # 2. Base + Location
        self.assertEqual(compose_history_name("HISTORY 2026-07-24", location="Fabric"), "HISTORY 2026-07-24 @ Fabric")
        self.assertEqual(compose_history_name("HISTORY 2026-07-24 (1)", location="@ Fabric"), "HISTORY 2026-07-24 (1) @ Fabric")

        # 3. Base + Artist
        self.assertEqual(compose_history_name("HISTORY 2026-07-24", artist="Carl Cox"), "HISTORY 2026-07-24 w Carl Cox")
        self.assertEqual(compose_history_name("HISTORY 2026-07-24", artist="w Carl Cox"), "HISTORY 2026-07-24 w Carl Cox")
        self.assertEqual(compose_history_name("HISTORY 2026-07-24", artist="w/ Carl Cox"), "HISTORY 2026-07-24 w Carl Cox")

        # 4. Base + Location + Artist
        self.assertEqual(
            compose_history_name("HISTORY 2026-07-24", location="Fabric", artist="Carl Cox"),
            "HISTORY 2026-07-24 @ Fabric w Carl Cox",
        )
        self.assertEqual(
            compose_history_name("HISTORY 2026-07-24 (1)", location="@ Amnesia", artist="w Marco Carola"),
            "HISTORY 2026-07-24 (1) @ Amnesia w Marco Carola",
        )

        # 5. Redundant base parsing cleanup
        self.assertEqual(
            compose_history_name("HISTORY 2026-07-24 @ OldClub", location="NewClub"),
            "HISTORY 2026-07-24 @ NewClub",
        )
        self.assertEqual(
            compose_history_name("HISTORY 2026-07-24 w OldDJ", artist="NewDJ"),
            "HISTORY 2026-07-24 w NewDJ",
        )

        # 6. List/Iterable artist
        self.assertEqual(
            compose_history_name("HISTORY 2026-07-24", location="Fabric", artist=["Carl Cox", "Marco Carola"]),
            "HISTORY 2026-07-24 @ Fabric w Carl Cox, Marco Carola",
        )

    def test_parse_played_with(self):
        self.assertEqual(parse_played_with("Carl Cox, Marco Carola"), ["Carl Cox", "Marco Carola"])
        self.assertEqual(parse_played_with("  Carl Cox  ,  Marco Carola  "), ["Carl Cox", "Marco Carola"])
        self.assertEqual(parse_played_with("Carl Cox"), ["Carl Cox"])
        self.assertEqual(parse_played_with(""), [])
        self.assertEqual(parse_played_with(None), [])
        self.assertEqual(parse_played_with(" , , "), [])
        self.assertEqual(parse_played_with("A, B, C, D"), ["A", "B", "C", "D"])

    def test_compose_played_with(self):
        self.assertEqual(compose_played_with(["Carl Cox", "Marco Carola"]), "Carl Cox, Marco Carola")
        self.assertEqual(compose_played_with(["Carl Cox"]), "Carl Cox")
        self.assertEqual(compose_played_with([]), "")
        self.assertEqual(compose_played_with(None), "")
        self.assertEqual(compose_played_with(["  Carl Cox  ", ""]), "Carl Cox")

    # --- Streaming Detection & Filtering ---

    def test_is_streaming_track(self):
        # 1. By FileType
        self.assertTrue(is_streaming_track(raw_file_type=25))
        self.assertTrue(is_streaming_track(raw_file_type=26))
        self.assertTrue(is_streaming_track(raw_file_type="25"))
        self.assertFalse(is_streaming_track(raw_file_type=1))
        self.assertFalse(is_streaming_track(raw_file_type=12))

        # 2. By URI Scheme in filename or folder_path
        self.assertTrue(is_streaming_track(filename="spotify:track:123"))
        self.assertTrue(is_streaming_track(folder_path="spotify:track:123"))
        self.assertTrue(is_streaming_track(filename="apple-music:tracks:456"))
        self.assertTrue(is_streaming_track(folder_path="beatport:track:789"))
        self.assertTrue(is_streaming_track(folder_path="tidal:track:999"))
        self.assertTrue(is_streaming_track(folder_path="soundcloud:track:888"))

        # 3. By ExtInfo StreamingInfo
        self.assertTrue(is_streaming_track(ext_info='{"StreamingInfo": {"AudioQuality": "4"}}'))

        # 4. Standard local files
        self.assertFalse(is_streaming_track(
            raw_file_type=1,
            filename="Track.mp3",
            folder_path="/Users/dj/Music/Track.mp3",
            ext_info="null",
        ))

    def test_build_exclude_streaming_clause(self):
        cols = {"FileType", "FileNameL", "FolderPath", "ExtInfo"}
        clause_c = build_exclude_streaming_clause(cols, table_alias="c")
        self.assertIn("c.FileType NOT IN (25, 26)", clause_c)
        self.assertIn("c.FileNameL NOT LIKE 'spotify:%'", clause_c)
        self.assertIn("c.FolderPath NOT LIKE 'apple-music:%'", clause_c)
        self.assertIn("c.ExtInfo NOT LIKE '%StreamingInfo%'", clause_c)

        # Generic table without alias
        clause_no_alias = build_exclude_streaming_clause(cols, table_alias=None)
        self.assertIn("FileType NOT IN (25, 26)", clause_no_alias)
        self.assertNotIn("c.FileType", clause_no_alias)

    def test_format_duration(self):
        self.assertEqual(format_duration(0), "--:--")
        self.assertEqual(format_duration(None), "--:--")
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(360), "6:00")
        self.assertEqual(format_duration(214.8), "3:35")

    def test_format_rating_stars(self):
        self.assertEqual(format_rating_stars(0), "☆☆☆☆☆")
        self.assertEqual(format_rating_stars(1), "★☆☆☆☆")
        self.assertEqual(format_rating_stars(3), "★★★☆☆")
        self.assertEqual(format_rating_stars(5), "★★★★★")
        # 0..255 scale
        self.assertEqual(format_rating_stars(255), "★★★★★")
        self.assertEqual(format_rating_stars(128), "★★★☆☆")

    def test_is_mp3_and_aiff_track(self):
        self.assertTrue(is_mp3_track("test.mp3"))
        self.assertTrue(is_mp3_track({"file_type": "MP3"}))
        self.assertTrue(is_mp3_track({"raw_file_type": 1}))
        self.assertTrue(is_mp3_track({"file_name": "song.mp3"}))
        self.assertFalse(is_mp3_track("test.aiff"))

        self.assertTrue(is_aiff_track("test.aiff"))
        self.assertTrue(is_aiff_track("test.aif"))
        self.assertTrue(is_aiff_track({"file_type": "AIFF"}))
        self.assertTrue(is_aiff_track({"raw_file_type": 12}))
        self.assertFalse(is_aiff_track("test.wav"))

        # is_replaceable_track (MP3 and AIFF)
        self.assertTrue(is_replaceable_track("test.mp3"))
        self.assertTrue(is_replaceable_track("test.aiff"))
        self.assertTrue(is_replaceable_track({"file_type": "MP3"}))
        self.assertTrue(is_replaceable_track({"file_type": "AIFF"}))
        self.assertFalse(is_replaceable_track("test.wav"))
        self.assertFalse(is_replaceable_track({"file_type": "FLAC"}))

    def test_build_track_record(self):
        row = {
            "ID": 101,
            "Title": "Sunrise Groove",
            "ArtistName": "DJ Tester",
            "AlbumName": "Test Album",
            "GenreName": "House",
            "KeyName": "8A",
            "BPM": 12400,
            "Length": 365,
            "DJPlayCount": 5,
            "Rating": 4,
            "ReleaseYear": 2024,
            "BitRate": 320,
            "FileType": 1,
            "TagNames": "Peak Time|||Vocal",
            "PlaylistNames": "Ibiza 2024|||Warm Up",
            "FolderPath": "/Music/Afro House",
            "FileNameL": "Sunrise.mp3",
        }
        record = build_track_record(row, extra={"track_no": 1})
        self.assertEqual(record["id"], "101")
        self.assertEqual(record["title"], "Sunrise Groove")
        self.assertEqual(record["artist"], "DJ Tester")
        self.assertEqual(record["bpm"], 124.0)
        self.assertEqual(record["duration_sec"], 365)
        self.assertEqual(record["duration_str"], "6:05")
        self.assertEqual(record["play_count"], 5)
        self.assertEqual(record["plays"], 5)
        self.assertEqual(record["tags"], ["Peak Time", "Vocal"])
        self.assertEqual(record["playlists"], ["Ibiza 2024", "Warm Up"])
        self.assertEqual(record["track_no"], 1)
        self.assertEqual(record["file_type"], "MP3")
        self.assertEqual(record["year"], 2024)
        self.assertEqual(record["release_year"], 2024)
        self.assertFalse(record["is_purchased"])

        # Purchased record
        purchased_row = dict(row, FolderPath="/Users/dj/Music/Purchased/Artist - Track.aiff")
        purchased_record = build_track_record(purchased_row)
        self.assertTrue(purchased_record["is_purchased"])

    def test_is_purchased_path_and_track(self):
        # Paths
        self.assertTrue(is_purchased_path("/Users/dj/Music/Purchased/Song.aiff"))
        self.assertTrue(is_purchased_path("C:\\Music\\Purchased\\Song.mp3"))
        self.assertTrue(is_purchased_path("/Purchased/Song.wav"))
        self.assertTrue(is_purchased_path("/Users/dj/Purchased"))
        self.assertFalse(is_purchased_path("/Users/dj/Music/Downloaded/Song.mp3"))
        self.assertFalse(is_purchased_path("/Users/dj/Music/PurchasedTracks/Song.mp3"))
        self.assertFalse(is_purchased_path(None))
        self.assertFalse(is_purchased_path(""))

        # Dict / Track representation
        self.assertTrue(is_purchased_track({"folder_path": "/Music/Purchased"}))
        self.assertTrue(is_purchased_track({"FolderPath": "/Music/Purchased/Deep"}))
        self.assertTrue(is_purchased_track({"file_path": "/Purchased/Deep/song.aiff"}))
        self.assertFalse(is_purchased_track({"folder_path": "/Music/Downloaded"}))
        self.assertFalse(is_purchased_track("some string without purchased/"))
        self.assertTrue(is_purchased_track("/Volumes/Drive/Purchased/Track.flac"))

    def test_parse_store_from_comment(self):
        # Beatport
        self.assertEqual(parse_store_from_comment("Purchased at Beatport.com"), "Beatport")
        self.assertEqual(parse_store_from_comment("purchased at beatport.com"), "Beatport")
        self.assertEqual(parse_store_from_comment("Track comment: Purchased at Beatport.com!"), "Beatport")

        # Traxsource
        self.assertEqual(parse_store_from_comment("Purchased at Traxsource.com"), "Traxsource")
        self.assertEqual(parse_store_from_comment("purchased at traxsource.com"), "Traxsource")

        # Qobuz
        self.assertEqual(parse_store_from_comment("Purchased at qobuz.com"), "Qobuz")
        self.assertEqual(parse_store_from_comment("Purchased at Qobuz.com"), "Qobuz")
        # Ensure non-purchased lucida.to qobuz rips are NOT classified as Qobuz store purchase
        self.assertIsNone(
            parse_store_from_comment("downloaded from lucida.to: https://play.qobuz.com/track/12345")
        )

        # Bandcamp
        self.assertEqual(
            parse_store_from_comment("Visit https://artistname.bandcamp.com"), "Bandcamp"
        )
        self.assertEqual(
            parse_store_from_comment("Visit https://bandcamp.com"), "Bandcamp"
        )
        self.assertEqual(
            parse_store_from_comment("https://label.bandcamp.com/album/xyz"), "Bandcamp"
        )

        # Non-store comments or empty
        self.assertIsNone(parse_store_from_comment(None))
        self.assertIsNone(parse_store_from_comment(""))
        self.assertIsNone(parse_store_from_comment("Downloaded from music.binimum.org/tidal.squid.wtf"))
        self.assertIsNone(parse_store_from_comment("A regular DJ note about this track"))

    def test_get_store_comment(self):
        self.assertEqual(get_store_comment("Beatport"), "Purchased at Beatport.com")
        self.assertEqual(get_store_comment("Traxsource"), "Purchased at Traxsource.com")
        self.assertEqual(get_store_comment("Qobuz"), "Purchased at qobuz.com")
        self.assertEqual(get_store_comment("Bandcamp"), "Visit https://bandcamp.com")
        self.assertEqual(get_store_comment("NonExistentStore"), "")

    def test_update_track_comment_database(self):
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE djmdContent ("
                "ID VARCHAR(255) PRIMARY KEY, "
                "Commnt TEXT, "
                "updated_at DATETIME"
                ")"
            )
            conn.exec_driver_sql(
                "INSERT INTO djmdContent (ID, Commnt) VALUES ('123', 'Old comment')"
            )

        update_track_comment(engine, "123", "Purchased at Beatport.com")

        with engine.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT Commnt, updated_at FROM djmdContent WHERE ID = '123'"
            ).mappings().first()
            self.assertEqual(row["Commnt"], "Purchased at Beatport.com")
            self.assertIsNotNone(row["updated_at"])

        # Clear comment
        update_track_comment(engine, "123", "")
        with engine.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT Commnt FROM djmdContent WHERE ID = '123'"
            ).mappings().first()
            self.assertEqual(row["Commnt"], "")

    def test_build_track_record_with_store(self):
        row = {
            "ID": "456",
            "Title": "Track 1",
            "Artist": "Artist 1",
            "Commnt": "Purchased at Traxsource.com",
            "FolderPath": "/Users/dj/Music/Purchased/Track1.aiff",
        }
        record = build_track_record(row)
        self.assertEqual(record["store"], "Traxsource")
        self.assertEqual(record["comment"], "Purchased at Traxsource.com")
        self.assertEqual(record["comments"], "Purchased at Traxsource.com")
        self.assertTrue(record["is_purchased"])

    def test_parse_buy_store_from_comment(self):
        # Beatport
        self.assertEqual(parse_buy_store_from_comment("Buy at Beatport.com"), "Beatport")
        self.assertEqual(parse_buy_store_from_comment("buy at beatport.com"), "Beatport")
        self.assertEqual(parse_buy_store_from_comment("Track note: Buy at Beatport.com!"), "Beatport")

        # Traxsource
        self.assertEqual(parse_buy_store_from_comment("Buy at Traxsource.com"), "Traxsource")
        self.assertEqual(parse_buy_store_from_comment("buy at traxsource.com"), "Traxsource")

        # Qobuz
        self.assertEqual(parse_buy_store_from_comment("Buy at qobuz.com"), "Qobuz")
        self.assertEqual(parse_buy_store_from_comment("Buy at Qobuz.com"), "Qobuz")

        # Bandcamp
        self.assertEqual(parse_buy_store_from_comment("Buy at Bandcamp.com"), "Bandcamp")
        self.assertEqual(parse_buy_store_from_comment("buy at bandcamp.com"), "Bandcamp")

        # Non-buy-at comments or empty
        self.assertIsNone(parse_buy_store_from_comment(None))
        self.assertIsNone(parse_buy_store_from_comment(""))
        self.assertIsNone(parse_buy_store_from_comment("Purchased at Beatport.com"))
        self.assertIsNone(parse_buy_store_from_comment("Visit https://bandcamp.com"))
        self.assertIsNone(parse_buy_store_from_comment("A regular DJ note about this track"))

    def test_get_buy_store_comment(self):
        self.assertEqual(get_buy_store_comment("Beatport"), "Buy at Beatport.com")
        self.assertEqual(get_buy_store_comment("Traxsource"), "Buy at Traxsource.com")
        self.assertEqual(get_buy_store_comment("Qobuz"), "Buy at qobuz.com")
        self.assertEqual(get_buy_store_comment("Bandcamp"), "Buy at Bandcamp.com")
        self.assertEqual(get_buy_store_comment("UnknownStore"), "")

    def test_build_track_record_with_buy_at_store(self):
        row = {
            "ID": "789",
            "Title": "Unpurchased Track",
            "Artist": "Artist 2",
            "Commnt": "Buy at Bandcamp.com",
            "FolderPath": "/Users/dj/Music/Downloaded/Track2.aiff",
        }
        record = build_track_record(row)
        self.assertEqual(record["buy_at_store"], "Bandcamp")
        self.assertIsNone(record["store"])
        self.assertFalse(record["is_purchased"])

    def test_no_cross_contamination_between_purchased_and_buy_comments(self):
        # A buy-at comment should not be recognized by parse_store_from_comment
        self.assertIsNone(parse_store_from_comment("Buy at Beatport.com"))
        self.assertIsNone(parse_store_from_comment("Buy at Bandcamp.com"))
        self.assertIsNone(parse_store_from_comment("Buy at qobuz.com"))
        self.assertIsNone(parse_store_from_comment("Buy at Traxsource.com"))

        # A purchased comment should not be recognized by parse_buy_store_from_comment
        self.assertIsNone(parse_buy_store_from_comment("Purchased at Beatport.com"))
        self.assertIsNone(parse_buy_store_from_comment("Purchased at Traxsource.com"))
        self.assertIsNone(parse_buy_store_from_comment("Purchased at qobuz.com"))
        self.assertIsNone(parse_buy_store_from_comment("Visit https://bandcamp.com"))

    def test_install_rekordbox_artwork_generates_three_sizes(self):
        """Verify install_rekordbox_artwork creates full, medium (240x240), and small (80x80) JPEG files."""
        import tempfile
        from PySide6.QtGui import QImage
        from PySide6.QtCore import Qt

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_db = os.path.join(tmpdir, "master.db")
            with open(mock_db, "w") as f:
                f.write("")

            src_img = QImage(500, 500, QImage.Format.Format_RGB32)
            src_img.fill(Qt.GlobalColor.cyan)

            track_uuid = "e7492c10-9118-4235-8669-001122334455"
            rel_path = install_rekordbox_artwork(track_uuid, src_img, db_path=mock_db)

            self.assertEqual(rel_path, "/PIONEER/Artwork/e74/92c10-9118-4235-8669-001122334455/artwork.jpg")

            art_dir = os.path.join(tmpdir, "share", "PIONEER", "Artwork", "e74", "92c10-9118-4235-8669-001122334455")
            full_f = os.path.join(art_dir, "artwork.jpg")
            med_f = os.path.join(art_dir, "artwork_m.jpg")
            small_f = os.path.join(art_dir, "artwork_s.jpg")

            self.assertTrue(os.path.exists(full_f))
            self.assertTrue(os.path.exists(med_f))
            self.assertTrue(os.path.exists(small_f))

            q_full = QImage(full_f)
            self.assertEqual(q_full.width(), 500)
            self.assertEqual(q_full.height(), 500)

            q_med = QImage(med_f)
            self.assertEqual(q_med.width(), 240)
            self.assertEqual(q_med.height(), 240)

            q_small = QImage(small_f)
            self.assertEqual(q_small.width(), 80)
            self.assertEqual(q_small.height(), 80)

    def test_extract_embedded_artwork_from_id3(self):
        """Verify extract_embedded_artwork extracts APIC tags from an audio file."""
        import tempfile
        from PySide6.QtGui import QImage, QColor
        from PySide6.QtCore import Qt, QBuffer, QByteArray
        from mutagen.id3 import ID3, APIC

        img = QImage(120, 120, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.yellow)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buf, "JPEG")
        raw_jpeg = bytes(ba)

        with tempfile.NamedTemporaryFile(suffix=".mp3") as f:
            f.write(b"ID3\x04\x00\x00\x00\x00\x00\x00")
            f.flush()

            tags = ID3()
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=raw_jpeg))
            tags.save(f.name)

            extracted = extract_embedded_artwork(f.name)
            self.assertIsNotNone(extracted)
            cached_path, res_str = extracted
            self.assertTrue(os.path.exists(cached_path))
            self.assertEqual(res_str, "120×120")

    def test_get_store_summary_counts(self):
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    DJPlayCount INTEGER,
                    FolderPath VARCHAR(255),
                    Commnt TEXT,
                    FileType INTEGER DEFAULT 1,
                    rb_local_deleted INTEGER DEFAULT 0
                );
            """)
            conn.exec_driver_sql("""
                INSERT INTO djmdContent (ID, Title, DJPlayCount, FolderPath, Commnt, FileType, rb_local_deleted)
                VALUES
                    -- Beatport: 2 purchased, 1 to buy
                    ('1', 'T1', 5, '/Music/Purchased/1.aiff', 'Purchased at Beatport.com', 12, 0),
                    ('2', 'T2', 0, '/Music/Purchased/2.mp3', 'Purchased at Beatport.com', 1, 0),
                    ('3', 'T3', 4, '/Music/Downloaded/3.mp3', 'Buy at Beatport.com', 1, 0),
                    ('4', 'T4', 2, '/Music/Downloaded/4.mp3', 'Buy at Beatport.com', 1, 0),
                    
                    -- Bandcamp: 1 purchased, 2 to buy
                    ('5', 'T5', 10, '/Music/Purchased/5.flac', 'Visit https://artist.bandcamp.com', 1, 0),
                    ('6', 'T6', 3, '/Music/Downloaded/6.aiff', 'Buy at Bandcamp.com', 12, 0),
                    ('7', 'T7', 7, '/Music/Downloaded/7.mp3', 'Buy at Bandcamp.com', 1, 0),
                    
                    -- Qobuz: 1 purchased, 0 to buy
                    ('8', 'T8', 1, '/Music/Purchased/8.aiff', 'Purchased at qobuz.com', 12, 0),
                    
                    -- Traxsource: 0 purchased, 1 to buy
                    ('9', 'T9', 8, '/Music/Downloaded/9.aiff', 'Buy at Traxsource.com', 12, 0),
                    
                    -- NULL FolderPath purchasable track (should be counted in to_buy)
                    ('12', 'T12', 6, NULL, 'Buy at Beatport.com', 1, 0),
                    
                    -- Exclusions: deleted track and streaming track
                    ('10', 'T10', 9, '/Music/Downloaded/10.aiff', 'Buy at Beatport.com', 12, 1),
                    ('11', 'T11', 12, 'spotify:track:12345', 'Buy at Beatport.com', 25, 0);
            """)

        from rekordbox_collection_manager.utils import get_store_summary_counts
        counts = get_store_summary_counts(engine)
        self.assertEqual(counts["Beatport"], {"purchased": 2, "to_buy": 2})
        self.assertEqual(counts["Bandcamp"], {"purchased": 1, "to_buy": 2})
        self.assertEqual(counts["Qobuz"], {"purchased": 1, "to_buy": 0})
        self.assertEqual(counts["Traxsource"], {"purchased": 0, "to_buy": 1})

    def test_get_store_summary_counts_missing_folderpath_column(self):
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE djmdContent (
                    ID VARCHAR(255) PRIMARY KEY,
                    Title VARCHAR(255),
                    Commnt TEXT
                );
            """)
        from rekordbox_collection_manager.utils import get_store_summary_counts
        counts = get_store_summary_counts(engine)
        for store in ("Beatport", "Bandcamp", "Qobuz", "Traxsource"):
            self.assertEqual(counts[store], {"purchased": 0, "to_buy": 0})

    def test_system_playlist_detection(self):
        from rekordbox_collection_manager.utils import is_system_playlist
        self.assertTrue(is_system_playlist("CUE Analysis Playlist"))
        self.assertTrue(is_system_playlist("cue analysis playlist"))
        self.assertTrue(is_system_playlist(name=None, playlist_id="200000"))
        self.assertTrue(is_system_playlist("Other Name", playlist_id="200000"))
        self.assertFalse(is_system_playlist("My Regular Playlist", playlist_id="12345"))
        self.assertFalse(is_system_playlist(None, None))

    def test_build_exclude_system_playlists_clause(self):
        from rekordbox_collection_manager.utils import build_exclude_system_playlists_clause
        clause_p = build_exclude_system_playlists_clause(table_alias="p")
        self.assertIn("lower(p.Name) NOT IN ('cue analysis playlist')", clause_p)
        self.assertIn("CAST(p.ID AS TEXT) NOT IN ('200000')", clause_p)

        clause_none = build_exclude_system_playlists_clause(table_alias=None)
        self.assertIn("lower(Name) NOT IN ('cue analysis playlist')", clause_none)
        self.assertIn("CAST(ID AS TEXT) NOT IN ('200000')", clause_none)

    # --- Rekordbox 32-bit Numeric ID Helpers ---

    def test_is_valid_rekordbox_numeric_id(self):
        from rekordbox_collection_manager.utils import is_valid_rekordbox_numeric_id

        valid_values = [
            "1",
            "2026",
            "202612",
            "100000000",
            "2147483647",
            "3781003514",
            "4294967295",
            12345,
            4294967295,
        ]
        for val in valid_values:
            with self.subTest(valid=val):
                self.assertTrue(is_valid_rekordbox_numeric_id(val))

        invalid_values = [
            None,
            "",
            "   ",
            "0",
            "-1",
            "-12345",
            "0123",
            "4294967296",
            0,
            -5,
            4294967296,
            True,
            False,
            "12.34",
            "0e5b7510-0788-462c-a3bf-4a61552f4d34",
            "sess_test_101",
            "²³",
        ]
        for val in invalid_values:
            with self.subTest(invalid=val):
                self.assertFalse(is_valid_rekordbox_numeric_id(val))

    def test_generate_rekordbox_int32_id_range_and_uniqueness(self):
        from sqlalchemy import text
        from rekordbox_collection_manager.utils import (
            REKORDBOX_INT32_ID_MAX,
            REKORDBOX_INT32_ID_MIN,
            generate_rekordbox_int32_id,
            is_valid_rekordbox_numeric_id,
        )

        engine = create_engine("sqlite:///:memory:")
        generated = []
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE djmdPlaylist (ID VARCHAR(255) PRIMARY KEY);")
            for _ in range(20):
                new_id = generate_rekordbox_int32_id(conn, "djmdPlaylist")
                self.assertIsInstance(new_id, str)
                self.assertTrue(is_valid_rekordbox_numeric_id(new_id))
                self.assertGreaterEqual(int(new_id), REKORDBOX_INT32_ID_MIN)
                self.assertLessEqual(int(new_id), REKORDBOX_INT32_ID_MAX)
                conn.execute(text("INSERT INTO djmdPlaylist (ID) VALUES (:id);"), {"id": new_id})
                generated.append(new_id)

        self.assertEqual(len(set(generated)), 20)

    def test_generate_rekordbox_int32_id_avoids_collision(self):
        from rekordbox_collection_manager.utils import generate_rekordbox_int32_id

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE djmdPlaylist (ID VARCHAR(255) PRIMARY KEY);")
            conn.exec_driver_sql("INSERT INTO djmdPlaylist (ID) VALUES ('100000000');")
            with patch("rekordbox_collection_manager.utils.secrets.randbelow", side_effect=[0, 42]):
                new_id = generate_rekordbox_int32_id(conn, "djmdPlaylist")
            self.assertEqual(new_id, "100000042")

    def test_generate_rekordbox_int32_id_exhaustion_raises(self):
        from rekordbox_collection_manager.utils import generate_rekordbox_int32_id

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE djmdPlaylist (ID VARCHAR(255) PRIMARY KEY);")
            conn.exec_driver_sql("INSERT INTO djmdPlaylist (ID) VALUES ('100000000');")
            with patch("rekordbox_collection_manager.utils.secrets.randbelow", return_value=0):
                with self.assertRaises(RuntimeError):
                    generate_rekordbox_int32_id(conn, "djmdPlaylist", max_attempts=5)

    def test_generate_rekordbox_int32_id_rejects_invalid_identifiers(self):
        from rekordbox_collection_manager.utils import generate_rekordbox_int32_id

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE djmdPlaylist (ID VARCHAR(255) PRIMARY KEY);")
            for bad_table in ("djmdPlaylist; DROP TABLE djmdContent", "", "123bad", "djmdPlaylist\n"):
                with self.subTest(bad_table=bad_table):
                    with self.assertRaises(ValueError):
                        generate_rekordbox_int32_id(conn, bad_table)
            for bad_col in ("ID; --", "ID\n"):
                with self.subTest(bad_col=bad_col):
                    with self.assertRaises(ValueError):
                        generate_rekordbox_int32_id(conn, "djmdPlaylist", id_col=bad_col)
            for bad_attempts in (0, -1, True):
                with self.subTest(bad_attempts=bad_attempts):
                    with self.assertRaises(ValueError):
                        generate_rekordbox_int32_id(conn, "djmdPlaylist", max_attempts=bad_attempts)


if __name__ == "__main__":
    unittest.main()

