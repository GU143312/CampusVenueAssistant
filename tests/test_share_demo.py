import sys

import pytest

from app.credentials import CredentialError
from scripts.share_demo import access_path, launch_options, read_access, save_access


def test_share_requires_auth_and_blocks_files():
    options = launch_options("proposal", "synthetic-demo-password")
    assert options["share"] and options["auth"] == ("proposal", "synthetic-demo-password")
    assert options["server_name"] == "127.0.0.1" and options["server_port"] == 7861
    assert options["blocked_paths"] and not options["allowed_paths"]
    assert options["enable_monitoring"] is False and options["mcp_server"] is False
    with pytest.raises(ValueError):
        launch_options("proposal", "")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI storage")
def test_share_session_encrypted_and_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    session = dict(version=1, url="https://example.invalid", username="proposal",
        password="synthetic-demo-password", stop_name="share-stop-test")
    save_access(session)
    assert read_access() == session
    assert b"synthetic-demo-password" not in access_path().read_bytes()
    assert not access_path().with_name("credentials.dpapi").exists()
    raw = access_path().read_bytes()
    access_path().write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with pytest.raises(CredentialError):
        read_access()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI storage")
def test_share_rejects_stop_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    save_access(dict(version=1, url="https://example.invalid", username="proposal",
        password="synthetic-demo-password", stop_name="../share-stop-test"))
    with pytest.raises(CredentialError):
        read_access()
