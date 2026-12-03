"""Start both local implementations and a common landing page; stop children on exit."""
import argparse
import functools
import http.server
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]


def launch(no_browser=False, smoke=False):
    projects = [ROOT / "subgroup_one_OpenAI_SDK", ROOT / "subgroup_two_LangChain"]
    executables = [p / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python") for p in projects]
    if not all(p.exists() for p in executables):
        raise RuntimeError("请先按 README 安装两个子项目的依赖")
    for port in (7860, 8000, 8080):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
           "GRADIO_ANALYTICS_ENABLED": "False", "GRADIO_SERVER_PORT": "7860"}
    env.setdefault("CAMPUS_NOW", "2026-12-07T07:45:00+08:00")
    db = env.get("CAMPUS_DB") or str(ROOT / "database/local/campus-v2.sqlite")
    env["CAMPUS_DB"] = env["AGENT_DB_PATH"] = str(Path(db).resolve())
    subprocess.run([executables[0], ROOT / "database/campus_dataset.py", "--db", env["CAMPUS_DB"]], env=env, check=True)
    commands = [[executables[0], "-m", "uvicorn", "app.hybrid_api:app", "--host", "127.0.0.1", "--port", "7860"], [executables[1], "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"]]
    children = []
    server = None
    try:
        for command, project in zip(commands, projects):
            children.append(subprocess.Popen(command, cwd=project, env=env))
        for port in (7860, 8000):
            deadline = time.monotonic() + 60
            while True:
                if any(p.poll() is not None for p in children):
                    raise RuntimeError("子项目启动失败，请查看上方错误")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1):
                        break
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError(f"等待端口 {port} 超时")
                    time.sleep(0.3)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "web"))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 8080), handler)
        print("统一入口：http://127.0.0.1:8080 · Ctrl+C 停止两条路线", flush=True)
        if smoke:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            with urllib.request.urlopen("http://127.0.0.1:8080/") as response:
                assert response.status == 200 and "校园空间" in response.read().decode()
            server.shutdown()
            print("PASS: both app pages and shared portal returned HTTP 200", flush=True)
        else:
            if not no_browser:
                webbrowser.open("http://127.0.0.1:8080")
            server.serve_forever()
    finally:
        if server:
            server.server_close()
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="Check all three pages then stop")
    args = parser.parse_args()
    try:
        launch(args.no_browser, args.smoke)
    except KeyboardInterrupt:
        pass
