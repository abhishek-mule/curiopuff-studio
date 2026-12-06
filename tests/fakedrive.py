"""A tiny in-memory Drive transport for hermetic tests.

It implements just enough of the ``requests``-shaped surface that
``pipeline.drive.DriveClient`` uses: ``get(..., params=..., stream=...)``,
``status_code``, ``json()``, ``iter_content(size)`` and ``Range`` resume.
No network, no OAuth, no Google SDK.
"""
from __future__ import annotations

from typing import Any

from pipeline.drive import FILES_URL


class FakeResponse:
    def __init__(self, status_code: int = 200, *, body: bytes = b"",
                 payload: Any | None = None):
        self.status_code = status_code
        self._body = body
        self._payload = payload
        self.closed = False

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload

    def iter_content(self, chunk_size: int):
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start:start + chunk_size]

    def close(self) -> None:
        self.closed = True


class FakeSession:
    """Pages for ``files.list`` and bytes for ``files/<id>?alt=media``."""

    def __init__(self, *, files: dict[str, bytes] | None = None,
                 listing: list[dict[str, Any]] | None = None,
                 pages: list[dict[str, Any]] | None = None,
                 list_statuses: list[int] | None = None,
                 file_statuses: dict[str, list[int]] | None = None):
        self.files = files or {}
        self.pages = pages or [{"files": listing or []}]
        self.list_statuses = list(list_statuses or [])
        self.file_statuses = {k: list(v) for k, v in (file_statuses or {}).items()}
        self.calls: list[dict[str, Any]] = []
        self.download_starts: list[tuple[str, int]] = []

    def get(self, url: str, *, params: dict[str, Any] | None = None,
            headers: dict[str, str] | None = None, stream: bool = False,
            timeout: int | None = None):
        self.calls.append({
            "url": url, "params": params, "headers": headers,
            "stream": stream, "timeout": timeout,
        })

        if url == FILES_URL:
            status = self.list_statuses.pop(0) if self.list_statuses else 200
            if status != 200:
                return FakeResponse(status, payload={
                    "error": {"errors": [{"reason": _reason_for(status)}]},
                })
            token = (params or {}).get("pageToken")
            index = int(token) if token else 0
            if index >= len(self.pages):
                return FakeResponse(404, payload={"error": {"errors": [
                    {"reason": "notFound"},
                ]}})
            page = dict(self.pages[index])
            if index + 1 < len(self.pages):
                page["nextPageToken"] = str(index + 1)
            return FakeResponse(200, payload=page)

        if url.startswith(FILES_URL + "/"):
            file_id = url.split("?", 1)[0].rsplit("/", 1)[-1]
            queued = self.file_statuses.get(file_id)
            if queued:
                status = queued.pop(0)
                if status != 200:
                    return FakeResponse(status, payload={
                        "error": {"errors": [{"reason": _reason_for(status)}]},
                    })
            data = self.files.get(file_id)
            if data is None:
                return FakeResponse(404, payload={"error": {"errors": [
                    {"reason": "notFound"},
                ]}})
            rng = (headers or {}).get("Range")
            if rng:
                start = int(rng.split("=", 1)[1].split("-", 1)[0])
                self.download_starts.append((file_id, start))
                if start >= len(data):
                    return FakeResponse(416, payload={"error": {"errors": [
                        {"reason": "requestedRangeNotSatisfiable"},
                    ]}})
                return FakeResponse(206, body=data[start:])
            self.download_starts.append((file_id, 0))
            return FakeResponse(200, body=data)

        return FakeResponse(404, payload={"error": {"errors": [
            {"reason": "notFound"},
        ]}})


def _reason_for(status: int) -> str:
    return {
        401: "authError",
        403: "forbidden",
        404: "notFound",
        429: "rateLimitExceeded",
        500: "backendError",
        503: "backendError",
    }.get(status, "backendError")
