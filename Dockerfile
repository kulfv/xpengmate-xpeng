FROM elixir:1.20.3-otp-29 AS builder

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ENV MIX_ENV=prod \
    HEX_MIRROR_URL=https://hexpm.upyun.com

RUN for attempt in 1 2 3; do \
      git clone --depth 1 https://github.com/hexpm/hex /tmp/hex && break; \
      sleep 2; \
    done \
    && cd /tmp/hex \
    && mix archive.build \
    && mix archive.install ./hex-*.ez --force \
    && for attempt in 1 2 3; do \
         curl -fSL https://github.com/erlang/rebar3/releases/latest/download/rebar3 -o /tmp/rebar3 && break; \
         sleep 2; \
       done \
    && chmod +x /tmp/rebar3 \
    && mix local.rebar rebar3 /tmp/rebar3 --force

WORKDIR /opt/app/elixir

COPY elixir/mix.exs elixir/mix.lock ./
RUN mix deps.get --only prod

COPY elixir/config/$MIX_ENV.exs config/$MIX_ENV.exs
COPY elixir/config/config.exs config/config.exs
RUN mix deps.compile

COPY elixir/assets assets
COPY elixir/priv/static priv/static

# This deployment adds a read-only LiveView page and does not change frontend
# CSS/JS sources. The previously digested assets are reused from the last
# successful release; therefore Node/npm and assets.deploy are intentionally
# skipped in this temporary build path.

COPY elixir/lib lib
COPY elixir/priv/repo/migrations priv/repo/migrations
COPY elixir/priv/gettext priv/gettext
COPY grafana/dashboards ../grafana/dashboards
COPY VERSION ../VERSION
COPY NOTICE LICENSE ../
RUN mix compile

COPY elixir/config/runtime.exs config/runtime.exs
RUN mix release --path /opt/built

# Read-only here: --chmod on the final COPY would also apply to the directory
# it creates and lock out the runtime user.
COPY --chmod=444 NOTICE LICENSE /opt/legal/

########################################################################

FROM debian:trixie-slim AS app

ENV LANG=C.UTF-8 \
    SRTM_CACHE=/opt/app/.srtm_cache \
    HOME=/opt/app

WORKDIR $HOME

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        libodbc2 \
        libsctp1 \
        libssl3t64 \
        libstdc++6 \
        tini \
        tzdata \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 --system nonroot \
    && useradd  --uid 10000 --system --gid nonroot --home-dir /home/nonroot --shell /sbin/nologin nonroot \
    && chown -R nonroot:nonroot .

RUN ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo Asia/Shanghai > /etc/timezone

COPY --from=builder /opt/legal/ /usr/share/doc/teslamate/

USER nonroot:nonroot
COPY --chown=nonroot:nonroot --chmod=555 entrypoint.sh /
COPY --from=builder --chown=nonroot:nonroot --chmod=555 /opt/built .

RUN mkdir $SRTM_CACHE

EXPOSE 4000

ENTRYPOINT ["tini", "--", "/bin/dash", "/entrypoint.sh"]
CMD ["bin/teslamate", "start"]
