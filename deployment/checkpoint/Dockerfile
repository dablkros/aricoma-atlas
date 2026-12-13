FROM python:3.13.16-slim-bookworm AS worker
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils socat iproute2 nftables libssl3 libstdc++6 libdbus-1-3 && rm -rf /var/lib/apt/lists/*
RUN set -eu; case "$TARGETARCH" in \
 amd64) arch=x86_64; digest=bbfa3e0295a25215e27778013858fab97c9f3542fe6e6a6e7b2b2009b8ba2c50;; \
 arm64) arch=arm64; digest=12e4d1cbfe4e6931afadaa1cb032101722746a563a2798645344bcd6ca119787;; \
 *) exit 1;; esac; name=snx-rs-v6.7.2-linux-$arch; \
 curl -fsSL "https://github.com/ancwrd1/snx-rs/releases/download/v6.7.2/$name.tar.xz" -o /tmp/client; \
 echo "$digest  /tmp/client" | sha256sum -c -; \
 tar xJf /tmp/client -C /usr/local/bin --strip-components=1 "$name/snx-rs"; rm /tmp/client; \
 snx-rs --version | grep -F '6.7.2'; snx-rs --help >/tmp/help; \
 for opt in '-m, --mode' '-o, --login-type' '-s, --server-name' --client-logging-data --no-dns --log-level --tunnel-type; do grep -F -- "$opt" /tmp/help; done
COPY deployment/vpn/snx-linux.json /etc/atlas/snx-linux.json
COPY atlas/vpn/checkpoint.py deployment/checkpoint/worker.py deployment/checkpoint/local_browser.py /app/
HEALTHCHECK --interval=5s CMD test -e /lease/filtered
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
