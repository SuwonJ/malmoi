"""Launch the local web UI and, if needed, its BGE model server."""
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("MALMOI_BGE_PORT", "8010"))


def model_ready():
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        body = json.loads(response.read(16384))
        return (response.status == 200 and body.get("status") == "ok"
                and body.get("backend") == "bge-m3-dense"
                and body.get("revision") == "5617a9f")
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def main():
    model = None
    web = None
    try:
        if not model_ready():
            print("BGE 검색 서버를 시작하고 있습니다…", flush=True)
            model = subprocess.Popen(["bash", str(ROOT / "services/start_bge_server.sh")], cwd=ROOT)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if model.poll() is not None:
                    raise RuntimeError("BGE 검색 서버가 시작 중 종료됐습니다.")
                if model_ready():
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("BGE 검색 서버 시작 시간이 초과됐습니다.")
        web = subprocess.Popen([sys.executable, str(ROOT / "web/server.py"), *sys.argv[1:]], cwd=ROOT)
        return web.wait()
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        for child in (web, model):
            if child is not None and child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait()


if __name__ == "__main__":
    sys.exit(main())
