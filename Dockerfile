FROM ghcr.io/astral-sh/uv:0.13.5@sha256:a12ede1e6dc90d3b3e600d0901731e71f0ab0f4d72683ea097b76c19c43cc8df AS uv
FROM python:3.12-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --create-home app

FROM base AS deps
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-python-downloads --python /usr/local/bin/python

FROM base AS server
COPY --from=deps /app/.venv /app/.venv
COPY src/ /app/src/
# File logging belongs in a writable directory, not alongside source or dependencies.
WORKDIR /home/app
USER 10001:10001

FROM server AS test
COPY tests/ /app/tests/
RUN /app/.venv/bin/python -m unittest discover -s /app/tests -v && touch /home/app/.tests-passed

FROM server AS runtime
COPY --from=test /home/app/.tests-passed /app/.tests-passed
ENV FASTMCP_HOST=0.0.0.0 FASTMCP_PORT=3000
EXPOSE 3000
CMD ["/app/.venv/bin/python", "/app/src/run_http.py"]
