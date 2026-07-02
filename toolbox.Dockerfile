# Dockerfile for the MCP Toolbox for Databases sidecar.
FROM ubuntu:22.04

ARG TOOLBOX_VERSION=0.30.0
# TARGETARCH must be declared after FROM so Docker populates it from the
# build platform (amd64, arm64). Declaring before FROM gives a fixed default.
ARG TARGETARCH=amd64

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl ca-certificates gettext-base \
    && rm -rf /var/lib/apt/lists/*

# Correct bucket: genai-toolbox (not mcp-toolbox-for-databases).
RUN curl -fsSL \
    "https://storage.googleapis.com/genai-toolbox/v${TOOLBOX_VERSION}/linux/${TARGETARCH}/toolbox" \
    -o /usr/local/bin/toolbox \
    && chmod +x /usr/local/bin/toolbox

# Store as a template; entrypoint resolves env vars before toolbox reads it.
COPY tools.yaml /etc/toolbox/tools.yaml.template

# envsubst substitutes ${DB_HOST} etc. and writes a clean yaml with no
# remaining $ patterns, so MCP Toolbox's own parser never sees them.
# This also prevents MCP Toolbox from misinterpreting SQL positional
# parameters ($1, $2 ...) as env-var references.
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 5000

ENTRYPOINT ["/entrypoint.sh"]
