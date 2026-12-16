# 部署指南

[English](DEPLOYMENT.md) | 中文

## 1. 主机目录结构

发布副本把源码和运行数据分开。运行数据位于宿主机 `data/engine/`，并挂载进容器：

```text
data/engine/
├── certs/                 # mTLS 客户端证书和私钥（如使用）
├── secrets/
│   ├── main/             # 登录 Token、UID、MQTT 凭据
│   └── ntfy-watchdog.env # 可选看门狗通知配置
├── state/                 # 看门狗和运行状态文件
└── logs/                  # 本地看门狗和服务日志
```

不要把 `.env`、证书、Token JSON、MQTT 密码、数据库导出或日志放入源码目录。

## 2. 主 Compose 环境

复制 `.env.example` 为 `.env`，填写占位值。

| 变量 | 用途 |
| --- | --- |
| `ENCRYPTION_KEY` | 加密 Web 应用保存的 Provider 材料；需要保持稳定。 |
| `SECRET_KEY_BASE` | Phoenix/LiveView Socket 安全密钥。 |
| `RELEASE_COOKIE` | 无头 Provider 登录使用的分布式 Erlang Cookie。 |
| `DATABASE_PASS` | `xpengmate` 数据库/用户的 PostgreSQL 密码。 |
| `GRAFANA_ADMIN_PASSWORD` | Grafana 管理员密码。 |
| `XPENG_PROVIDER_TOKEN` | Web、Engine 和可选适配器使用的 Bearer Token。 |
| `XPENG_VIN` | 本地 Web/Engine 配置使用的车辆 VIN。 |
| `XPENG_USABLE_BATTERY_KWH` | 可用电池容量（kWh），不是理论电池包容量。 |
| `XPENG_CAR_NAME` | Web 界面中的车辆显示名称。 |
| `XPENG_SOURCE` | `xpeng`、`ha` 或 `provider`。 |
| `XPENG_PROVIDER_UPSTREAM_URL` | `XPENG_SOURCE=provider` 时的上游 Provider 地址。 |
| `XPENG_PROVIDER_UPSTREAM_TOKEN` | 中继模式使用的上游 Provider Token。 |
| `XPENG_HA_URL`、`XPENG_HA_TOKEN`、`XPENG_HA_ENTITY_PREFIX` | Home Assistant 数据源配置。 |
| `XPENG_ASLEEP_AFTER` | 车辆静止后，遥测静默多少秒视为休眠。 |
| `AMAP_KEY` | 可选的高德 Web 服务 Key，用于逆地理编码。 |
| `NOMINATIM_PROXY` | 可选的 Nominatim/OpenStreetMap 客户端 HTTP 代理。 |
| `XPENGMATE_PORT` | Web 应用宿主机端口，默认 `4100`。 |
| `GRAFANA_PORT` | Grafana 宿主机端口，默认 `3003`。 |
| `TZ` | 容器时区，默认 `Asia/Shanghai`。 |

## 3. 适配器环境

适配器在 `adapter/` 下有自己的 `.env`。使用绑定目标车辆或已获得车辆授权的专用 XPENG 账号。获得授权的共享账号或副账号可以采集实时 REST 快照和 MQTT 遥测；云端历史行程、充电记录和能耗日报接口可能仍不可用。

| 变量 | 用途 |
| --- | --- |
| `LOGIN_HOST`、`LOGIN_PORT` | 登录服务在容器内的绑定地址和端口。 |
| `ADAPTER_HOST`、`ADAPTER_PORT` | 采集服务在容器内的绑定地址和端口。 |
| `PROVIDER_TOKEN` | 采集器健康检查和 Provider 路由使用的 Bearer Token。 |
| `XPENG_ACCOUNT` | 账号隔离标签，通常为 `main`。 |
| `XPENG_MAIN_DATA_DIR` | 容器内适配器运行目录。 |
| `XPENG_MAIN_LIVE_DIR` | 容器内实时快照目录。 |
| `XPENG_MOBILE` | 可选账号手机号；登录页面也可以交互输入。 |
| `XP_SECRET`、`XP_DI` | 安装绑定的签名材料；从机密目录挂载，不提交到 Git。 |
| `XP_UID` | 登录成功后写入的账号 UID。 |
| `XPENG_CLIENT_CERT`、`XPENG_CLIENT_KEY` | mTLS 证书和私钥在容器内的路径。 |
| `XPENG_USABLE_BATTERY_KWH` | 可用电池容量（kWh）。 |
| `BIND_ADDRESS` | 已发布端口的可选主机/网卡；默认 `127.0.0.1`。 |
| `XPENG_HOST_DATA_DIR` | 挂载到适配器运行目录的宿主机目录；默认 `../data/engine`。 |

## 4. 构建和启动

主栈：

```bash
docker compose up -d --build
```

适配器登录服务：

```bash
cd adapter
docker compose up -d --build
```

适配器采集器：

```bash
docker compose --profile collector up -d --build
```

## 5. 健康检查

主 Engine：

```bash
curl -fsS http://127.0.0.1:8201/healthz
```

适配器采集器（Token 来自 `adapter/.env`）：

```bash
curl -fsS -H "Authorization: Bearer ${PROVIDER_TOKEN}" \
  http://127.0.0.1:8210/healthz
```

Web 应用和 Grafana 通过配置的宿主机端口访问。服务状态异常时检查 Compose 状态和日志：

```bash
docker compose ps
docker compose logs --tail=100 engine xpengmate
```

## 6. 构建说明

- 本次发布允许公开构建联网拉取依赖：Docker 基础镜像、Elixir/Hex 依赖和 Python/PyPI 包在构建时下载。
- Elixir Dockerfile 在 `docker compose build` 时获取生产 Hex 依赖。
- 适配器基础镜像从 `adapter/requirements.txt` 安装 Python 依赖。
- 采集器运行时复用适配器基础镜像并复制 `app/`。
- 已发布端口默认绑定回环地址；只有私有局域网或 VPN 网卡才需要设置 `BIND_ADDRESS`。

## 7. 地图和地理编码配置

高德瓦片、高德逆地理编码接口、Nominatim 回退、GCJ-02/WGS-84 坐标系说明以及 Grafana 面板清单，见 `docs/MAPS.zh-CN.md`。

## 8. 备份

至少备份：

- 主项目和适配器的 `.env` 文件。
- `data/engine/secrets/` 和 `data/engine/certs/`。
- PostgreSQL 数据库，使用常规 Postgres dump 或容器卷备份。
- 本源码树内已提供 Grafana 配置面板；Grafana 数据卷中仍可能保留本地偏好设置。

数据库导出前暂停或短暂停止写入，以保证备份记录一致。
