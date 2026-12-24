ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm
FROM ${PYTHON_IMAGE} AS build

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never
RUN python -m pip install --no-cache-dir uv==0.14.0

# 先安装锁定的第三方依赖，让只改业务代码的构建复用这一层。
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache
COPY src/ src/
COPY sql/ sql/
RUN uv sync --locked --no-dev --no-editable --no-cache

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.version="1.0.1"
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# 默认直接从进程环境变量加载配置；需要接入 Apollo 配置中心时在部署中设置 APOLLO_ENABLED=true 及对应参数。
ENV APOLLO_ENABLED=false \
    APOLLO_APP_ID=agent-platform \
    APOLLO_CLUSTER=default \
    APOLLO_NAMESPACES=bootstrap

# Debian 12 使用微软原始发布密钥。校验完整指纹列表，拒绝额外密钥或静默换钥。
# 轮换时对照 https://learn.microsoft.com/linux/packages 并核对两种架构的驱动版本。
RUN apt-get update \
    && apt-get install --no-install-recommends -y ca-certificates curl gnupg unixodbc \
    && key_dir="$(mktemp -d)" \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc -o "$key_dir/microsoft.asc" \
    && gpg --batch --homedir "$key_dir" --dearmor -o /usr/share/keyrings/microsoft-prod.gpg "$key_dir/microsoft.asc" \
    && gpg --batch --homedir "$key_dir" --show-keys --with-colons /usr/share/keyrings/microsoft-prod.gpg > "$key_dir/info" \
    && test "$(awk -F: '$1 == "fpr" {print $10}' "$key_dir/info")" = "BC528686B50D79E339D3721CEB3E94ADBE1229CF" \
    && rm -rf "$key_dir" \
    && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/microsoft-prod.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install --no-install-recommends -y msodbcsql18=18.7.2.1-1 \
    && odbcinst -q -d | grep -F "ODBC Driver 18 for SQL Server" \
    && apt-get purge -y --auto-remove curl gnupg \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --system --create-home --home-dir /var/lib/agent-platform appuser
COPY --from=build /app/.venv /app/.venv
# wheel 安装时的 umask 不能导致容器 UID 不可读或允许组内替换策略。
RUN set -eu; for policy in gemini_policy qwen_policy kimi_policy; do \
    chmod -R a+rX,go-w /app/.venv/lib/python*/site-packages/agent_platform/adapters/agent_cli/"$policy"; \
    done
COPY sql/ sql/

RUN mkdir -p /app/var/logs && chown appuser /app/var/logs && chmod 700 /app/var/logs
USER appuser
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/python", "-m", "agent_platform.entrypoints.apollo_start"]
CMD ["python", "-m", "agent_platform.entrypoints.container_start"]
