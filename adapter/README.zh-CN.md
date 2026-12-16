# XPENG 适配器：登录服务和采集器

[English](README.md) | 中文

`adapter/` 包含一个可选 Python 服务，用于国内 XPENG 账号登录、Token 持久化、REST 快照映射、只读 MQTT 采集，以及兼容 Tesla 的 Provider HTTP 层。

## 服务

- `xpeng-adapter-login`：登录服务，容器端口 `8765`。
- `xpeng-adapter-collector`：Provider/采集服务，容器端口 `8210`，使用 `collector` Compose Profile 启动。

## 账号选择

使用专门用于本采集器的 XPENG 账号登录。该账号需绑定目标车辆，或已获得车辆授权，以便读取 REST 快照并订阅车辆 MQTT 遥测。获得车辆数据授权的共享账号或副账号可以采集实时车辆状态；云端历史行程、充电记录和能耗日报等接口可能仍受限。采集器的 Token、MQTT 凭据和历史存储应与日常手机 App 会话分开。

## 启动

```bash
cp .env.example .env
chmod 600 .env
docker compose up -d --build
docker compose --profile collector up -d --build
```

登录页面和采集器默认发布到回环地址。只有私有局域网或 VPN 网卡才需要设置 `BIND_ADDRESS`。

## 运行数据

适配器把 `${XPENG_HOST_DATA_DIR:-../data/engine}` 挂载到容器内 `/data/engine`。共享证书放在 `certs/`，账号 Token/MQTT 凭据放在 `secrets/main/`。这些目录已排除出 Git。

## 配置

适配器环境变量表见 `../docs/DEPLOYMENT.zh-CN.md`。中继模式启用时，适配器 `PROVIDER_TOKEN` 必须与上游 Engine 期望的 Token 一致。

## 源码结构

```text
app/
├── login_service.py
├── collector_service.py
├── verify_rest.py
├── verify_history.py
├── vendor/                  # 国内签名、登录和续期辅助模块
└── xpeng_adapter/
    ├── account.py           # 账号隔离和历史接口
    ├── adapter_service.py
    ├── freshness.py
    ├── history.py
    ├── mapping.py
    ├── mqtt.py
    ├── provider.py
    ├── secrets_store.py
    ├── session.py
    ├── snapshot.py
    └── weather.py
```

## 只读行为

采集器读取 REST 快照和 MQTT 遥测，不发送车辆控制指令。

## 测试

```bash
python3 -m pip install -r requirements.txt pytest
PYTHONPATH=app pytest -q
```

## 校验脚本

登录后，登录容器可运行：

```bash
docker compose exec xpeng-adapter-login python /app/verify_rest.py
docker compose exec xpeng-adapter-login python /app/verify_history.py
```

这些脚本报告字段是否存在、类型、长度和业务响应键；不应打印 Token 明文或 MQTT 密码。
