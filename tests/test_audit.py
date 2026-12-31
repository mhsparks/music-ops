"""Tests for LMS playlist auditing and M3U parsing."""

from __future__ import annotations

from music_ops.audit import parse_audit_output, parse_m3u_paths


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
