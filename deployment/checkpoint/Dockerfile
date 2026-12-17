# Compile for the Docker target architecture using the upstream lockfile.
FROM rust:1-slim-bookworm AS snx-build
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git build-essential pkg-config libssl-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
ADD --checksum=sha256:b8f9225da6cc2f7d61abcd33189b01f5431ff66b5b787e3357a681899078efd4 https://codeload.github.com/ancwrd1/snx-rs/tar.gz/refs/tags/v6.7.2 /source/snx-rs-6.7.2.tar.gz
COPY deployment/checkpoint/snx-6.7.2.patch /source/
RUN tar -xzf /source/snx-rs-6.7.2.tar.gz --strip-components=1 && \
    git apply /source/snx-6.7.2.patch && cp COPYING /source/ && \
    cargo build --locked --release --jobs 2 -p snx-rs --features snxcore/vendored-sqlite && \
    strip target/release/snx-rs

FROM python:3.13.16-slim-bookworm AS worker
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates socat iproute2 nftables netcat-openbsd libssl3 libstdc++6 libdbus-1-3 && rm -rf /var/lib/apt/lists/*
COPY --from=snx-build /src/target/release/snx-rs /usr/local/bin/snx-rs
COPY --from=snx-build /source/ /usr/share/doc/snx-rs/
RUN set -eu; test -x /usr/bin/nc.openbsd; snx-rs --version | grep -F '6.7.2'; snx-rs --help >/tmp/help; \
 for opt in '-m, --mode' '-o, --login-type' '-s, --server-name' --client-logging-data --no-dns --log-level --tunnel-type --transport-type --ike-version; do grep -F -- "$opt" /tmp/help; done
COPY deployment/vpn/snx-linux.json /etc/atlas/snx-linux.json
RUN python -m pip install --no-cache-dir --only-binary=:all: paramiko==4.0.0
COPY atlas/vpn/checkpoint.py deployment/checkpoint/ssh_probe.py deployment/checkpoint/worker.py deployment/checkpoint/local_browser.py /app/
HEALTHCHECK --interval=5s --start-period=5m CMD test -e /lease/healthy && test ! -e /lease/failed
CMD ["python","-B","/app/worker.py"]

FROM python:3.13.16-slim-bookworm AS browser
RUN apt-get update && apt-get install -y --no-install-recommends chromium xvfb x11vnc socat xdotool ca-certificates fonts-liberation && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 12001 -d /tmp browser && mkdir -p /etc/chromium/policies/managed && ln -s /tmp/policy.json /etc/chromium/policies/managed/atlas.json
COPY deployment/checkpoint/browser.py /app/browser.py
USER 12001:12001
HEALTHCHECK --interval=5s CMD test -S /lease/view
CMD ["python","-B","/app/browser.py"]

FROM aricoma-atlas-backend:0.5.0-beta AS collector
COPY deployment/checkpoint/collector.py /app/collector.py
USER 12002:12002
HEALTHCHECK --interval=5s CMD test -S /lease/http
CMD ["python","-B","/app/collector.py"]
