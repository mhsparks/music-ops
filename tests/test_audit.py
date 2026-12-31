"""Tests for LMS playlist auditing and M3U parsing."""

from __future__ import annotations

from music_ops.audit import (
    analyze_lms_tracks,
    find_similar_artists,
    normalize_artist_key,
    parse_audit_output,
    parse_m3u_paths,
)


def test_parse_m3u_paths_handles_bom_comments_and_unicode() -> None:
    sample = (
        "\ufeff#CURTRACK 74\n"
        "#EXTM3U\n"
        "#EXTURL:file:///mnt/lms/music/Various/Rock.flac\n"
        "#EXTINF:131,Rock\n"
        "/mnt/lms/music/Various/Capital_Gold_Rock_’n’_Roll/04_Track.flac\n"
        "spotify://track:12345\n"
        "\n"
        "/mnt/lms/music/Bob_Marley_Wailers/Legend/02_No Woman No Cry.mp3\n"
    )
    assert parse_m3u_paths(sample) == [
        "/mnt/lms/music/Various/Capital_Gold_Rock_’n’_Roll/04_Track.flac",
        "/mnt/lms/music/Bob_Marley_Wailers/Legend/02_No Woman No Cry.mp3",
    ]


def test_parse_audit_output_extracts_missing_refs_and_totals() -> None:
    stdout = (
        "MISSING\t1978 (Peel).m3u\t/mnt/lms/music/Band/Album/01_Old.flac\nSUMMARY\t159\t4120\t78\n"
    )
    report = parse_audit_output(stdout)
    assert report.playlists_checked == 159
    assert report.tracks_checked == 4120
    assert report.skipped_uris == 78
    assert len(report.broken) == 1
    assert report.broken[0].playlist == "1978 (Peel).m3u"
    assert report.broken[0].missing_path == "/mnt/lms/music/Band/Album/01_Old.flac"


def test_find_similar_artists_catches_accents_punctuation_and_the() -> None:
    assert normalize_artist_key("José González") == normalize_artist_key("Jose Gonzalez")
    assert normalize_artist_key("Belle & Sebastian") == normalize_artist_key("Belle and Sebastian")
    assert normalize_artist_key("The Cure") == normalize_artist_key("Cure")

    groups = find_similar_artists(
        [
            "José González",
            "Jose Gonzalez",
            "Belle & Sebastian",
            "Belle and Sebastian",
            "R.E.M.",
            "REM",
            "New Order",
        ]
    )
    assert ("Belle & Sebastian", "Belle and Sebastian") in groups
    assert ("Jose Gonzalez", "José González") in groups
    assert ("R.E.M.", "REM") in groups
    assert len(groups) == 3


def test_analyze_lms_tracks_detects_missing_rg_art_year_and_genre() -> None:
    tracks = [
        {
            "url": "file:///mnt/lms/music/Good_Band/Clean_Album/01.flac",
            "artist": "Good Band",
            "album": "Clean Album",
            "genre": "Indie Pop",
            "year": "2024",
            "artwork_track_id": "75f1f721",
            "replay_gain": -6.5,
        },
        {
            "url": "file:///mnt/lms/music/Old_Band/Rough_Album/01.flac",
            "artist": "Old Band",
            "album": "Rough Album",
            "genre": "Shoegaze",
            "year": "0",
        },
    ]
    report = analyze_lms_tracks(
        tracks,
        pi_music_dir="/mnt/lms/music",
        canonical_genres={"indie pop", "indie rock"},
    )
    assert report.tracks_scanned == 2
    assert report.albums_scanned == 2
    assert [i.album_relpath for i in report.missing_replaygain] == ["Old_Band/Rough_Album"]
    assert [i.album_relpath for i in report.missing_coverart] == ["Old_Band/Rough_Album"]
    assert [i.album_relpath for i in report.missing_year] == ["Old_Band/Rough_Album"]
    assert [i.album_relpath for i in report.bad_genre] == ["Old_Band/Rough_Album"]
