ARG PYTHON_IMAGE=python:3.12.11-slim-bookworm
FROM ${PYTHON_IMAGE} AS build

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never
RUN python -m pip install --no-cache-dir uv==0.11.19

# 先安装锁定的第三方依赖，让只改业务代码的构建复用这一层。
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable --no-cache

FROM ${PYTHON_IMAGE} AS runtime
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# 默认直接从进程环境变量加载配置；需要接入 Apollo 配置中心时在部署中设置 APOLLO_ENABLED=true 及对应参数。
ENV APOLLO_ENABLED=false \
    APOLLO_APP_ID=agent-platform \
    APOLLO_CLUSTER=default \
    APOLLO_NAMESPACES=bootstrap

# aioodbc/pyodbc 运行时需要 unixODBC 和固定的 Microsoft ODBC Driver 18。
# 驱动版本由微软 Debian 12 仓库锁定，避免“镜像构建成功、运行期才发现驱动缺失”。
RUN apt-get update \
    && apt-get install --no-install-recommends -y ca-certificates curl gnupg unixodbc \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/microsoft-prod.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install --no-install-recommends -y msodbcsql18 \
    && odbcinst -q -d | grep -F "ODBC Driver 18 for SQL Server" \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --system --create-home --home-dir /var/lib/agent-platform appuser
COPY --from=build /app/.venv /app/.venv
COPY sql/ sql/

USER appuser
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/python", "-m", "agent_platform.entrypoints.apollo_start"]
CMD ["python", "-m", "agent_platform.entrypoints.container_start"]
