ARG PYTHON_BASE_IMAGE=docker.io/library/python:3.13.16-slim-bookworm
FROM ${PYTHON_BASE_IMAGE} AS novnc
ADD --checksum=sha256:5066103959ef4e9b10f37e5a148627360dd8414e4cf8a7db92bdbd022e728aaa https://codeload.github.com/novnc/noVNC/tar.gz/refs/tags/v1.6.0 /tmp/novnc.tar.gz
RUN mkdir /novnc && tar xzf /tmp/novnc.tar.gz --strip-components=1 -C /novnc noVNC-1.6.0/core noVNC-1.6.0/vendor noVNC-1.6.0/LICENSE.txt
FROM ${PYTHON_BASE_IMAGE}

ARG ATLAS_VERSION=development

LABEL org.opencontainers.image.title="Aricoma Atlas backend" \
      org.opencontainers.image.version="${ATLAS_VERSION}"

ENV HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --gid 10001 atlas \
    && useradd --uid 10001 --gid atlas --no-create-home atlas

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN python -m pip install --requirement /app/requirements.txt

COPY automation/collections/requirements.yml /app/automation/collections/requirements.yml
RUN for attempt in 1 2 3; do \
        ansible-galaxy collection install \
            --requirements-file /app/automation/collections/requirements.yml \
            --collections-path /usr/share/ansible/collections \
        && break; \
        if [ "${attempt}" -eq 3 ]; then exit 1; fi; \
        echo "Ansible Galaxy unavailable; retrying collection install (${attempt}/3)"; \
        sleep "$((attempt * 10))"; \
    done
COPY deployment/workstation/mac.py deployment/workstation/bridge.py deployment/workstation/setup.py /app/deployment/workstation/
COPY --chown=atlas:atlas atlas /app/atlas
COPY --from=novnc /novnc /app/atlas/static/novnc
COPY --chown=atlas:atlas scripts /app/scripts
COPY --chown=atlas:atlas catalog /app/catalog
COPY --chown=atlas:atlas automation /app/automation

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import json,urllib.request; response=urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2); data=json.load(response); assert response.status == 200 and data.get('status') == 'ok'"]

CMD ["python", "-m", "uvicorn", "atlas.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
