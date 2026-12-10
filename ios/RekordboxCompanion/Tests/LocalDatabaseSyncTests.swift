import Foundation
import SQLite3

private func assertEqual<T: Equatable>(_ actual: T, _ expected: T, _ message: String, file: String = #file, line: Int = #line) {
    if actual != expected {
        fputs("ASSERTION FAILED (\(file):\(line)): \(message) — expected \(expected), got \(actual)\n", stderr)
        exit(1)
    }
}

private func assertTrue(_ condition: Bool, _ message: String, file: String = #file, line: Int = #line) {
    if !condition {
        fputs("ASSERTION FAILED (\(file):\(line)): \(message)\n", stderr)
        exit(1)
    }
}

private func withTempDatabase(_ body: (LocalDatabase, String) -> Void) {
    let tempDir = FileManager.default.temporaryDirectory
    let dbURL = tempDir.appendingPathComponent("rb_test_\(UUID().uuidString).sqlite")
    defer {
        try? FileManager.default.removeItem(at: dbURL)
    }
    let db = LocalDatabase(dbPath: dbURL.path)
    body(db, dbURL.path)
}

private func execSQL(_ dbPath: String, _ sql: String) {
    var rawDb: OpaquePointer?
    guard sqlite3_open(dbPath, &rawDb) == SQLITE_OK, let handle = rawDb else {
        fputs("Failed to open raw sqlite handle at \(dbPath)\n", stderr)
        exit(1)
    }
    defer { sqlite3_close(handle) }
    var errMsg: UnsafeMutablePointer<CChar>?
    if sqlite3_exec(handle, sql, nil, nil, &errMsg) != SQLITE_OK {
        let msg = errMsg.map { String(cString: $0) } ?? "unknown error"
        sqlite3_free(errMsg)
        fputs("SQLite exec failed: \(msg)\nSQL: \(sql)\n", stderr)
        exit(1)
    }
}

private func makeTrack(
    id: String,
    title: String,
    artist: String = "Artist",
    djPlayCount: Int = 1
) -> Track {
    Track(
        id: id,
        title: title,
        artist: artist,
        album: "Album",
        genre: "Techno",
        bpm: 130.0,
        keyName: "8A",
        rating: 4,
        comment: "Peak",
        colorId: 1,
        djPlayCount: djPlayCount,
        dateAdded: "2026-01-01",
        updatedAt: "2026-01-02"
    )
}

// 1. replacePlaylists prunes deleted playlists and updates existing ones
private func testReplacePlaylistsPrunesDeletedAndUpdatesExisting() {
    withTempDatabase { db, _ in
        let initial = [
            Playlist(id: "100", name: "Warmup", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t1"),
            Playlist(id: "200", name: "Deleted Set", parentId: "root", seq: 2, isFolder: false, attribute: 0, updatedAt: "t1"),
            Playlist(id: "300", name: "Folder A", parentId: nil, seq: 3, isFolder: true, attribute: 1, updatedAt: "t1")
        ]
        assertTrue(db.replacePlaylists(initial), "initial replacePlaylists should succeed")

        let updatedSnapshot = [
            Playlist(id: "100", name: "Warmup Edited", parentId: nil, seq: 5, isFolder: false, attribute: 0, updatedAt: "t2"),
            Playlist(id: "400", name: "Peak Time", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t2")
        ]
        let ok = db.replacePlaylists(updatedSnapshot)
        assertTrue(ok, "replacePlaylists with non-empty snapshot should succeed")

        let current = db.getAllPlaylists()
        assertEqual(current.map(\.id).sorted(), ["100", "400"], "deleted playlists 200 and 300 must be pruned")
        let p100 = current.first { $0.id == "100" }
        assertEqual(p100?.name, "Warmup Edited", "updated playlist name should be persisted")
        assertEqual(p100?.parentId, nil, "nullable parentId must clear properly across loop iterations")
        assertEqual(p100?.seq, 5, "updated seq should be persisted")
    }
}

// 2. replacePlaylists guards against empty snapshots
private func testReplacePlaylistsEmptySnapshotGuard() {
    withTempDatabase { db, _ in
        let initial = [
            Playlist(id: "100", name: "Keep Me", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t1"),
            Playlist(id: "101", name: "Keep Me Too", parentId: "root", seq: 2, isFolder: false, attribute: 0, updatedAt: "t1")
        ]
        assertTrue(db.replacePlaylists(initial), "seed playlists should succeed")

        let ok = db.replacePlaylists([])
        assertEqual(ok, false, "empty snapshot must return false and not wipe playlists")
        assertEqual(db.getAllPlaylists().map(\.id).sorted(), ["100", "101"], "existing playlists must remain untouched")
    }
}

// 3. replacePlaylists preserves mobile_* playlists while CREATE_PLAYLIST is PENDING (and prunes decoy mobileX_*)
private func testReplacePlaylistsPreservesMobilePrefixWhileCreatePlaylistPending() {
    withTempDatabase { db, _ in
        let initial = [
            Playlist(id: "100", name: "Old Remote", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t1"),
            Playlist(id: "mobileX_9999", name: "Decoy", parentId: nil, seq: 2, isFolder: false, attribute: 0, updatedAt: "t1")
        ]
        assertTrue(db.replacePlaylists(initial), "seed playlists should succeed")

        let mobileId = db.createPlaylistLocally(name: "Offline Set", parentId: nil)
        assertTrue(mobileId.hasPrefix("mobile_"), "createPlaylistLocally must create mobile_* id")
        db.addChangelogEvent(action: "CREATE_PLAYLIST", payload: ["name": "Offline Set"])

        let newRemote = [
            Playlist(id: "500", name: "New Remote", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t2")
        ]
        assertTrue(db.replacePlaylists(newRemote), "replacePlaylists should succeed with pending CREATE_PLAYLIST")

        let remainingIds = Set(db.getAllPlaylists().map(\.id))
        assertEqual(remainingIds, Set([mobileId, "500"]), "should keep pending mobile_* and new remote, pruning old remote and mobileX_* decoy")
    }
}

// 4. replacePlaylists prunes mobile_* playlists once CREATE_PLAYLIST is no longer PENDING
private func testReplacePlaylistsPrunesMobilePlaylistsOnceCreatePlaylistProcessed() {
    withTempDatabase { db, _ in
        let mobileId = db.createPlaylistLocally(name: "Offline Set", parentId: nil)
        db.addChangelogEvent(action: "CREATE_PLAYLIST", payload: ["name": "Offline Set"])
        let events = db.getAllChangelogEvents()
        assertEqual(events.count, 1, "expected 1 changelog event")
        db.updateEventStatus(id: events[0].id, status: "PROCESSED", processedAt: "2026-01-02T00:00:00Z")

        let remote = [
            Playlist(id: "600", name: "Offline Set", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t2")
        ]
        assertTrue(db.replacePlaylists(remote), "replacePlaylists should succeed")

        let remainingIds = db.getAllPlaylists().map(\.id)
        assertEqual(remainingIds, ["600"], "mobile_* row must be pruned once CREATE_PLAYLIST is PROCESSED")
        assertTrue(!remainingIds.contains(mobileId), "old mobile_* id should be gone")
    }
}

// 5. replaceTags prunes deleted tags and guards empty snapshot
private func testReplaceTagsPrunesDeletedAndGuardsEmptySnapshot() {
    withTempDatabase { db, _ in
        let initial = [
            Tag(id: "1", name: "Acid", parentId: "10", seq: 1, updatedAt: "t1"),
            Tag(id: "2", name: "Breakbeat", parentId: "10", seq: 2, updatedAt: "t1"),
            Tag(id: "3", name: "Category", parentId: nil, seq: 1, updatedAt: "t1")
        ]
        assertTrue(db.replaceTags(initial), "initial replaceTags should succeed")

        let updated = [
            Tag(id: "1", name: "Acid Techno", parentId: nil, seq: 2, updatedAt: "t2")
        ]
        assertTrue(db.replaceTags(updated), "replaceTags with non-empty snapshot should succeed")

        let tags = db.getAllTags()
        assertEqual(tags.count, 1, "stale tags 2 and 3 should be pruned")
        assertEqual(tags.first?.name, "Acid Techno", "updated tag name should persist")
        assertEqual(tags.first?.parentId, nil, "parentId should clear cleanly")

        assertEqual(db.replaceTags([]), false, "empty tags snapshot must return false")
        assertEqual(db.getAllTags().map(\.id), ["1"], "existing tag must remain untouched on empty snapshot")
    }
}

// 6. replaceTracks prunes deleted, filters streaming, clamps play count, and guards empty/streaming-only snapshots
private func testReplaceTracksPrunesDeletedFiltersStreamingClampsPlayCountAndGuardsEmpty() {
    withTempDatabase { db, _ in
        let initial = [
            makeTrack(id: "10", title: "Old Track A", djPlayCount: 2),
            makeTrack(id: "20", title: "Old Track B", djPlayCount: 4)
        ]
        assertTrue(db.replaceTracks(initial), "initial replaceTracks should succeed")

        let valid = makeTrack(id: "30", title: "Fresh Track", djPlayCount: -3)
        let streaming = makeTrack(id: "40", title: "spotify track", djPlayCount: 1)
        assertTrue(db.replaceTracks([valid, streaming]), "replaceTracks with valid + streaming should succeed")

        let current = db.getAllTracks()
        assertEqual(current.map(\.id), ["30"], "old tracks and streaming tracks must be excluded/pruned")
        assertEqual(current.first?.djPlayCount, 0, "negative play count must be clamped to 0")

        assertEqual(db.replaceTracks([]), false, "empty track snapshot must return false")
        assertEqual(db.replaceTracks([streaming]), false, "streaming-only snapshot must return false")
        assertEqual(db.getAllTracks().map(\.id), ["30"], "existing track must remain intact when guard triggers")
    }
}

// 7. Atomic rollback on SQLite error across all replace* methods
private func testAtomicRollbackOnSQLiteError() {
    withTempDatabase { db, dbPath in
        // Seed initial data for every table
        let seedTracks = [makeTrack(id: "t1", title: "Seed Track")]
        let seedPlaylists = [Playlist(id: "p1", name: "Seed Playlist", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t1")]
        let seedTags = [Tag(id: "g1", name: "Seed Tag", parentId: nil, seq: 1, updatedAt: "t1")]
        let seedPT = [PlaylistTrack(id: "pt1", playlistId: "p1", trackId: "t1", trackNo: 1)]
        let seedTT = [TrackTag(id: "tt1", trackId: "t1", tagId: "g1")]

        assertTrue(db.replaceTracks(seedTracks), "seed tracks")
        assertTrue(db.replacePlaylists(seedPlaylists), "seed playlists")
        assertTrue(db.replaceTags(seedTags), "seed tags")
        assertTrue(db.replacePlaylistTracks(seedPT), "seed playlist_tracks")
        assertTrue(db.replaceTrackTags(seedTT), "seed track_tags")

        // Install BEFORE INSERT abort triggers on 'boom' for all 5 tables
        execSQL(dbPath, """
        CREATE TRIGGER fail_tracks BEFORE INSERT ON tracks WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
        CREATE TRIGGER fail_playlists BEFORE INSERT ON playlists WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
        CREATE TRIGGER fail_tags BEFORE INSERT ON tags WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
        CREATE TRIGGER fail_playlist_tracks BEFORE INSERT ON playlist_tracks WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
        CREATE TRIGGER fail_track_tags BEFORE INSERT ON track_tags WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
        """)

        assertEqual(
            db.replaceTracks([makeTrack(id: "t2", title: "New"), makeTrack(id: "boom", title: "Boom")]),
            false,
            "replaceTracks must return false when INSERT aborts"
        )
        assertEqual(db.getAllTracks().map(\.id), ["t1"], "tracks must rollback to seed on failure")

        assertEqual(
            db.replacePlaylists([
                Playlist(id: "p2", name: "New", parentId: nil, seq: 1, isFolder: false, attribute: 0, updatedAt: "t2"),
                Playlist(id: "boom", name: "Boom", parentId: nil, seq: 2, isFolder: false, attribute: 0, updatedAt: "t2")
            ]),
            false,
            "replacePlaylists must return false when INSERT aborts"
        )
        assertEqual(db.getAllPlaylists().map(\.id), ["p1"], "playlists must rollback to seed on failure")

        assertEqual(
            db.replaceTags([
                Tag(id: "g2", name: "New", parentId: nil, seq: 1, updatedAt: "t2"),
                Tag(id: "boom", name: "Boom", parentId: nil, seq: 2, updatedAt: "t2")
            ]),
            false,
            "replaceTags must return false when INSERT aborts"
        )
        assertEqual(db.getAllTags().map(\.id), ["g1"], "tags must rollback to seed on failure")

        assertEqual(
            db.replacePlaylistTracks([
                PlaylistTrack(id: "pt2", playlistId: "p1", trackId: "t2", trackNo: 1),
                PlaylistTrack(id: "boom", playlistId: "p1", trackId: "t1", trackNo: 2)
            ]),
            false,
            "replacePlaylistTracks must return false when INSERT aborts"
        )
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p1"), Set(["t1"]), "playlist_tracks must rollback to seed on failure")

        assertEqual(
            db.replaceTrackTags([
                TrackTag(id: "tt2", trackId: "t1", tagId: "g2"),
                TrackTag(id: "boom", trackId: "t1", tagId: "g1")
            ]),
            false,
            "replaceTrackTags must return false when INSERT aborts"
        )
        assertEqual(db.getTrackIdsForTag(tagId: "g1"), Set(["t1"]), "track_tags must rollback to seed on failure")
    }
}

@main
struct LocalDatabaseSyncTestRunner {
    static func main() {
        let tests: [(String, () -> Void)] = [
            ("testReplacePlaylistsPrunesDeletedAndUpdatesExisting", testReplacePlaylistsPrunesDeletedAndUpdatesExisting),
            ("testReplacePlaylistsEmptySnapshotGuard", testReplacePlaylistsEmptySnapshotGuard),
            ("testReplacePlaylistsPreservesMobilePrefixWhileCreatePlaylistPending", testReplacePlaylistsPreservesMobilePrefixWhileCreatePlaylistPending),
            ("testReplacePlaylistsPrunesMobilePlaylistsOnceCreatePlaylistProcessed", testReplacePlaylistsPrunesMobilePlaylistsOnceCreatePlaylistProcessed),
            ("testReplaceTagsPrunesDeletedAndGuardsEmptySnapshot", testReplaceTagsPrunesDeletedAndGuardsEmptySnapshot),
            ("testReplaceTracksPrunesDeletedFiltersStreamingClampsPlayCountAndGuardsEmpty", testReplaceTracksPrunesDeletedFiltersStreamingClampsPlayCountAndGuardsEmpty),
            ("testAtomicRollbackOnSQLiteError", testAtomicRollbackOnSQLiteError),
        ]
        for (name, fn) in tests {
            fn()
            print("PASS \(name)")
        }
        print("All \(tests.count) LocalDatabaseSyncTests passed.")
    }
}
