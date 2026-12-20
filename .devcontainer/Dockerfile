# codebase-atlas 解析用コンテナ（docs/analysis-devcontainer.md）
#
# どの PC でも同じ版の解析ツールで、開いてすぐ解析を始めるためのイメージ。
# 版はすべてここで固定する（同じ断面から同じ索引・同じ構成ビューを作るため。GP-108 ルール5 と同じ考え方）。
# 版を上げるときは .devcontainer/verify-tools.sh と CI の「Analysis container」ジョブを通してから。
# 土台は Microsoft の devcontainers 用 Ubuntu 24.04（MCR 配布。Docker Hub の取得回数制限を受けない）。
# 社内ミラーを使うときは --build-arg BASE_IMAGE=... で差し替える（Ubuntu 24.04 系であること）。
ARG BASE_IMAGE=mcr.microsoft.com/devcontainers/base:ubuntu-24.04
FROM ${BASE_IMAGE}

# ---- 固定する版 ------------------------------------------------------------
# LLVM は Ubuntu 24.04 の既定（18）。clangd・pp-trace・clang-check などを同じ版にそろえる。
ARG LLVM_VERSION=18
# Node.js（LTS）。公式配布物を SHASUMS256.txt で照合して入れる。
ARG NODE_VERSION=26.15.1
# TypeScript は tsserver を同梱する 6 系に固定する（typescript-language-server が使う）。
ARG TYPESCRIPT_VERSION=6.0.3
ARG TS_LANGUAGE_SERVER_VERSION=6.1.0
ARG UV_VERSION=0.14.0
# gitleaks: 調査ランナーが送る文脈と束に入れる成果物の秘密情報の検査（#27）。無いと送らずに止まる。
ARG GITLEAKS_VERSION=8.28.0
# clangd-indexer: 構成ごとに 1 回だけ静的索引を作る（#36）。Ubuntu の clang-tools には入っていないので、
# clangd の公式リリースの配布物を、LLVM と同じ版・チェックサムを固定して入れる。配布物は x86-64 だけ。
ARG CLANGD_INDEXER_VERSION=18.1.3
ARG CLANGD_INDEXER_SHA256=b590fcda6d3c377e083034ef594b738e0398bc5769d4c647e8790c807c50551d
# graphify は tools/atlas_graph.py の GRAPHIFY_TESTED_REF と同じコミット（tests/test_devcontainer.py が突き合わせる）。
ARG GRAPHIFY_REF=14f35e381cab8d0ae10824a336114a907c288146
ARG USERNAME=atlas
ARG USER_UID=1000
ARG USER_GID=1000

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

# Claude Code をこのコンテナで動かすときの、必須でない外向き通信を止める（#39）。
# 使用量の指標・エラー報告・/feedback（会話とコードを送り、5 年保持される）を出さない。
# 必要な宛先は api.anthropic.com と、購読プランなら claude.ai・platform.claude.com（docs/analysis-devcontainer.md）。
ENV CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    DISABLE_TELEMETRY=1 \
    DISABLE_ERROR_REPORTING=1 \
    DISABLE_FEEDBACK_COMMAND=1

# ---- OS のパッケージ --------------------------------------------------------
# C/C++ : clang 一式（clangd・clang-tidy・pp-trace など）・bear（Make 系から compile_commands.json）・CMake・Ninja
# 条件コンパイル: unifdef（ビルドが動かないときの代替。docs/designs/configuration-views.md）
# 探索  : ripgrep・universal-ctags・jq・git
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl xz-utils git openssh-client less \
      build-essential make cmake ninja-build pkg-config bear \
      "clang-${LLVM_VERSION}" "clangd-${LLVM_VERSION}" "clang-tools-${LLVM_VERSION}" \
      "clang-tidy-${LLVM_VERSION}" "clang-format-${LLVM_VERSION}" \
      "lld-${LLVM_VERSION}" "llvm-${LLVM_VERSION}" \
      unifdef universal-ctags ripgrep jq \
      python3 python3-venv python3-pip pipx \
 && rm -rf /var/lib/apt/lists/*

# 版番号なしの名前（clang・clangd・pp-trace …）でも呼べるようにする。
RUN set -eu; \
    for t in clang clang++ clangd clang-tidy clang-format clang-check clang-query pp-trace \
             clang-scan-deps clang-include-fixer run-clang-tidy llvm-symbolizer; do \
      if [ -x "/usr/bin/${t}-${LLVM_VERSION}" ]; then ln -sf "/usr/bin/${t}-${LLVM_VERSION}" "/usr/local/bin/${t}"; fi; \
    done

# ---- Node.js・TypeScript ---------------------------------------------------
RUN set -eu; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in amd64) narch=x64 ;; arm64) narch=arm64 ;; *) echo "unsupported arch: $arch" >&2; exit 1 ;; esac; \
    base="https://nodejs.org/dist/v${NODE_VERSION}"; \
    file="node-v${NODE_VERSION}-linux-${narch}.tar.xz"; \
    cd /tmp; \
    curl -fsSLO "${base}/${file}"; \
    curl -fsSLO "${base}/SHASUMS256.txt"; \
    grep " ${file}\$" SHASUMS256.txt | sha256sum -c -; \
    tar -xJf "${file}" -C /usr/local --strip-components=1 --no-same-owner; \
    rm -f "${file}" SHASUMS256.txt; \
    npm install -g --no-fund --no-audit \
      "typescript@${TYPESCRIPT_VERSION}" "typescript-language-server@${TS_LANGUAGE_SERVER_VERSION}"; \
    npm cache clean --force

# ---- graphify（GP-108 の決定的な数え方）-------------------------------------
ENV UV_TOOL_DIR=/opt/uv/tools \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python
RUN set -eu; \
    PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install "uv==${UV_VERSION}"; \
    uv tool install "git+https://github.com/sun-flat-yamada/graphify@${GRAPHIFY_REF}"; \
    chmod -R a+rX /opt/uv /opt/pipx

# ---- gitleaks（秘密情報の検査。#27）--------------------------------------------
# 公式の配布物と、同じリリースの checksums で確かめてから入れる。
RUN set -eu; \
    case "$(dpkg --print-architecture)" in amd64) arch=x64 ;; arm64) arch=arm64 ;; *) echo "unsupported arch" >&2; exit 1 ;; esac; \
    base="https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}"; \
    file="gitleaks_${GITLEAKS_VERSION}_linux_${arch}.tar.gz"; \
    tmp="$(mktemp -d)"; cd "$tmp"; \
    curl -fsSLO "${base}/${file}"; \
    curl -fsSLO "${base}/gitleaks_${GITLEAKS_VERSION}_checksums.txt"; \
    grep " ${file}\$" "gitleaks_${GITLEAKS_VERSION}_checksums.txt" | sha256sum -c -; \
    tar -xzf "${file}" gitleaks; \
    install -m 0755 gitleaks /usr/local/bin/gitleaks; \
    cd /; rm -rf "$tmp"

# ---- clangd-indexer（静的索引。#36）----------------------------------------------
# 入れるのは clangd-indexer だけ。常駐の clangd-index-server は入れない（常駐サービスを持ち込まない。
# 1 台の中では、索引のファイルを tools/atlas_clangd.py query が clangd --index-file で読む）。
# 配布物が x86-64 だけなので、arm64 では入れず、atlas-verify-tools が「この機械では使えない」と表示する。
RUN set -eu; \
    if [ "$(dpkg --print-architecture)" != amd64 ]; then echo "clangd-indexer: x86-64 only, skipped"; exit 0; fi; \
    file="clangd_indexing_tools-linux-${CLANGD_INDEXER_VERSION}.zip"; \
    tmp="$(mktemp -d)"; cd "$tmp"; \
    curl -fsSLO "https://github.com/clangd/clangd/releases/download/${CLANGD_INDEXER_VERSION}/${file}"; \
    echo "${CLANGD_INDEXER_SHA256}  ${file}" | sha256sum -c -; \
    python3 -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract(sys.argv[2], '.')" \
      "${file}" "clangd_${CLANGD_INDEXER_VERSION}/bin/clangd-indexer"; \
    install -m 0755 "clangd_${CLANGD_INDEXER_VERSION}/bin/clangd-indexer" /usr/local/bin/clangd-indexer; \
    cd /; rm -rf "$tmp"

# ---- 作業ユーザー -----------------------------------------------------------
# 土台には UID 1000 のユーザー（vscode など）がいるので、名前を atlas に付け替えて使う。
RUN set -eu; \
    if getent passwd "${USER_UID}" >/dev/null; then \
      old="$(getent passwd "${USER_UID}" | cut -d: -f1)"; \
      usermod -l "${USERNAME}" -d "/home/${USERNAME}" -m "${old}"; \
      groupmod -n "${USERNAME}" "$(getent group "${USER_GID}" | cut -d: -f1)"; \
    else \
      groupadd --gid "${USER_GID}" "${USERNAME}"; \
      useradd --uid "${USER_UID}" --gid "${USER_GID}" -m -s /bin/bash "${USERNAME}"; \
    fi; \
    true

# 作業ユーザーに root の権限を渡さない（#39）。土台のイメージが入れている sudo と、その許可の設定を外す。
# 道具を足すときは、コンテナの中で入れずに Dockerfile に足してイメージを作り直す。
RUN set -eu; \
    rm -f /etc/sudoers.d/*; \
    if getent group sudo >/dev/null; then gpasswd -d "${USERNAME}" sudo 2>/dev/null || true; fi; \
    if dpkg -s sudo >/dev/null 2>&1; then SUDO_FORCE_REMOVE=yes apt-get purge -y sudo; fi; \
    rm -rf /var/lib/apt/lists/*

COPY verify-tools.sh /usr/local/bin/atlas-verify-tools
COPY check-egress.sh /usr/local/bin/atlas-check-egress
RUN chmod 0755 /usr/local/bin/atlas-verify-tools /usr/local/bin/atlas-check-egress

USER ${USERNAME}
WORKDIR /workspaces
