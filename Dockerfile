FROM ubuntu:24.04 AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential ca-certificates cmake ninja-build \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY . .
RUN cmake -S . -B build/cloud -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DMALMOI_WITH_NATIVE_INDEX=ON \
        -DMALMOI_WITH_E5=OFF \
    && cmake --build build/cloud --target mallangi_web

FROM ubuntu:24.04

RUN apt-get update && apt-get install -y --no-install-recommends \
        bash libstdc++6 python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /src/build/cloud /app/build/cloud
COPY games/mallangi /app/games/mallangi

ENV MALLANGI_HOST=0.0.0.0 \
    MALLANGI_LIBRARY=/app/build/cloud/libmallangi_web.so \
    MALLANGI_STATE=/var/lib/mallangi/mallangi-state.sqlite3 \
    PORT=8000

RUN mkdir -p /var/lib/mallangi

EXPOSE 8000
CMD ["bash", "games/mallangi/start.sh"]
