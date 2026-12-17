FROM python:3.13-slim

LABEL org.opencontainers.image.source="https://github.com/AlexeyShalaev/hse-lms-mcp" \
      org.opencontainers.image.description="MCP server for HSE study systems: SmartLMS, personal cabinet, teaching evaluation, service desk, course selection" \
      org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY hse_lms ./hse_lms
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 app \
    && mkdir /data && chown app /data

USER app
ENV HSE_LMS_HOME=/data \
    HSE_LMS_DOWNLOAD_DIR=/data/downloads \
    HSE_LMS_MCP_TRANSPORT=http \
    HSE_LMS_MCP_HOST=0.0.0.0 \
    HSE_LMS_MCP_PORT=8000 \
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
VOLUME /data
EXPOSE 8000
CMD ["hse-lms-mcp"]
