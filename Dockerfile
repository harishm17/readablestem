# ReadableSTEM web app (FastAPI + worker thread). Production builds this file on Railway
# (docs/deploy-railway.md).
#   docker build -t readablestem .
#   docker run --rm -p 8080:8080 -e DATABASE_URL=sqlite:////tmp/a11y.db readablestem
#
# Base images are pinned by tag and digest; Dependabot (docker ecosystem) proposes updates.
# Digests read from the registries on 2026-10-07.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

# ---------------------------------------------------------------- build: locked venv
FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build

COPY --from=uv /uv /bin/uv
# UV_NO_CACHE: the download cache would only bloat this stage.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Dependencies first, so this layer is reused until uv.lock changes. No dev or browser
# groups.
COPY pyproject.toml uv.lock /app/
RUN uv sync --locked --no-dev --no-editable --no-install-project

COPY . /app
RUN uv sync --locked --no-dev --no-editable

# The SLANet-plus table-structure model (7.5 MB, Apache-2.0; see THIRD_PARTY_NOTICES.md),
# downloaded once here and refused unless its SHA-256 matches the pin in
# src/readablestem/pipeline/table_model.py. Without it, tables use PyMuPDF's own grid.
RUN /app/.venv/bin/python -m readablestem.pipeline.table_model --dir /app/models

# The pictures of /demo/compare (2.4 MB), drawn by the code and the MuPDF this image carries, so
# the first visitors after a start do not wait for them (src/readablestem/web/routes/
# demo_compare.py). A picture that cannot be drawn fails the build: a visitor would not get it
# either.
RUN /app/.venv/bin/readablestem ops demo-pictures

# The sample document (4 MB), made by the same code, so the first person to open it after a start
# does not wait three seconds for it (src/readablestem/web/sample.py). The build fails if it cannot
# be made.
RUN /app/.venv/bin/readablestem ops demo-sample

# The templates of the pages (2 MB compiled), so that a start loads them before the port opens
# and the first visitors do not wait for them (src/readablestem/web/warm.py). One that does not
# compile fails the build.
RUN /app/.venv/bin/readablestem ops page-templates

# ---------------------------------------------------------------- runtime
FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /app \
       --shell /usr/sbin/nologin app

# Word and PowerPoint uploads (T3-30) need LibreOffice's Writer and Impress components, run
# headless in a limited child process (src/readablestem/web/office_convert.py). They add a few
# hundred megabytes to the image and about 300 MB of memory while a file converts, so they
# are installed only when asked for: docker build --build-arg INSTALL_LIBREOFFICE=true .
# Without them the upload form takes PDFs only and says so (docs/deploy-railway.md).
ARG INSTALL_LIBREOFFICE=false
RUN if [ "$INSTALL_LIBREOFFICE" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends \
            libreoffice-writer-nogui libreoffice-impress-nogui \
            fonts-crosextra-carlito fonts-crosextra-caladea fonts-liberation2 \
        && rm -rf /var/lib/apt/lists/*; \
    fi

# Word downloads (docs/output.md, "The Word export") are made by pandoc, run as a child process
# (src/readablestem/pipeline/export_docx.py). Installed from the distribution, always: it is a
# statically linked program of about 200 MB on disk (the installed size of the Ubuntu pandoc
# 3.7 package is 201,810 kB; the trixie package is of the same order, read the real figure
# from the first build's `docker history`). pandoc is GPL-2.0-or-later and is only ever run,
# never linked (THIRD_PARTY_NOTICES.md). Without it the job page shows no Word button.
# Its version is fixed here (docs/dependencies.md): the markup of the Word file depends on it. A
# Debian point release that replaces this version fails the step until the pin is moved, which
# is a change someone makes on purpose and the tests then run against.
RUN apt-get update \
    && apt-get install -y --no-install-recommends pandoc=3.1.11.1+ds-2 \
    && rm -rf /var/lib/apt/lists/* \
    && pandoc --version | head -n 1

# pid 1. Without an init the web app is pid 1 of the container, and nothing reaps what the LaTeX
# sandbox leaves behind when its caller is killed (the program's orphans are re-parented to pid 1):
# they pile up as zombies, and a hostile document can make that happen on purpose. tini is the
# ENTRYPOINT below; it forwards signals to the app and reaps every orphan.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/* \
    && tini --version

# LaTeX source uploads are converted by LaTeXML, run as a Perl child inside
# bubblewrap (src/readablestem/core/sandbox.py, src/readablestem/source/). The distribution's
# `latexml` package (with bubblewrap, the sandbox it runs in, and util-linux's `prlimit`; the
# build fails when either program is missing) pulls in TeX Live's base (texlive-latex-base), ImageMagick and their Perl
# bindings. Installed only when asked for:
#   docker build --build-arg INSTALL_LATEXML=true .
# (on Railway: the service variable INSTALL_LATEXML=true; docs/deploy-railway.md, "LaTeXML").
# Without it the app takes no LaTeX source. The measured size is in that section.
# ImageMagick is locked down right after the install: its policy allows only PNG, JPEG and GIF
# and names PS, EPS, PDF, XPS, URL and the rest as denied (source/imagemagick-policy.xml). The
# build fails if no policy file was replaced or the policy does not list the PDF denial.
# LaTeXML's version is fixed for the same reason as pandoc's; bubblewrap and util-linux follow
# Debian's security updates (docs/dependencies.md says why for each).
ARG INSTALL_LATEXML=false
COPY src/readablestem/source/imagemagick-policy.xml /opt/imagemagick-policy.xml
RUN if [ "$INSTALL_LATEXML" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends latexml=0.8.8-2 bubblewrap util-linux \
        && rm -rf /var/lib/apt/lists/* \
        && for dir in $(ls -d /etc/ImageMagick-*); do cp /opt/imagemagick-policy.xml "$dir/policy.xml"; done \
        && identify -list policy | grep -c 'pattern: PDF' \
        && command -v bwrap && command -v prlimit \
        && latexml --VERSION | head -n 1 \
        && latexmlpost --VERSION | head -n 1; \
    fi

# The official image carries Python's own library as source only, and the app user cannot write the
# compiled files, so each process compiled what it imports again: a server start, and every child
# that reads a file. unchecked-hash: used whatever times a builder gives the files (nothing changes
# them after this step). -f: also the files this step itself has just imported.
RUN python -m compileall -f -q --invalidation-mode unchecked-hash \
        "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"

WORKDIR /app
# Owned by root and read-only to the app user: the process cannot rewrite its own code.
COPY --from=build /app /app

# MALLOC_ARENA_MAX: glibc otherwise adds memory arenas (up to eight a core) as threads allocate at
# the same time, and the web process keeps them (docs/deploy-railway.md, "Memory, CPU and request
# size"). Child processes that read a document set the same value for themselves (core/childenv.py).
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2 \
    PORT=8080 \
    TABLE_MODEL_DIR=/app/models

# The production profile's image facts (src/readablestem/ops/production.profile.toml,
# "[image_facts]"): what this image carries (TeX Live packages, LaTeXML, pandoc, LibreOffice;
# lxml should read as absent), measured here and written into the installed copy of the profile, so they are filled by
# the build and never typed. A check that needs a program counts as on only when these name it.
# The same command writes the TeX distribution's package names (names only, from texdoc's data
# in texlive-base) beside src/readablestem/source/support.py, so a stopped LaTeX job can tell a
# TeX package this tool does not read from the instructor's own; without LaTeXML there is none.
RUN readablestem ops image-facts --write

USER 10001:10001
EXPOSE 8080

# Railway's deploy check is its own setting (/healthz, in .railway/railway.ts); local Docker
# uses this one.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]

# tini is pid 1 (see above); Railway runs the image's CMD behind this ENTRYPOINT.
ENTRYPOINT ["tini", "--"]
CMD ["readablestem", "serve", "--host", "0.0.0.0", "--port", "8080"]
