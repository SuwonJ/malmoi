# 말모이 웹

## 실행

저장소 루트에서 실행합니다. CMake `team` 프리셋이 native 인덱스와 Kiwi를 준비합니다.

```bash
MALMOI_DEFAULT_CONCEPT=d2 bash web/start.sh
```

브라우저에서 [말모이](http://127.0.0.1:8001/)를 엽니다. 사전과 게임은 같은 페이지에 있고,
런처는 로컬 BGE(8010)와 게임(8002)을 시작하거나 재사용합니다. 웹 포트는
`--port`, 게임 포트는 `MALMOI_GAME_PORT`로 지정합니다.

BGE-M3는 CUDA와 고정 revision의 모델 및 dense 인덱스가 필요합니다. 다른 머신에서는
`MALMOI_BGE_PYTHON`에 PyTorch·Transformers·NumPy가 설치된 Python 3.11+ 실행 파일을,
`MALMOI_BGE_MODEL`에 모델 스냅샷을, `MALMOI_BGE_DENSE_INDEX`에
`manifest.json` 및 `chunks/` 디렉터리가 있는 위치를 지정합니다.
`MALMOI_BGE_METADATA`는 native 인덱스와 체크섬이 같은 `senses.bin`의 디렉터리입니다.
별도 Python 패키지 디렉터리가 있으면 `MALMOI_BGE_PYTHONPATH`를 지정합니다.

품사와 원전 표제어 표기는 같은 우리말샘 원본 JSON으로 준비합니다.

```bash
python3 tools/export_d2_lexicon.py /path/to/dictjson build/team/runtime/d2-lexicon.sqlite3
```

별도 위치는 `MALMOI_D2_LEXICON`으로 지정합니다. 옛한글 표시는 저장소의
KTUG 변환표와 Noto Serif CJK KR 서브셋을 사용합니다.

## 구조와 검증

- `web/static/`에 D2 페이지와 UI, `web/server.py`에 사전 API와 게임 연결이 있습니다.
- `games/mallangi/`에 게임과 저장 로직, `services/`에 BGE-M3가 있습니다.
- `build/`에는 모델 실행 자산과 빌드·시연 출력이 들어가고 Git에서는 제외합니다.
- 웹 기본 검색은 `hybrid_rrf`입니다. `POST /api/search`의 `mode`로 `bge` 또는 `native`도 선택할 수 있습니다.
- D2 역사전은 `intent: "auto"`로 검색합니다. 사전에 있는 표제어를 입력하면 첫 뜻풀이로 비슷한 말을 찾고, 설명을 입력하면 그 문장으로 표제어를 찾습니다. ‘뜻으로 찾기’를 누르면 단어도 설명으로 검색합니다.
- 단어 다리는 C의 다익스트라 탐색을 사용합니다. 브라우저는 `/api/bridge/status`로 실제 방문한 단어를 표시하고, 입력이 바뀌면 `/api/bridge/cancel`로 진행 중인 탐색을 중단합니다.

```bash
ctest --test-dir build/team --output-on-failure
python3 web/smoke_test.py
python3 web/verify_hybrid_rrf.py /path/to/final_e72_all_methods_semantic_audit_20261201
```

웹 검사와 E72 검증은 BGE 서비스가 실행 중일 때 시행합니다. E72 검증에는 기존
`results_S3_B1.jsonl`, `results_BGE.jsonl`, `results_native.jsonl`이 필요합니다.

## 고정 도메인 배포

저장소 루트에서 통합 웹을 먼저 시작합니다. 시연용 포트 8003과 8004를 비워 두고
기존 게임과 다른 SQLite 파일을 사용합니다.

```bash
mkdir -p build/deploy
MALMOI_DEFAULT_CONCEPT=d2 MALMOI_GAME_PORT=8004 MALLANGI_HOST=127.0.0.1 \
  MALLANGI_STATE="$PWD/build/deploy/demo.sqlite3" \
  MALMOI_PUBLIC_ORIGIN=https://malmoi.suwonmars.com \
  bash web/start.sh --port 8003
```

다른 터미널에서 최초 한 번 Cloudflare에 로그인하고 `suwonmars.com`을 승인합니다.
기존 `malmoi` 터널이 있다면 생성 명령을 생략합니다.

```bash
cloudflared tunnel login
cloudflared tunnel create malmoi
cloudflared tunnel route dns malmoi malmoi.suwonmars.com
cloudflared tunnel --config web/cloudflared.yml run malmoi
```

이후에는 웹 실행과 마지막 터널 실행 명령만 사용합니다. 공개 주소의 역사전 검색,
다듬기 자동 감지, 게임 시작을 확인합니다. 웹은 8003을 통해 제공되고 BGE(8010)와
게임(8004)은 루프백에 둡니다.
