# codebase-atlas 解析用コンテナの外向き通信を、許可した宛先だけに絞る中継（#39）。
# 解析用コンテナ（atlas）は外へ直接出られないネットワークにだけつながり、外へはこの中継を通る。
# 宛先の一覧は allowed-hosts.txt（compose.yaml で読み取り専用で入れる。直したら `docker compose restart egress`）。
# 土台は解析用コンテナと同じ Ubuntu 24.04（社内ミラーは --build-arg BASE_IMAGE=... で差し替える）。
ARG BASE_IMAGE=mcr.microsoft.com/devcontainers/base:ubuntu-24.04
FROM ${BASE_IMAGE}

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends squid; \
    rm -rf /var/lib/apt/lists/*

COPY squid.conf /etc/squid/atlas.conf

EXPOSE 3128
# squid は root で起動し、設定どおり proxy ユーザーに切り替えて動く。-N は前面で動かす。
CMD ["squid", "-N", "-d", "1", "-f", "/etc/squid/atlas.conf"]
