"""Tests for the Lyrion Music Server JSON-RPC client."""

from __future__ import annotations

import json

import httpx
import pytest

from music_ops.lms import LmsClient


def test_server_status_parses_lms_response() -> None:
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": 1,
                "result": {
                    "version": "9.1.1",
                    "info total songs": 49248,
                    "info total albums": 4293,
                    "info total artists": 6062,
                    "info total genres": 19,
                    "player count": 2,
                    "info total duration": 11358266.5,
                    "lastscan": "1797888213",
                },
            },
        )

    client = LmsClient("http://192.168.11.11:9000", transport=httpx.MockTransport(handler))
    status = client.server_status()

    assert status.version == "9.1.1"
    assert status.songs == 49248
    assert status.genres == 19
    assert seen_payloads[0]["params"] == ["", ["serverstatus", 0, 0]]


def test_trigger_rescan_rejects_wipecache() -> None:
    client = LmsClient("http://192.168.11.11:9000")
    with pytest.raises(ValueError, match="Unsupported rescan mode"):
        client.trigger_rescan("wipecache")


def test_playlist_count_requests_one_item() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"id": 1, "result": {"count": 159}})

    client = LmsClient("http://192.168.11.11:9000", transport=httpx.MockTransport(handler))
    assert client.playlist_count() == 159
    assert seen[0]["params"] == ["", ["playlists", 0, 1]]
