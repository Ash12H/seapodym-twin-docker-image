# syntax=docker/dockerfile:1
#
# SEAPODYM-Fish for an EDITO process. The model is a fork of the SPC codebase (branch
# dev-seapodym-small-pelagic): SPC master 4fdd19a plus corrections and the options used by the skipjack
# super-fishery configuration (catch-removal redistribution, larval-predator night mode, ...).
#
# The image does not compile SEAPODYM. It installs a prebuilt archive of the binary (SEAPODYM_DIST),
# checked against SEAPODYM_DIST_SHA256, so that the image always ships the binary that was validated.
# The archive is made once per SEAPODYM version by the `dist` target, from the source.
#
# Stages:
#   seapodym-git   empty; replaced by a local clone's .git folder to build the archive (see 1.)
#   seapodym-dist  empty; replaced by the folder that holds the archive to build the image (see 2.)
#   base           Ubuntu 26.04, apt pinned to a dated Ubuntu snapshot
#   builder        ADMB 12.3 and SEAPODYM compiled from a pinned commit (+ patches/), packed in an archive
#   dist           the archive alone, exported with --output
#   python         uv-managed CPython and the locked process environment
#   runtime        seapodym from the archive, its runtime libraries and the process (entrypoint)
#   test           runtime + seapodym_habitats + SPC habitat example, for the build check
#   release        = runtime; last stage, so it is the default target
#
# 1. Archive (maintainers with access to the SEAPODYM source; once per SEAPODYM version):
#      docker build --build-context seapodym-git=<clone>/.git --target dist --output type=local,dest=dist .
#    Without --build-context, SEAPODYM_COMMIT is fetched from --build-arg SEAPODYM_REPO=<git URL> (read access).
#    Either way the checked-out commit is verified. Then set SEAPODYM_DIST_SHA256 to the archive's sha256.
# 2. Image (no compiler, no SEAPODYM source):
#      docker build --build-context seapodym-dist=dist -t seapodym-twin-process:dev .
#    Check: same with --target test -t seapodym-twin-process:test, then
#      docker run --rm seapodym-twin-process:test check-habitat
#    The justfile has these commands (`just seapodym-dist <clone>`, `just image-test`, `just image`).
#
# Lessons from the native build (see docs/validation.md):
#   - ADMB 13.x does not compile SPC master (static gradient_structure members), so ADMB 12.3. The fork
#     targets ADMB 13.2 in 4 call sites (gradient_structure::get()->get_fp()); patches/admb-12.3-get_fp.patch
#     restores the ADMB 12.3 form. Build-only: outputs are byte-identical to the fork's own ADMB 13.2 binary.
#   - ADMB must be built with SHELL=/bin/bash: dash ignores the [^f]* pattern in its makefile
#     and silently produces incomplete libraries. The object count is checked below.
#   - ADMB is linked statically: the binary needs only libstdc++, libxml2 (.so.16), libz, libm, libc. It must
#     run on the same base as it was built on, hence one Dockerfile for both.

ARG UBUNTU_IMAGE=ubuntu:26.04@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db
ARG UBUNTU_SNAPSHOT=20261129T120000Z
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f
# The SEAPODYM version: change the commit (full 40-character hash), rebuild the archive, then set its
# name and sha256 here.
ARG SEAPODYM_COMMIT=e20e7a25176ed37f638fa0b01f494f1c2927a23d
ARG SEAPODYM_DIST=seapodym-e20e7a2-ubuntu26.04-x86_64.tar.gz
ARG SEAPODYM_DIST_SHA256=8ffae06a8fede6dd1e89691d0dca62fa752d66e2e4e736a550d5a15173f1df46

FROM ${UV_IMAGE} AS uv

# Replaced with --build-context; left empty otherwise (see the header).
FROM scratch AS seapodym-git
FROM scratch AS seapodym-dist

############################################################################
FROM ${UBUNTU_IMAGE} AS base
ARG UBUNTU_SNAPSHOT
# ca-certificates comes from the live archive, because snapshot.ubuntu.com is HTTPS only;
# every other package is installed from the dated snapshot, so versions are reproducible.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && echo "APT::Snapshot \"${UBUNTU_SNAPSHOT}\";" > /etc/apt/apt.conf.d/50snapshot

############################################################################
FROM base AS builder
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ make flex unzip curl git libxml2-dev \
 && rm -rf /var/lib/apt/lists/*

# --- ADMB 12.3 -------------------------------------------------------------
ARG ADMB_VERSION=12.3
ARG ADMB_SHA256=ff7aebf2b3b334ef9c2aee43bcafd091f7744c93ed0315daa5a6b4a9e3acc738
# Number of objects in libadmbo with the pinned compiler; fewer means the dash problem is back.
ARG ADMB_OPT_OBJECTS=696
WORKDIR /build
RUN curl -fsSL -o admb.zip \
      "https://github.com/admb-project/admb/releases/download/admb-${ADMB_VERSION}/admb-${ADMB_VERSION}-src.zip" \
 && echo "${ADMB_SHA256}  admb.zip" | sha256sum -c - \
 && unzip -q admb.zip \
 && make -C "admb-${ADMB_VERSION}" -j"$(nproc)" SHELL=/bin/bash core \
 && dist="$(dirname "$(dirname "$(find "admb-${ADMB_VERSION}" -name 'libadmbo-*.a' | head -n 1)")")" \
 && echo "ADMB dist folder: $dist" \
 && mkdir -p "/opt/admb/${ADMB_VERSION}" \
 && cp -a "$dist/bin" "$dist/include" "$dist/lib" "admb-${ADMB_VERSION}/LICENSE.txt" "/opt/admb/${ADMB_VERSION}/" \
 && cd "/opt/admb/${ADMB_VERSION}/lib" \
 && lib="$(ls libadmbo-*.a)" \
 && n="$(ar t "$lib" | wc -l)" \
 && if [ "$n" -ne "${ADMB_OPT_OBJECTS}" ]; then \
      echo "ERROR: $lib has $n objects, expected ${ADMB_OPT_OBJECTS} (incomplete ADMB build?)" >&2; exit 1; fi \
 && ln -s "$lib" libadmbo.a \
 && rm -rf /build/admb.zip "/build/admb-${ADMB_VERSION}"

# --- SEAPODYM ---------------------------------------------------------------
# Git URL of the source, only when no local clone is given (the source is not public).
ARG SEAPODYM_REPO=""
# What BUILD-INFO.txt says about the source (no URL: the image is public, the source is not).
ARG SEAPODYM_SOURCE="fork of the SPC seapodym-codebase (master 4fdd19a + corrections and options of the skipjack super-fishery configuration), branch dev-seapodym-small-pelagic"
ARG SEAPODYM_COMMIT
ARG SEAPODYM_DIST
# Files of patches/ applied in this order after checkout (space-separated; empty for none).
ARG SEAPODYM_PATCHES="admb-12.3-get_fp.patch"
# Same flags as the native build in /opt/seapodym/current/BUILD-INFO.txt.
ARG SEAPODYM_CFLAGS="-DTRUE=true -DFALSE=false -D __GNUDOS__ -Dlinux -O3 -DOPT_LIB -Wall -Wno-deprecated -I/opt/admb/12.3/include -I/usr/include/libxml2 -IDOM/src -Isrc"
ARG SEAPODYM_LFLAGS="-no-pie -L/opt/admb/12.3/lib -ladmbo -ldl -lstdc++ -l:libxml2.so.16 -lm"
COPY patches /build/patches
WORKDIR /build/seapodym
# A local clone is owned by another uid: safe.directory lets git read it; allowAnySHA1InWant lets it
# serve a commit by hash.
RUN --mount=type=bind,from=seapodym-git,target=/build/seapodym-git \
    if [ -f /build/seapodym-git/HEAD ]; then src=file:///build/seapodym-git; else src="${SEAPODYM_REPO}"; fi \
 && if [ -z "$src" ]; then \
      echo "ERROR: no SEAPODYM source. Pass --build-context seapodym-git=<clone>/.git or --build-arg SEAPODYM_REPO=<url>" >&2; exit 1; fi \
 && echo "SEAPODYM source: $src" \
 && git init -q . \
 && git -c safe.directory='*' -c uploadpack.allowAnySHA1InWant=true fetch -q --depth 1 "$src" "${SEAPODYM_COMMIT}" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "${SEAPODYM_COMMIT}" \
 && for p in ${SEAPODYM_PATCHES}; do echo "applying $p"; git apply "/build/patches/$p" || exit 1; done \
 && for mk in Makefile Makefile.hab; do \
      make -j"$(nproc)" -f "$mk" CFLAGS="${SEAPODYM_CFLAGS}" LFLAGS="${SEAPODYM_LFLAGS}" > "/build/make-$mk.log" 2>&1 \
        || { tail -n 50 "/build/make-$mk.log"; exit 1; }; \
    done \
 && mkdir -p /opt/seapodym/bin /opt/seapodym/share \
 && cp bin/seapodym bin/seapodym_habitats /opt/seapodym/bin/ \
 && cp LICENSE.md /opt/seapodym/share/ \
 && cp "/opt/admb/${ADMB_VERSION}/LICENSE.txt" /opt/seapodym/share/ADMB-LICENSE.txt \
 && cp -a example-configs/habitat /opt/seapodym/share/example-habitat \
 && { echo "SEAPODYM ${SEAPODYM_COMMIT}"; echo "source: ${SEAPODYM_SOURCE}"; \
      echo "ADMB ${ADMB_VERSION} sha256 ${ADMB_SHA256}"; \
      g++ --version | head -n 1; dpkg-query -W -f='${Package} ${Version}\n' libxml2-dev libc6-dev; \
      for p in ${SEAPODYM_PATCHES}; do echo "patch $p sha256 $(sha256sum "/build/patches/$p" | cut -d' ' -f1)"; done; } \
      > /opt/seapodym/share/BUILD-INFO.txt \
 # Reproducible archive: sorted names, fixed dates and owners, no gzip timestamp.
 && tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -C /opt -cf - seapodym \
      | gzip -9 -n > "/build/${SEAPODYM_DIST}" \
 && sha256sum "/build/${SEAPODYM_DIST}"

############################################################################
FROM scratch AS dist
ARG SEAPODYM_DIST
COPY --from=builder /build/${SEAPODYM_DIST} /

############################################################################
FROM base AS python
# The process (entrypoint) and its locked dependencies, in a uv-managed CPython.
# Same paths as in the runtime stage, because the virtual environment links to its interpreter.
ARG PYTHON_VERSION=3.13.18
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy
RUN uv python install "${PYTHON_VERSION}"
WORKDIR /build/process
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project --python "${PYTHON_VERSION}"
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --python "${PYTHON_VERSION}" \
 # Size: drop what a run never uses (package test suites, bytecode caches, GUI and docs of CPython).
 # A run lasts minutes, so compiling modules on import costs nothing noticeable.
 && find /opt/venv /opt/python -depth -type d \( -name tests -o -name __pycache__ \) -prune -exec rm -rf {} + \
 && cd /opt/python/cpython-"${PYTHON_VERSION}"-linux-x86_64-gnu \
 && rm -rf share include lib/python3.13/idlelib lib/python3.13/tkinter lib/python3.13/turtledemo \
           lib/python3.13/ensurepip lib/libtcl* lib/libtk* lib/tcl* lib/tk* \
 && /opt/venv/bin/python -c "import seapodym_twin_process.run, xarray, netCDF4, boto3, dymfile"

############################################################################
FROM base AS runtime
# time: GNU time, used by the process to measure the model's peak memory.
# Retries: snapshot.ubuntu.com sometimes answers 502/503.
RUN apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends libxml2-16 time \
 && rm -rf /var/lib/apt/lists/*
# Declared after apt-get, so that a new SEAPODYM version does not invalidate the package layer.
ARG SEAPODYM_COMMIT
ARG SEAPODYM_DIST
ARG SEAPODYM_DIST_SHA256
ARG IMAGE_TAG=dev
# The archive must match its pinned sha256, and its BUILD-INFO.txt must name SEAPODYM_COMMIT.
RUN --mount=type=bind,from=seapodym-dist,target=/dist \
    f="/dist/${SEAPODYM_DIST}" \
 && if [ ! -f "$f" ]; then \
      echo "ERROR: ${SEAPODYM_DIST} not found. Pass --build-context seapodym-dist=<folder that holds it>" >&2; exit 1; fi \
 && echo "${SEAPODYM_DIST_SHA256}  $f" | sha256sum -c - \
 && tar -xzf "$f" -C /opt --no-same-owner \
      seapodym/bin/seapodym seapodym/share/LICENSE.md seapodym/share/ADMB-LICENSE.txt seapodym/share/BUILD-INFO.txt \
 && mv /opt/seapodym/bin/seapodym /usr/local/bin/seapodym \
 && rmdir /opt/seapodym/bin \
 && grep -q " ${SEAPODYM_COMMIT}\$" /opt/seapodym/share/BUILD-INFO.txt
COPY --from=python /opt/python /opt/python
COPY --from=python /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    SEAPODYM_COMMIT=${SEAPODYM_COMMIT} \
    IMAGE_TAG=${IMAGE_TAG}
# The model writes newparfile.xml and ADMB scratch files in its working directory.
# EDITO may run the container under any uid, so /work is world-writable (sticky).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin seapodym \
 && mkdir -p /work && chmod 1777 /work
WORKDIR /work
USER 10001
LABEL org.opencontainers.image.title="seapodym-twin-process" \
      org.opencontainers.image.description="SEAPODYM-Fish (fork of the SPC codebase) packaged as an EDITO process" \
      org.opencontainers.image.licenses="BSD-3-Clause" \
      org.opencontainers.image.version="${IMAGE_TAG}" \
      eu.edito.seapodym.commit="${SEAPODYM_COMMIT}" \
      eu.edito.seapodym.dist="${SEAPODYM_DIST}" \
      eu.edito.seapodym.dist.sha256="${SEAPODYM_DIST_SHA256}" \
      eu.edito.seapodym.admb="12.3"
# Default command: one run driven by environment variables (see README).
# `docker run <image> seapodym -h` still calls the model directly.
CMD ["seapodym-process"]

############################################################################
FROM runtime AS test
ARG SEAPODYM_DIST
ARG SEAPODYM_DIST_SHA256
USER root
RUN --mount=type=bind,from=seapodym-dist,target=/dist \
    echo "${SEAPODYM_DIST_SHA256}  /dist/${SEAPODYM_DIST}" | sha256sum -c - \
 && tar -xzf "/dist/${SEAPODYM_DIST}" -C /opt --no-same-owner \
      seapodym/bin/seapodym_habitats seapodym/share/example-habitat \
 && mv /opt/seapodym/bin/seapodym_habitats /usr/local/bin/seapodym_habitats \
 && rmdir /opt/seapodym/bin
COPY --chmod=755 scripts/check-habitat /usr/local/bin/check-habitat
USER 10001

############################################################################
# Default target (the last stage is what `docker build .` produces): the runtime image, no test files.
FROM runtime AS release
