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
            Playlist(id: "400", name: "Peak Time", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t2"),
            Playlist(id: "100", name: "Warmup Edited", parentId: nil, seq: 5, isFolder: false, attribute: 0, updatedAt: "t2")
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

// MARK: - TursoSyncService Snapshot Helpers & Tests

private func tursoText(_ value: String?) -> [String: Any] {
    if let v = value {
        return ["type": "text", "value": v]
    }
    return ["type": "null"]
}

private func tursoInt(_ value: Int) -> [String: Any] {
    ["type": "integer", "value": String(value)]
}

private func tursoFloat(_ value: Double) -> [String: Any] {
    ["type": "float", "value": value]
}

private func tursoResult(rows: [[[String: Any]]]) -> [String: Any] {
    [
        "type": "ok",
        "response": [
            "type": "execute",
            "result": [
                "rows": rows
            ]
        ]
    ]
}

private func tursoTrackRow(id: String, title: String, playCount: Int = 1) -> [[String: Any]] {
    [
        tursoText(id),
        tursoText(title),
        tursoText("Artist"),
        tursoText("Album"),
        tursoText("Techno"),
        tursoFloat(130.0),
        tursoText("8A"),
        tursoInt(4),
        tursoText("Peak"),
        tursoInt(1),
        tursoInt(playCount),
        tursoText("2026-01-01"),
        tursoText("2026-01-02")
    ]
}

private func tursoPlaylistRow(id: String, name: String, parentId: String? = "root", seq: Int = 1) -> [[String: Any]] {
    [
        tursoText(id),
        tursoText(name),
        tursoText(parentId),
        tursoInt(seq),
        tursoInt(0),
        tursoInt(0),
        tursoText("2026-01-02")
    ]
}

private func tursoPlaylistTrackRow(id: String, playlistId: String, trackId: String, trackNo: Int = 1) -> [[String: Any]] {
    [
        tursoText(id),
        tursoText(playlistId),
        tursoText(trackId),
        tursoInt(trackNo)
    ]
}

private func tursoTagRow(id: String, name: String, parentId: String? = nil, seq: Int = 1) -> [[String: Any]] {
    [
        tursoText(id),
        tursoText(name),
        tursoText(parentId),
        tursoInt(seq),
        tursoText("2026-01-02")
    ]
}

private func tursoTrackTagRow(id: String, trackId: String, tagId: String) -> [[String: Any]] {
    [
        tursoText(id),
        tursoText(trackId),
        tursoText(tagId)
    ]
}

private func seedAllTables(_ db: LocalDatabase) {
    assertTrue(db.replaceTracks([
        makeTrack(id: "t_old", title: "Stale Track"),
        makeTrack(id: "t_keep", title: "Keep Track")
    ]), "seed tracks")
    assertTrue(db.replacePlaylists([
        Playlist(id: "p_old", name: "Stale Playlist", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t0"),
        Playlist(id: "p_keep", name: "Keep Playlist", parentId: "root", seq: 2, isFolder: false, attribute: 0, updatedAt: "t0")
    ]), "seed playlists")
    assertTrue(db.replacePlaylistTracks([
        PlaylistTrack(id: "pt_old", playlistId: "p_old", trackId: "t_old", trackNo: 1),
        PlaylistTrack(id: "pt_keep", playlistId: "p_keep", trackId: "t_keep", trackNo: 1)
    ]), "seed playlist_tracks")
    assertTrue(db.replaceTags([
        Tag(id: "g_old", name: "Stale Tag", parentId: nil, seq: 1, updatedAt: "t0"),
        Tag(id: "g_keep", name: "Keep Tag", parentId: nil, seq: 2, updatedAt: "t0")
    ]), "seed tags")
    assertTrue(db.replaceTrackTags([
        TrackTag(id: "tt_old", trackId: "t_old", tagId: "g_old"),
        TrackTag(id: "tt_keep", trackId: "t_keep", tagId: "g_keep")
    ]), "seed track_tags")
}

// 8. applyPulledSnapshot replaces and prunes stale rows across all 5 tables, skipping empty IDs
private func testApplyPulledSnapshotReplacesAndPrunesAllTables() {
    withTempDatabase { db, _ in
        seedAllTables(db)

        let payload: [[String: Any]] = [
            tursoResult(rows: [
                tursoTrackRow(id: "", title: "Empty Id Track"),
                tursoTrackRow(id: "t_keep", title: "Keep Track Updated", playCount: 7),
                tursoTrackRow(id: "t_new", title: "New Track", playCount: 2)
            ]),
            tursoResult(rows: [
                tursoPlaylistRow(id: "", name: "Empty Id Playlist"),
                tursoPlaylistRow(id: "p_keep", name: "Keep Playlist Updated", parentId: nil, seq: 3),
                tursoPlaylistRow(id: "p_new", name: "New Playlist", parentId: "root", seq: 4)
            ]),
            tursoResult(rows: [
                tursoPlaylistTrackRow(id: "pt_new", playlistId: "p_new", trackId: "t_new", trackNo: 1)
            ]),
            tursoResult(rows: [
                tursoTagRow(id: "", name: "Empty Id Tag"),
                tursoTagRow(id: "g_new", name: "New Tag", parentId: nil, seq: 1)
            ]),
            tursoResult(rows: [
                tursoTrackTagRow(id: "tt_new", trackId: "t_new", tagId: "g_new")
            ])
        ]

        do {
            let counts = try TursoSyncService.shared.applyPulledSnapshot(results: payload, to: db)
            assertEqual(counts.tracks, 2, "returned track count must exclude empty-id rows")
            assertEqual(counts.playlists, 2, "returned playlist count must exclude empty-id rows")
            assertEqual(counts.tags, 1, "returned tag count must exclude empty-id rows")
        } catch {
            fputs("Unexpected error in testApplyPulledSnapshotReplacesAndPrunesAllTables: \(error)\n", stderr)
            exit(1)
        }

        assertEqual(db.getAllTracks().map(\.id).sorted(), ["t_keep", "t_new"], "stale track must be pruned")
        assertEqual(db.getTrack(byId: "t_keep")?.title, "Keep Track Updated", "updated track title must persist")
        let playlists = db.getAllPlaylists()
        assertEqual(playlists.map(\.id).sorted(), ["p_keep", "p_new"], "stale playlist must be pruned")
        assertEqual(playlists.first { $0.id == "p_keep" }?.parentId, nil, "turso null parentId must decode as nil")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_old"), Set<String>(), "stale playlist_tracks must be pruned")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_new"), Set(["t_new"]), "new playlist_tracks must be persisted")
        assertEqual(db.getAllTags().map(\.id), ["g_new"], "stale tags must be pruned")
        assertEqual(db.getTrackIdsForTag(tagId: "g_old"), Set<String>(), "stale track_tags must be pruned")
        assertEqual(db.getTrackIdsForTag(tagId: "g_new"), Set(["t_new"]), "new track_tags must be persisted")
    }
}

// 9. applyPulledSnapshot throws on malformed payload without mutating any local table
private func testApplyPulledSnapshotThrowsOnMalformedPayloadWithoutMutatingDB() {
    withTempDatabase { db, _ in
        seedAllTables(db)

        // (a) Fewer than 5 results
        let shortPayload = [tursoResult(rows: [tursoTrackRow(id: "t_other", title: "Other")])]
        var threwShort = false
        do {
            _ = try TursoSyncService.shared.applyPulledSnapshot(results: shortPayload, to: db)
        } catch {
            threwShort = true
        }
        assertTrue(threwShort, "payload with < 5 results must throw")

        // (b) 5 results where results[3] (tags) is missing "rows"
        let malformedPayload: [[String: Any]] = [
            tursoResult(rows: [tursoTrackRow(id: "t_other", title: "Other")]),
            tursoResult(rows: [tursoPlaylistRow(id: "p_other", name: "Other")]),
            tursoResult(rows: []),
            ["type": "ok", "response": ["type": "execute", "result": ["cols": []]]],
            tursoResult(rows: [])
        ]
        var threwMalformed = false
        do {
            _ = try TursoSyncService.shared.applyPulledSnapshot(results: malformedPayload, to: db)
        } catch {
            threwMalformed = true
        }
        assertTrue(threwMalformed, "malformed tags result without rows must throw")

        // All 5 tables must remain completely untouched
        assertEqual(db.getAllTracks().map(\.id).sorted(), ["t_keep", "t_old"], "tracks untouched after malformed payload")
        assertEqual(db.getAllPlaylists().map(\.id).sorted(), ["p_keep", "p_old"], "playlists untouched after malformed payload")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_old"), Set(["t_old"]), "playlist_tracks untouched")
        assertEqual(db.getAllTags().map(\.id).sorted(), ["g_keep", "g_old"], "tags untouched")
        assertEqual(db.getTrackIdsForTag(tagId: "g_old"), Set(["t_old"]), "track_tags untouched")
    }
}

// 10. applyPulledSnapshot preserves entire local cache when remote returns empty rows
private func testApplyPulledSnapshotEmptyRemoteSnapshotPreservesLocalCache() {
    withTempDatabase { db, _ in
        seedAllTables(db)

        let emptyPayload: [[String: Any]] = [
            tursoResult(rows: []),
            tursoResult(rows: []),
            tursoResult(rows: []),
            tursoResult(rows: []),
            tursoResult(rows: [])
        ]

        do {
            let counts = try TursoSyncService.shared.applyPulledSnapshot(results: emptyPayload, to: db)
            assertEqual(counts.tracks, 0, "empty tracks count")
            assertEqual(counts.playlists, 0, "empty playlists count")
            assertEqual(counts.tags, 0, "empty tags count")
        } catch {
            fputs("Unexpected error in testApplyPulledSnapshotEmptyRemoteSnapshotPreservesLocalCache: \(error)\n", stderr)
            exit(1)
        }

        assertEqual(db.getAllTracks().map(\.id).sorted(), ["t_keep", "t_old"], "tracks preserved on empty remote snapshot")
        assertEqual(db.getAllPlaylists().map(\.id).sorted(), ["p_keep", "p_old"], "playlists preserved on empty remote snapshot")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_old"), Set(["t_old"]), "playlist_tracks preserved when playlists empty")
        assertEqual(db.getAllTags().map(\.id).sorted(), ["g_keep", "g_old"], "tags preserved on empty remote snapshot")
        assertEqual(db.getTrackIdsForTag(tagId: "g_old"), Set(["t_old"]), "track_tags preserved when tags empty")
    }
}

// 11. applyPulledSnapshot clears join tables when entities are present and join tables are empty
private func testApplyPulledSnapshotAllowsEmptyJoinTablesWhenEntitiesPresent() {
    withTempDatabase { db, _ in
        seedAllTables(db)

        let payload: [[String: Any]] = [
            tursoResult(rows: [tursoTrackRow(id: "t_only", title: "Only Track")]),
            tursoResult(rows: [tursoPlaylistRow(id: "p_only", name: "Only Playlist")]),
            tursoResult(rows: []),
            tursoResult(rows: [tursoTagRow(id: "g_only", name: "Only Tag")]),
            tursoResult(rows: [])
        ]

        do {
            let counts = try TursoSyncService.shared.applyPulledSnapshot(results: payload, to: db)
            assertEqual(counts.tracks, 1, "1 track")
            assertEqual(counts.playlists, 1, "1 playlist")
            assertEqual(counts.tags, 1, "1 tag")
        } catch {
            fputs("Unexpected error in testApplyPulledSnapshotAllowsEmptyJoinTablesWhenEntitiesPresent: \(error)\n", stderr)
            exit(1)
        }

        assertEqual(db.getAllTracks().map(\.id), ["t_only"], "new track persisted")
        assertEqual(db.getAllPlaylists().map(\.id), ["p_only"], "new playlist persisted")
        assertEqual(db.getAllTags().map(\.id), ["g_only"], "new tag persisted")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_old"), Set<String>(), "old playlist_tracks cleared")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_only"), Set<String>(), "playlist_tracks empty")
        assertEqual(db.getTrackIdsForTag(tagId: "g_old"), Set<String>(), "old track_tags cleared")
        assertEqual(db.getTrackIdsForTag(tagId: "g_only"), Set<String>(), "track_tags empty")
    }
}

// 12. applyPulledSnapshot preserves mobile_* while CREATE_PLAYLIST is PENDING and prunes once PROCESSED
private func testApplyPulledSnapshotRespectsPendingVsProcessedMobilePlaylist() {
    withTempDatabase { db, _ in
        let mobileId = db.createPlaylistLocally(name: "Mobile Crate", parentId: nil)
        db.addChangelogEvent(action: "CREATE_PLAYLIST", payload: ["name": "Mobile Crate"])

        let payload: [[String: Any]] = [
            tursoResult(rows: [tursoTrackRow(id: "t1", title: "Track 1")]),
            tursoResult(rows: [tursoPlaylistRow(id: "p1", name: "Remote Crate")]),
            tursoResult(rows: []),
            tursoResult(rows: [tursoTagRow(id: "g1", name: "Tag 1")]),
            tursoResult(rows: [])
        ]

        do {
            _ = try TursoSyncService.shared.applyPulledSnapshot(results: payload, to: db)
        } catch {
            fputs("Unexpected error on pending pull: \(error)\n", stderr)
            exit(1)
        }
        assertEqual(Set(db.getAllPlaylists().map(\.id)), Set([mobileId, "p1"]), "mobile_* preserved while PENDING")

        let eventId = db.getAllChangelogEvents()[0].id
        db.updateEventStatus(id: eventId, status: "PROCESSED", processedAt: "2026-01-02T00:00:00Z")

        do {
            _ = try TursoSyncService.shared.applyPulledSnapshot(results: payload, to: db)
        } catch {
            fputs("Unexpected error on processed pull: \(error)\n", stderr)
            exit(1)
        }
        assertEqual(db.getAllPlaylists().map(\.id), ["p1"], "mobile_* pruned once CREATE_PLAYLIST is PROCESSED")
    }
}

// 13. replacePlaylists prunes mobile_* when only non-CREATE_PLAYLIST events are PENDING
private func testReplacePlaylistsPrunesMobileWhenOnlyNonCreatePlaylistEventIsPending() {
    withTempDatabase { db, _ in
        let mobileId = db.createPlaylistLocally(name: "Orphan Mobile Crate", parentId: nil)
        db.addChangelogEvent(action: "UPDATE_TRACK", payload: ["track_id": "t1", "title": "Edited"])

        let remote = [
            Playlist(id: "700", name: "Remote Crate", parentId: "root", seq: 1, isFolder: false, attribute: 0, updatedAt: "t2")
        ]
        assertTrue(db.replacePlaylists(remote), "replacePlaylists should succeed")

        let remainingIds = db.getAllPlaylists().map(\.id)
        assertEqual(remainingIds, ["700"], "PENDING non-CREATE_PLAYLIST event must not keep stale mobile_* playlist")
        assertTrue(!remainingIds.contains(mobileId), "orphan mobile_* id must be pruned")
    }
}

// 14. applyPulledSnapshot throws and rolls back ALL 5 tables atomically on SQLite failure
private func testApplyPulledSnapshotRollsBackAllTablesAndThrowsOnSQLiteFailure() {
    withTempDatabase { db, dbPath in
        seedAllTables(db)

        execSQL(dbPath, """
        CREATE TRIGGER fail_snapshot_tt BEFORE INSERT ON track_tags WHEN NEW.id = 'boom'
        BEGIN SELECT RAISE(ABORT, 'simulated snapshot failure'); END;
        """)

        let payload: [[String: Any]] = [
            tursoResult(rows: [tursoTrackRow(id: "t_new", title: "New Track")]),
            tursoResult(rows: [tursoPlaylistRow(id: "p_new", name: "New Playlist")]),
            tursoResult(rows: [tursoPlaylistTrackRow(id: "pt_new", playlistId: "p_new", trackId: "t_new", trackNo: 1)]),
            tursoResult(rows: [tursoTagRow(id: "g_new", name: "New Tag")]),
            tursoResult(rows: [
                tursoTrackTagRow(id: "tt_ok", trackId: "t_new", tagId: "g_new"),
                tursoTrackTagRow(id: "boom", trackId: "t_new", tagId: "g_new")
            ])
        ]

        var didThrow = false
        do {
            _ = try TursoSyncService.shared.applyPulledSnapshot(results: payload, to: db)
        } catch {
            didThrow = true
        }
        assertTrue(didThrow, "applyPulledSnapshot must throw when SQLite write fails")

        assertEqual(db.getAllTracks().map(\.id).sorted(), ["t_keep", "t_old"], "tracks must roll back when later table fails")
        assertEqual(db.getAllPlaylists().map(\.id).sorted(), ["p_keep", "p_old"], "playlists must roll back when later table fails")
        assertEqual(db.getTrackIdsForPlaylist(playlistId: "p_old"), Set(["t_old"]), "playlist_tracks must roll back")
        assertEqual(db.getAllTags().map(\.id).sorted(), ["g_keep", "g_old"], "tags must roll back when track_tags fails")
        assertEqual(db.getTrackIdsForTag(tagId: "g_old"), Set(["t_old"]), "track_tags must roll back")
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
            ("testApplyPulledSnapshotReplacesAndPrunesAllTables", testApplyPulledSnapshotReplacesAndPrunesAllTables),
            ("testApplyPulledSnapshotThrowsOnMalformedPayloadWithoutMutatingDB", testApplyPulledSnapshotThrowsOnMalformedPayloadWithoutMutatingDB),
            ("testApplyPulledSnapshotEmptyRemoteSnapshotPreservesLocalCache", testApplyPulledSnapshotEmptyRemoteSnapshotPreservesLocalCache),
            ("testApplyPulledSnapshotAllowsEmptyJoinTablesWhenEntitiesPresent", testApplyPulledSnapshotAllowsEmptyJoinTablesWhenEntitiesPresent),
            ("testApplyPulledSnapshotRespectsPendingVsProcessedMobilePlaylist", testApplyPulledSnapshotRespectsPendingVsProcessedMobilePlaylist),
            ("testReplacePlaylistsPrunesMobileWhenOnlyNonCreatePlaylistEventIsPending", testReplacePlaylistsPrunesMobileWhenOnlyNonCreatePlaylistEventIsPending),
            ("testApplyPulledSnapshotRollsBackAllTablesAndThrowsOnSQLiteFailure", testApplyPulledSnapshotRollsBackAllTablesAndThrowsOnSQLiteFailure),
        ]
        for (name, fn) in tests {
            fn()
            print("PASS \(name)")
        }
        print("All \(tests.count) LocalDatabaseSyncTests passed.")
    }
}
