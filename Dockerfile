# Intel and AMD only: lib3mf, which build123d needs, has no Linux build for ARM.
FROM python:3.14-slim-trixie AS base
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git libgl1 libxext6 libxrender1 ripgrep \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /usr/local/bin/

# The version Toolbox is tested with. "baseline" also runs on older processors.
FROM base AS opencode
ARG VERSION=2.6.7
ARG SHA512=132c7d834131926d44ba408bf0558e4b00557ee3713941c1273fe1b098e2ce38fea010fceaeb577c9f1cb3db9c1a827ebe2a6965edd47ea1526904bafb7f5198
RUN curl -fsSL -o /tmp/opencode.tgz "https://registry.npmjs.org/@opencode/cli-linux-x64-baseline/-/cli-linux-x64-baseline-$VERSION.tgz" \
 && echo "$SHA512  /tmp/opencode.tgz" | sha512sum -c - \
 && mkdir /tmp/opencode && tar -xzf /tmp/opencode.tgz -C /tmp/opencode \
 && install -m 755 "$(find /tmp/opencode -type f -name opencode)" /usr/local/bin/opencode

FROM base AS app
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev
COPY --from=opencode /usr/local/bin/opencode /usr/local/bin/
COPY .claude ./.claude
COPY deploy ./deploy
COPY toolbox ./toolbox
RUN useradd --uid 10001 --home-dir /data/home toolbox && install -d -o toolbox -g toolbox /data

# Everything that must survive an update is in /data. The program itself belongs to root, so the agent can't change it.
ENV HOME=/data/home TOOLBOX_DATA=/data/library TOOLBOX_AGENT_DIR=/data/agent TOOLBOX_HOST=0.0.0.0 TOOLBOX_PORT=8765 \
    UV_PYTHON_DOWNLOADS=never PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --start-interval=2s \
  CMD ["/app/.venv/bin/python", "-m", "toolbox.health"]
ENTRYPOINT ["sh", "/app/deploy/server/start.sh"]
CMD ["/app/.venv/bin/python", "-m", "toolbox"]

FROM app AS test
USER root
RUN apt-get update && apt-get install -y --no-install-recommends nodejs && rm -rf /var/lib/apt/lists/*
RUN UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never uv sync --frozen
COPY tests ./tests
USER toolbox
ENTRYPOINT []
CMD ["/app/.venv/bin/python", "-m", "pytest", "-n", "4", "-q", "-p", "no:cacheprovider"]

# Last, so a plain build makes this one.
FROM app
USER toolbox
