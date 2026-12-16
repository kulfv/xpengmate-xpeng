# XPengMate XPENG 适配器栈

[English](README.md) | 中文

面向 XPENG 车辆的自托管遥测系统，基于 TeslaMate 衍生的 Elixir Web 应用、Python Provider/中继 Engine、PostgreSQL、Mosquitto MQTT、Grafana 面板、可选的 Python 登录/采集适配器，以及可选的本地 Ntfy 看门狗。

本版本只启用只读遥测：行程、充电记录、位置、车辆状态和仪表盘；不开放车辆控制指令。

## 目录结构

```text
.
├── elixir/                 # TeslaMate 衍生的 Elixir Web 应用
├── engine/                 # Python Engine：XPENG 直连、Home Assistant 或 Provider 中继
├── grafana/                # Grafana 配置和 Dashboard
├── adapter/                # 可选 XPENG 登录服务和兼容 Tesla 的采集器
├── watchdog/               # 可选本地健康看门狗和唤醒观察器
├── scripts/                # 部署、凭据安装和冒烟测试辅助脚本
├── docs/                   # 架构、部署和安全说明
├── docker-compose.yml       # 主 Web/Engine/数据库/MQTT/Grafana 栈
├── docker-compose.teslamateapi.yml
├── Dockerfile              # Elixir Web 镜像
└── .env.example            # 非机密变量名和占位值
```

## 前置条件

- 已安装 Docker Engine 和 Docker Compose 插件的 Linux 主机。
- 构建镜像时可访问外网，以下载 Docker 基础镜像、Hex/Elixir 依赖和 PyPI 包；本次公开构建允许联网拉取依赖。
- 为证书、登录 Token、MQTT 凭据和运行状态准备私有目录。这些文件挂载进容器，不能写入镜像，也不能提交到 Git。

## 快速开始

### 1. 准备主栈环境

```bash
cp .env.example .env
chmod 600 .env
```

填写必要配置：

- `ENCRYPTION_KEY`、`SECRET_KEY_BASE`、`RELEASE_COOKIE`：应用机密。
- `DATABASE_PASS`：PostgreSQL 密码。
- `GRAFANA_ADMIN_PASSWORD`：Grafana 管理员密码。
- `XPENG_PROVIDER_TOKEN`：Web、Engine 和可选适配器共用的强随机 Bearer Token，可用以下命令生成：

```bash
openssl rand -hex 24
```

- `XPENG_VIN`、`XPENG_USABLE_BATTERY_KWH`、`XPENG_CAR_NAME`：本地车辆显示配置。
- `AMAP_KEY`：可选的高德 Web 服务 Key，用于国内逆地理编码；不使用高德时留空。

创建本地运行目录：

```bash
mkdir -p data/engine/certs data/engine/secrets/main data/engine/state data/engine/logs
```

### 2. 启动主栈

```bash
docker compose up -d --build
```

检查服务：

```bash
docker compose ps
curl -fsS http://127.0.0.1:8201/healthz
```

默认本地地址：

- Web 应用：`http://localhost:${XPENGMATE_PORT:-4100}`
- Grafana：`http://localhost:${GRAFANA_PORT:-3003}`

Engine 在宿主机 `127.0.0.1:8201` 监听；Web 应用通过 Compose 内网访问 Engine。

### 3. 可选 XPENG 登录/采集适配器

```bash
cd adapter
cp .env.example .env
chmod 600 .env
docker compose up -d --build
docker compose --profile collector up -d --build
```

登录服务绑定 `${BIND_ADDRESS:-127.0.0.1}:8765`；采集器健康检查接口绑定 `${BIND_ADDRESS:-127.0.0.1}:8210`。这些端口只应暴露给私有局域网或 VPN，不要直接发布到公网。

使用绑定目标车辆或已获得车辆授权的专用 XPENG 账号。获得授权的共享账号或副账号可以采集实时 REST 快照和 MQTT 遥测；云端历史报表接口可能仍受限。

如果主 Engine 通过适配器作为上游 Provider，在主 `.env` 中设置：

```text
XPENG_SOURCE=provider
XPENG_PROVIDER_UPSTREAM_URL=http://<私有适配器主机>:8210
XPENG_PROVIDER_UPSTREAM_TOKEN=<与 PROVIDER_TOKEN 相同的强 Token>
```

只有两个栈处于同一网络时，才使用 Compose 服务名或私有局域网地址。

## 数据源

Engine 支持三种实时数据源模式：

| `XPENG_SOURCE` | 用途 |
| --- | --- |
| `xpeng` | Engine 使用挂载的证书、租户材料和账号 Token 直连 XPENG 云端。 |
| `ha` | 通过 WebSocket 读取 Home Assistant XPENG 集成的遥测数据。 |
| `provider` | 中继另一个兼容 Tesla 的 XPENG Provider，例如 `adapter/` 中的可选采集器。 |

Provider 契约和进程边界见 `docs/ARCHITECTURE.md`。

## 地图与国内地理编码

上游默认地图和逆地理编码路径使用 OpenStreetMap/Nominatim。在 Nominatim 不可达的网络环境中，可设置 `AMAP_KEY` 使用高德 Web 服务 Key。高德瓦片层和逆地理编码路径均为可选；Key 只能放在 `.env`，不能写入源码、Dashboard 或教程示例。

不同地图服务商可能使用不同坐标系。未经明确转换步骤，不要混用 WGS-84 的 OSM 坐标和 GCJ-02 的高德坐标。瓦片、逆地理编码、坐标系和 Grafana 面板细节见 `docs/MAPS.zh-CN.md`。

## 配置与运维

- 部署说明：`docs/DEPLOYMENT.md` / `docs/DEPLOYMENT.zh-CN.md`
- 地图与地理编码：`docs/MAPS.md` / `docs/MAPS.zh-CN.md`
- 安全和机密处理：`docs/SECURITY.md`
- 适配器说明：`adapter/README.md`
- 看门狗说明：`watchdog/README.md`
- 发布检查清单：`docs/RELEASE-CHECKLIST.md`

## 开发检查

适配器 Python 测试：

```bash
cd adapter
python3 -m pip install -r requirements.txt pytest
PYTHONPATH=app pytest -q
```

Elixir 应用测试需要标准 Elixir/OTP 工具链，并在 `elixir/` 目录运行。

## 上游归属与许可证

本仓库包含基于 TeslaMate 及相关开源 XPENG 集成修改的代码。请保留随附的 `LICENSE`、`NOTICE`、`CHANGELOG.md` 和 `TRADEMARK.md` 文件；再分发前阅读上游许可证条款。
