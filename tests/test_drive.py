"""Read-only Drive transport: pagination, HTTP failures and resumable bytes."""
from __future__ import annotations

import pytest

from pipeline import drive
from pipeline.drive import DriveClient, DriveError
from tests.fakedrive import FakeSession


def client(session: FakeSession, *, sleeps: list[float] | None = None) -> DriveClient:
    def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return DriveClient(session=session, sleep=sleep)


def _file(name: str, size: int = 10) -> dict:
    return {
        "id": f"id-{name}",
        "name": name,
        "size": str(size),
        "mimeType": "application/octet-stream",
        "modifiedTime": "2026-12-02T00:00:00Z",
    }


def test_list_folder_paginates_without_duplicates():
    session = FakeSession(pages=[
        {"files": [_file("a"), _file("b")]},
        {"files": [_file("c")]},
    ])
    files = client(session).list_folder("folder-id")
    assert [f.name for f in files] == ["a", "b", "c"]
    assert len(session.calls) == 2


def test_401_names_the_auth_command():
    session = FakeSession(list_statuses=[401])
    with pytest.raises(DriveError, match="rejected the credentials"):
        client(session).list_folder("folder-id")


def test_403_access_denied_is_not_retried():
    session = FakeSession(list_statuses=[403])
    with pytest.raises(DriveError, match="denied access"):
        client(session).list_folder("folder-id")
    assert len(session.calls) == 1


def test_404_names_the_folder():
    session = FakeSession(list_statuses=[404])
    with pytest.raises(DriveError, match="could not find"):
        client(session).list_folder("folder-id")


def test_429_is_retried_then_succeeds():
    sleeps: list[float] = []
    session = FakeSession(list_statuses=[429, 200], listing=[_file("a")])
    files = client(session, sleeps=sleeps).list_folder("folder-id")
    assert [f.name for f in files] == ["a"]
    assert sleeps and sleeps[0] > 0


def test_download_resumes_an_existing_part_file(tmp_path):
    data = b"0123456789abcdef"
    dest = tmp_path / "artifact.bin"
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(data[:5])

    session = FakeSession(files={"id-artifact": data})
    client(session).download("id-artifact", dest, expected_size=len(data))

    assert dest.read_bytes() == data
    assert not part.exists()
    assert session.download_starts == [("id-artifact", 5)]


def test_a_complete_part_file_is_accepted_after_416(tmp_path):
    data = b"complete"
    dest = tmp_path / "artifact.bin"
    dest.with_name(dest.name + ".part").write_bytes(data)

    session = FakeSession(files={"id-artifact": data})
    client(session).download("id-artifact", dest, expected_size=len(data))

    assert dest.read_bytes() == data
    assert session.download_starts == [("id-artifact", len(data))]


def test_incomplete_transfer_keeps_the_part_file_and_raises(tmp_path):
    data = b"short"
    dest = tmp_path / "artifact.bin"
    session = FakeSession(files={"id-artifact": data})

    with pytest.raises(DriveError, match="stopped at"):
        client(session).download("id-artifact", dest, expected_size=len(data) + 20)

    part = dest.with_name(dest.name + ".part")
    assert part.read_bytes() == data
    assert not dest.exists()


def test_auth_refuses_without_a_client_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(drive, "_client_secret_path",
                        lambda: tmp_path / "missing.json")
    with pytest.raises(DriveError, match="No Google OAuth client"):
        drive.auth()


def test_credentials_refuse_without_a_token(monkeypatch, tmp_path):
    monkeypatch.setattr(drive, "DRIVE_TOKEN", tmp_path / "missing-token.json")
    with pytest.raises(DriveError, match="No Drive token"):
        drive.credentials()
