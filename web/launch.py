"""Launch the local web UI and its BGE and game services."""
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
BGE_PORT = int(os.environ.get("MALMOI_BGE_PORT", "8010"))
GAME_PORT = int(os.environ.get("MALMOI_GAME_PORT", "8002"))


def health(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        body = json.loads(response.read(16384))
        return body if response.status == 200 and isinstance(body, dict) else {}
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return {}
    finally:
        connection.close()


def model_ready():
    body = health(BGE_PORT)
    return (body.get("status") == "ok" and body.get("backend") == "bge-m3-dense"
            and body.get("revision") == "5617a9f")


def game_ready():
    return health(GAME_PORT).get("status") == "ok"


def wait_until_ready(child, ready, label, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"{label} 서버가 시작 중 종료됐습니다.")
        if ready():
            return
        time.sleep(0.5)
    raise RuntimeError(f"{label} 서버 시작 시간이 초과됐습니다.")


def main():
    model = None
    web = None
    game = None
    try:
        if not model_ready():
            print("BGE 검색 서버를 시작하고 있습니다…", flush=True)
            model = subprocess.Popen(["bash", str(ROOT / "services/start_bge_server.sh")], cwd=ROOT)
            wait_until_ready(model, model_ready, "BGE 검색", 180)
        if not game_ready():
            game_env = {**os.environ, "PORT": str(GAME_PORT)}
            game_env.setdefault("MALLANGI_BGE_HINTS", "1")
            game = subprocess.Popen(
                ["bash", str(ROOT / "games/mallangi/start.sh")], cwd=ROOT, env=game_env
            )
            wait_until_ready(game, game_ready, "게임", 120)
        web = subprocess.Popen([sys.executable, str(ROOT / "web/server.py"), *sys.argv[1:]], cwd=ROOT)
        return web.wait()
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        for child in (web, game, model):
            if child is not None and child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait()


if __name__ == "__main__":
    sys.exit(main())
