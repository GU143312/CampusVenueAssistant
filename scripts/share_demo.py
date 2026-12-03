"""Password-protected, temporary sharing of the offline Windows demo."""
import argparse
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from datetime import datetime, timezone

from app.credentials import (
    CredentialError, _protect, _unprotect, _restrict_to_current_user, credential_path,
)
from storage.repository import ROOT

MAGIC = b"CVA-SHARE-1\x00"
PORT = 7861


def access_path():
    # Separate from the API configuration. Never read credentials.dpapi.
    return credential_path().with_name("share-session.dpapi")


def save_access(session):
    encrypted = MAGIC + _protect(json.dumps(session).encode("utf-8"))
    target = access_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="share-", suffix=".dpapi", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        _restrict_to_current_user(temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def read_access():
    try:
        with access_path().open("rb") as stream:
            encrypted = stream.read(65537)
    except FileNotFoundError:
        raise CredentialError("No saved sharing session. Start Run-SharedDemo.ps1 first.") from None
    if len(encrypted) > 65536 or not encrypted.startswith(MAGIC):
        raise CredentialError("Invalid sharing session. Start a new session.")
    try:
        session = json.loads(_unprotect(encrypted[len(MAGIC):]))
        if session["version"] != 1 or not all(isinstance(session[k], str) and session[k] for k in ("url", "username", "password", "stop_name")):
            raise ValueError
        if Path(session["stop_name"]).name != session["stop_name"] or not session["stop_name"].startswith("share-stop-"):
            raise ValueError
        return session
    except (ValueError, KeyError, TypeError):
        raise CredentialError("Invalid sharing session. Start a new session.") from None


def launch_options(username, password):
    if not username or len(password) < 16:
        raise ValueError("Sharing requires a generated password of at least 16 characters.")
    return dict(
        server_name="127.0.0.1", server_port=PORT, share=True,
        auth=(username, password),
        auth_message="Campus Venue Assistant: simulated data, read-only course demo. Ask the presenter for access.",
        inbrowser=False, prevent_thread_lock=True, show_error=False,
        enable_monitoring=False, mcp_server=False,
        max_threads=8, max_file_size="1mb", footer_links=[],
        # No file outputs are needed. Block /file access to the user profile and project.
        blocked_paths=[str(Path.home()), str(ROOT)], allowed_paths=[],
    )


def run():
    access_path()  # Fail before creating a tunnel when Windows storage is unavailable.
    os.chdir(ROOT)
    os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"
    os.environ["CAMPUS_NOW"] = "2026-10-20T09:00:00+08:00"
    os.environ["CAMPUS_DB"] = str(ROOT / "data/demo.sqlite")
    for name in ("OPENAI_API_KEY", "AGENT_MODEL"):
        os.environ.pop(name, None)
    if not Path(os.environ["CAMPUS_DB"]).is_file():
        raise RuntimeError("Demo database missing. Run scripts.seed --base-date 2026-10-20 first.")
    from app.ui import build_ui
    demo = build_ui().queue(max_size=16, default_concurrency_limit=2)
    username, password = "proposal", secrets.token_urlsafe(18)
    stop_name = "share-stop-" + secrets.token_hex(12)
    stop_file = ROOT / "work" / stop_name
    stop_file.parent.mkdir(exist_ok=True)
    try:
        _, local_url, public_url = demo.launch(**launch_options(username, password))
        if not public_url or not public_url.startswith("https://"):
            raise RuntimeError("No HTTPS sharing URL was created. Check the network and retry.")
        save_access(dict(version=1, url=public_url, local_url=local_url,
            username=username, password=password, pid=os.getpid(), stop_name=stop_name,
            started_at=datetime.now(timezone.utc).isoformat()))
        print(f"SHARE_READY {public_url}", flush=True)
        print("View login details: python -m scripts.share_demo --access", flush=True)
        print("Keep this process running. Stop: python -m scripts.share_demo --stop", flush=True)
        while not stop_file.exists():
            time.sleep(0.5)
    finally:
        demo.close()
        # Gradio registers an exit hook, but stop the tunnel immediately as well.
        from gradio.tunneling import CURRENT_TUNNELS
        for tunnel in CURRENT_TUNNELS:
            if tunnel.local_port == PORT:
                tunnel.kill()
        stop_file.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--access", action="store_true", help="Show the last session's URL and demo password in your terminal")
    actions.add_argument("--stop", action="store_true", help="Ask the saved sharing session to shut down")
    args = parser.parse_args()
    if args.access or args.stop:
        session = read_access()
        if args.access:
            print("Last saved session (availability is not guaranteed):")
            print(f"URL: {session['url']}\nUsername: {session['username']}\nPassword: {session['password']}")
        else:
            (ROOT / "work").mkdir(exist_ok=True)
            (ROOT / "work" / session["stop_name"]).touch()
            print("Stop requested for the saved sharing session.")
    else:
        run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (CredentialError, RuntimeError, OSError) as exc:
        raise SystemExit(str(exc)) from None
