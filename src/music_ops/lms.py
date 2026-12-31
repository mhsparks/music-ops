"""Lyrion Music Server (LMS) JSON-RPC API client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class LmsStatus:
    version: str
    songs: int
    albums: int
    artists: int
    genres: int
    players: int
    duration_seconds: float
    last_scan: str


class LmsError(RuntimeError):
    """Raised when the LMS JSON-RPC API returns an error or unreachable response."""


class LmsClient:
    """Lightweight client for LMS's /jsonrpc.js endpoint."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.endpoint = f"{self.base_url}/jsonrpc.js"
        self.timeout = timeout
        self._transport = transport

    def request(self, command: list[str | int], player_id: str = "") -> dict[str, Any]:
        """Execute a raw LMS slim.request JSON-RPC call."""
        payload = {
            "id": 1,
            "method": "slim.request",
            "params": [player_id, command],
        }
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(self.endpoint, json=payload)
                response.raise_for_status()
                body = response.json()
        except httpx.HTTPError as exc:
            raise LmsError(f"LMS request failed ({self.endpoint}): {exc}") from exc
        except ValueError as exc:
            raise LmsError(f"LMS returned invalid JSON: {exc}") from exc

        if "error" in body and body["error"] is not None:
            raise LmsError(f"LMS JSON-RPC error: {body['error']}")
        return dict(body.get("result", {}))

    def server_status(self) -> LmsStatus:
        """Fetch server version and library counts."""
        res = self.request(["serverstatus", 0, 0])
        return LmsStatus(
            version=str(res.get("version", "unknown")),
            songs=int(res.get("info total songs", 0)),
            albums=int(res.get("info total albums", 0)),
            artists=int(res.get("info total artists", 0)),
            genres=int(res.get("info total genres", 0)),
            players=int(res.get("player count", 0)),
            duration_seconds=float(res.get("info total duration", 0.0)),
            last_scan=str(res.get("lastscan", "")),
        )

    def get_pref(self, name: str) -> Any:
        """Read a server preference value."""
        res = self.request(["pref", name, "?"])
        return res.get("_p2")

    def playlist_count(self) -> int:
        """Return total number of saved LMS playlists."""
        # LMS omits `count` when itemsPerResponse is 0; request 1 item to populate `count`.
        res = self.request(["playlists", 0, 1])
        return int(res.get("count", 0))

    def list_titles(
        self,
        *,
        tags: str = "alugyXYJ",
        batch_size: int = 2500,
    ) -> list[dict[str, Any]]:
        """Fetch all library track records from LMS in paginated batches."""
        all_titles: list[dict[str, Any]] = []
        start = 0
        total: int | None = None

        while total is None or start < total:
            res = self.request(["titles", start, batch_size, f"tags:{tags}"])
            if total is None:
                total = int(res.get("count", 0))
            batch = list(res.get("titles_loop", []))
            if not batch:
                break
            all_titles.extend(batch)
            start += len(batch)

        return all_titles

    def list_artists(self, *, batch_size: int = 2500) -> list[str]:
        """Fetch all artist names known to LMS."""
        names: list[str] = []
        start = 0
        total: int | None = None

        while total is None or start < total:
            res = self.request(["artists", start, batch_size])
            if total is None:
                total = int(res.get("count", 0))
            batch = list(res.get("artists_loop", []))
            if not batch:
                break
            for entry in batch:
                artist = str(entry.get("artist", "")).strip()
                if artist:
                    names.append(artist)
            start += len(batch)

        return names

    def trigger_rescan(self, mode: str = "rescan") -> dict[str, Any]:
        """Trigger a safe incremental LMS rescan ('rescan' or 'playlists')."""
        allowed = {"rescan", "playlists"}
        if mode not in allowed:
            raise ValueError(
                f"Unsupported rescan mode {mode!r}; allowed modes are {sorted(allowed)}."
            )
        return self.request([mode])
