# orbit-server. Built from the repository root: docker compose -f deploy/compose/compose.yaml build
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# The server runs as an unprivileged user that owns only its data folder.
RUN groupadd --system --gid 10001 orbit \
 && useradd --system --uid 10001 --gid orbit --home-dir /var/lib/orbit --shell /usr/sbin/nologin orbit \
 && install -d -o orbit -g orbit -m 0750 /var/lib/orbit

WORKDIR /opt/orbit
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[server]"

USER orbit
VOLUME ["/var/lib/orbit"]
EXPOSE 8080
CMD ["orbit-server"]
