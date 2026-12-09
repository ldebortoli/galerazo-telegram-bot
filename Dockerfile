FROM python:3.15.3-slim AS base

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libatomic1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 galerazo \
    && useradd --uid 10001 --gid galerazo --create-home --home-dir /home/galerazo galerazo \
    && install -d -o galerazo -g galerazo /app/data /app/backups

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir pip==26.3 --requirement requirements.txt

# yt-dlp uses a local JS runtime for YouTube. EJS is pinned in requirements.txt.
ARG TARGETARCH
RUN python - <<'PY'
import hashlib
import os
import shutil
import tarfile
import tempfile
import urllib.request

node = '26.15.0'
arch, digest = {
    'amd64': ('x64', '8cca2e7a67e8e7d21ba7929638b18c5ad1c77a3229c1105b687dd1522b7c3fc6'),
    'arm64': ('arm64', '9e5b85bcf94d014fa1790a3215f9d72974ad5832fa9f9b9459fa01d415fd30af'),
}[os.environ['TARGETARCH']]
release = f'node-v{node}-linux-{arch}'
with tempfile.TemporaryFile() as archive:
    with urllib.request.urlopen(f'https://nodejs.org/dist/v{node}/{release}.tar.xz', timeout=60) as source:
        shutil.copyfileobj(source, archive)
    archive.seek(0)
    if hashlib.file_digest(archive, 'sha256').hexdigest() != digest:
        raise SystemExit('Node.js archive checksum mismatch')
    archive.seek(0)
    with tarfile.open(fileobj=archive) as package, open('/usr/local/bin/node', 'wb') as target:
        shutil.copyfileobj(package.extractfile(f'{release}/bin/node'), target)
os.chmod('/usr/local/bin/node', 0o755)
PY
RUN node --version

FROM base AS test

COPY --chown=galerazo:galerazo . .
USER galerazo

FROM base AS runtime

LABEL org.opencontainers.image.title="Galerazo Bot"
LABEL org.opencontainers.image.description="Bot de Telegram con persistencia SQLite"
LABEL org.opencontainers.image.source="https://github.com/ldebortoli/galerazo-telegram-bot"

COPY --chown=galerazo:galerazo app.py ./app.py
COPY --chown=galerazo:galerazo CHANGELOG.md ./CHANGELOG.md
COPY --chown=galerazo:galerazo BROADCAST_CHANGELOG.md ./BROADCAST_CHANGELOG.md
COPY --chown=galerazo:galerazo .python-version ./.python-version
COPY --chown=galerazo:galerazo galerazo_bot ./galerazo_bot
COPY --chown=galerazo:galerazo assets/hisopos ./assets/hisopos


USER galerazo

STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "-m", "galerazo_bot.healthcheck"]

CMD ["python", "app.py"]
