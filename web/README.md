# 말모이 로컬 웹 UI

저장소 루트에서 실행합니다. 첫 설정에서는 team 프리셋이 기존 Kiwi 런타임과 검색 인덱스를 준비합니다.

```sh
bash web/start.sh
```

실행 스크립트는 로컬 BGE 서버가 없으면 포트 8010에서 함께 시작합니다. 기존에 실행 중인 BGE 서버가 있으면 재사용합니다. 브라우저에서 http://127.0.0.1:8001/ 을 엽니다. 다른 포트는 `bash web/start.sh --port 8002`로 지정할 수 있습니다. 상단 게임 메뉴는 별도로 실행한 말랑이를 새 탭에서 엽니다. 웹 UI를 실행한 뒤 다른 터미널에서 말랑이를 띄웁니다.

```sh
cmake --build --preset team --target mallangi_web
MALLANGI_WORDS="$PWD/games/mallangi/daily-words.txt" \
  MALLANGI_STATE="$PWD/build/team/mallangi-state.sqlite3" \
  MALLANGI_BGE_HINTS=1 python3 games/mallangi/server.py
```

역사전 설명 검색은 원본 BGE-M3 dense 모델 서버를 통해 실행합니다. 비슷한 말과 반복 표현의 대체어 후보는 사전 뜻풀이를 BGE로 검색해 찾습니다. 단어 다리는 양쪽 단어의 BGE 검색 후보를 비교해 직접 또는 중간 단어 하나를 거치는 경로를 찾습니다. 반복어 탐지와 적용은 team native 엔진을 사용합니다. 말랑이 웹은 새 일일 게임의 힌트를 정답 뜻으로 BGE에서 찾고, 힌트와 추측의 표시 점수도 같은 서버에서 계산합니다. 진행 중인 게임은 저장된 힌트를 불러오며, 게임 진행과 저장 데이터 검증에는 기존 엔진을 사용합니다. 역사전 검색창에 단어나 설명을 입력합니다. 입력한 단어의 유사어가 있으면 같은 결과 화면에 ‘비슷한 말’이 표시됩니다. 단어 유형과 뜻풀이는 검색된 사전 항목에서 그대로 가져옵니다. 검색 점수와 유사도는 엔진의 순위 점수입니다. 단어 다리에 출발어 `이슬비`와 도착어 `가랑비`를 입력하면 짧은 경로를 확인할 수 있습니다. 탐색 한도에 도달하거나 경로를 찾지 못하면 빈 경로를 반환합니다.

역사전과 반복 표현 다듬기의 입력창에서 Ctrl+Enter 또는 ⌘+Enter로 실행하고, Enter로 줄을 바꿉니다.

다듬기의 위치 `start`, `length`, `tail`은 각각 원문 기준 UTF-8 바이트 시작 위치, 단어 길이, 조사 길이입니다. `selected`에는 선택한 단어의 `spans` 배열에서 바꿀 위치의 0부터 시작하는 인덱스를 보냅니다. 미리보기는 C 엔진의 적용 결과를 사용하고, 적용 버튼을 누르면 그 결과가 편집기에 들어갑니다.

## 검증

```sh
cmake --preset team
cmake --build --preset team --target malmoi_web
python3 web/smoke_test.py
```

스모크 테스트는 임시 루프백 포트에서 서버를 실행합니다.
