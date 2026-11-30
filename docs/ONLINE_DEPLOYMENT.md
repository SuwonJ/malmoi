# 말랑이 온라인 서버 실행 및 배포

## WSL Ubuntu 로컬 빌드

VS Code를 `WSL: Ubuntu`로 다시 연 뒤 프로젝트 루트에서 다음 프리셋을 선택한다.

```bash
cmake --preset wsl-team
cmake --build --preset wsl-team --target mallangi_web
MALLANGI_LIBRARY="$PWD/build/wsl-team/libmallangi_web.so" \
  bash games/mallangi/start.sh --check
```

로컬 서버는 기본적으로 `127.0.0.1:8000`에만 바인딩된다.

```bash
MALLANGI_LIBRARY="$PWD/build/wsl-team/libmallangi_web.so" \
  bash games/mallangi/start.sh
```

## 운영 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `PORT` | `8000` | 클라우드가 지정한 HTTP 포트 |
| `MALLANGI_HOST` | `127.0.0.1` | 운영에서는 `0.0.0.0` |
| `MALLANGI_ORIGINS` | 로컬 주소 | 쉼표로 구분한 정확한 HTTPS Origin |
| `MALLANGI_LIBRARY` | `build/team/libmallangi_web.so` | C 공유 라이브러리 경로 |
| `MALLANGI_STATE` | 게임 폴더의 SQLite | 영구 디스크의 SQLite 경로 |
| `MALLANGI_WORDS` | `daily-words.txt` | 검증된 일일 정답 후보 |
| `MALLANGI_RATE_LIMIT` | `60` | IP별 1분 POST 한도 |

`MALMOI_DATA`는 레거시 MLM 빌드에서만 지정한다. 기본 Native 빌드는 공유
라이브러리 옆의 `runtime/index`와 Kiwi 모델을 사용한다.

## Render 배포

1. GitHub feature 브랜치에 변경 사항을 올린다.
2. Render Blueprint에서 `render.yaml`을 선택한다.
3. `MALLANGI_ORIGINS`에 최종 주소를 정확히 입력한다.
   예: `https://mallangi.onrender.com`
4. 실측 최대 RSS가 약 2.55 GiB이므로 `2c-4g`(4 GiB RAM) 인스턴스와
   1 GiB 영구 디스크를 사용한다. 2026-11 공식 가격은 월 85달러와
   디스크 월 0.25달러/GB이며 무료·2 GiB 인스턴스에는 배포하지 않는다.
5. 배포 후 `https://서비스주소/health`가 `{"status":"ok"}`를 반환하는지 확인한다.

SQLite와 메모리 세션을 사용하므로 인스턴스 수는 1개로 유지한다. 수평 확장이
필요해질 때만 PostgreSQL과 외부 세션 저장소로 이전한다.

## 보안 운영 원칙

- TLS는 클라우드 프록시에서 종료하고 앱에는 HTTP로 전달한다.
- `MALLANGI_ORIGINS`에 와일드카드를 사용하지 않는다.
- SQLite 파일은 영구 디스크에만 저장하고 저장소에 커밋하지 않는다.
- 정답 판정과 유사도 계산은 항상 서버의 C 엔진에서 수행한다.
- 한 프로세스만 실행한다. 현재 C 브리지는 공유 엔진과 정적 응답 버퍼를 사용한다.
