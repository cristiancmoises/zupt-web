# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Cristian Cezar Moisés
# Commercial licensing: sac@securityops.co

# Legacy C CLI: the synchronized ZUPT 5.2.10 source tree, built only for the
# legacy-c-5.2.10 target used by the old-archive restore test.
FROM ubuntu:24.04 AS release-cli

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      bash binutils build-essential file gawk git gzip python3 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY zupt-5.2.10/ /build/zupt-5.2.10/
COPY build-zupt.sh /build/build-zupt.sh
COPY verify-vendor.py /build/verify-vendor.py
COPY zupt-5.2.10.SHA256SUMS /build/zupt-5.2.10.SHA256SUMS
RUN chmod 0755 /build/build-zupt.sh && /build/build-zupt.sh

# ZUPT 5.2.11 CLI, built from the commit of the signed v5.2.11 release tag.
# BuildKit fetches that immutable commit; compilation runs without network.
FROM rust:1.93.1-bookworm@sha256:7c4ae649a84014c467d79319bbf17ce2632ae8b8be123ac2fb2ea5be46823f31 AS rust-cli
WORKDIR /src
ADD https://github.com/cristiancmoises/zupt.git#a24aa335ab7ef6d35024a894615a40b8a6c0149c /src/
RUN --network=none make rust RUST_TARGET_DIR=/build/target RUST_BUILD_JOBS=1 && \
    cargo test --locked --offline --jobs 1 --manifest-path rust/format/Cargo.toml \
      --target-dir /build/target --release --lib --bin zupt && \
    install -D -m 0755 /build/target/release/zupt /out/bin/zupt && \
    strip /out/bin/zupt && readelf -d /out/bin/zupt > /tmp/dynamic && \
    awk '/RPATH|RUNPATH/ {exit 1}' /tmp/dynamic
RUN --network=none /out/bin/zupt version > /tmp/version && \
    grep -Fx 'zupt 5.2.11 (Rust)' /tmp/version && \
    grep -Fx 'Implementation: Rust' /tmp/version && \
    grep -Fx 'Build integrations: libvuptsdk=disabled, libpqvaptvupt=disabled' /tmp/version && \
    install -d /out/licenses && \
    install -m 0644 LICENSE* NOTICE THIRD-PARTY-NOTICES.md /out/licenses/ && \
    bash scripts/install-rust-licenses.sh /out/licenses/rust

# Stage 2: resolve the hash-locked Python environment. Build tools and pip do
# not cross into the final image.
FROM ubuntu:24.04 AS python-builder

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      ca-certificates gcc python3-dev python3-pip python3-venv && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt .
RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt && \
    /opt/venv/bin/pip uninstall --yes pip setuptools wheel

# Stage 3: minimal non-root runtime. No compiler, Python packaging tools,
# OpenSSL SDK integration, or opaque prebuilt library.
FROM ubuntu:24.04 AS web-runtime

LABEL maintainer="Cristian Cezar Moisés <sac@securityops.co>"
LABEL description="ZUPT Web — post-quantum backup utility browser frontend"
LABEL version="5.2.14"
LABEL org.opencontainers.image.title="zupt-web"
LABEL org.opencontainers.image.version="5.2.14"
LABEL org.opencontainers.image.licenses="AGPL-3.0-or-later"
LABEL org.opencontainers.image.source="https://git.securityops.co/cristiancmoises/zupt-web"
LABEL org.opencontainers.image.documentation="https://git.securityops.co/cristiancmoises/zupt-web/src/branch/main/README.md"
LABEL org.opencontainers.image.vendor="securityops.co"
LABEL org.opencontainers.image.commercial="sac@securityops.co"
LABEL io.zupt.archive.version="1.6 plain, 1.7 encrypted"

RUN apt-get update && \
    apt-get install -y --no-install-recommends python3 tini && \
    rm -rf /var/lib/apt/lists/*

COPY --from=python-builder /opt/venv /opt/venv
COPY LICENSE /usr/share/licenses/zupt-web/LICENSE

# Keep the renamed-era command as a compatibility alias; ZUPT is canonical.
RUN install -d -m 0755 /usr/share/licenses/zupt && \
    ln -s zupt /usr/local/bin/vaptvupt

COPY app.py /opt/zupt/app.py
COPY templates/ /opt/zupt/templates/
COPY static/ /opt/zupt/static/

RUN find /opt/zupt /usr/share/licenses/zupt-web \
      -type d -exec chmod 0755 {} + && \
    find /opt/zupt /usr/share/licenses/zupt-web \
      -type f -exec chmod 0644 {} + && \
    useradd --system --no-create-home --shell /usr/sbin/nologin --uid 1001 zupt && \
    mkdir -p /tmp/zupt-work && \
    chown zupt:zupt /tmp/zupt-work && \
    chmod 0700 /tmp/zupt-work

USER zupt
WORKDIR /opt/zupt
ENV PATH="/opt/venv/bin:${PATH}" \
    ZUPT_BIN=/usr/local/bin/zupt \
    ZUPT_WORKDIR=/tmp/zupt-work \
    TMPDIR=/tmp/zupt-work \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).read()"]

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sh", "-c", "if [ -z \"${ZUPT_SECRET_KEY:-}\" ] && [ -z \"${VAPTVUPT_SECRET_KEY:-}\" ]; then export ZUPT_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))'); fi; exec gunicorn --no-control-socket --bind 0.0.0.0:8080 --workers 2 --worker-tmp-dir /tmp/zupt-work --timeout 660 --graceful-timeout 30 --keep-alive 5 --max-requests 1000 --max-requests-jitter 100 --access-logfile - --error-logfile - app:app"]

# Put the source revision last so changing only VCS_REF does not invalidate the
# runtime dependency and application layers.
ARG VCS_REF=unknown
LABEL org.opencontainers.image.revision="${VCS_REF}"

# Select explicitly to restore archives with the released C 5.2.10 CLI.
FROM web-runtime AS legacy-c-5.2.10
COPY --from=release-cli --chmod=0755 /build/zupt-5.2.10/zupt /usr/local/bin/zupt
COPY --from=release-cli --chmod=0644 /build/zupt-5.2.10/LICENSE* /build/zupt-5.2.10/NOTICE /build/zupt-5.2.10/THIRD-PARTY-NOTICES.md /usr/share/licenses/zupt/
LABEL io.zupt.core.revision="0165fbd78faf78046d49e004622820ef79061f17"
LABEL io.zupt.codec.version="2.65.13"
RUN /usr/local/bin/zupt version

# Default image: the Rust ZUPT 5.2.11 CLI from the signed release commit.
FROM web-runtime AS release
COPY --from=rust-cli /out/bin/zupt /usr/local/bin/zupt
COPY --from=rust-cli /out/licenses/ /usr/share/licenses/zupt/
LABEL io.zupt.core.revision="a24aa335ab7ef6d35024a894615a40b8a6c0149c"
LABEL io.zupt.cli.version="5.2.11"
RUN /usr/local/bin/zupt version
