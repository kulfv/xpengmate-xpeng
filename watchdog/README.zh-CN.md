# XPengMate 看门狗和唤醒观察器

[English](README.md) | 中文

`watchdog/xpeng_watchdog.py` 是可选的本地 Python 看门狗。它检查必需容器、适配器和 Engine 健康接口、MQTT 新鲜度、Token 剩余有效期，并向 Ntfy 主题推送告警。

唤醒观察器检查新的行驶、充电、解锁、空调开启、哨兵模式及安全状态变化信号；车辆静止/空闲后再次出现活动时，通知 Elixir 日志进程恢复采集。

## 配置

看门狗读取环境变量文件。默认路径：

- 环境变量文件：`/data/engine/secrets/ntfy-watchdog.env`
- 健康状态：`/data/engine/state/watchdog-state.json`
- 唤醒状态：`/data/engine/state/wake-watchdog-state.json`
- 日志：`/data/engine/logs/xpeng-watchdog.log`

可通过 `XPENG_WATCHDOG_ENV`、`XPENG_WATCHDOG_STATE`、`WAKE_STATE_PATH` 和 `XPENG_WATCHDOG_LOG` 覆盖路径。

主要环境变量：

| 变量 | 用途 |
| --- | --- |
| `NTFY_BASE_URL` | Ntfy 服务器地址。 |
| `NTFY_TOPIC` | 告警 Ntfy 主题。 |
| `NTFY_USER`、`NTFY_PASSWORD` | 可选 Ntfy 基础认证凭据。 |
| `ADAPTER_URL` | 适配器采集器健康检查地址；默认 `http://127.0.0.1:8210/healthz`。 |
| `ENGINE_URL` | Engine 健康检查地址；默认 `http://127.0.0.1:8201/healthz`。 |
| `WAKE_RESUME_ENABLED` | 启用或禁用 Elixir 恢复动作。 |
| `WAKE_CHECK_INTERVAL_SECONDS` | 唤醒观察器循环间隔；默认 `1`。 |
| `WAKE_FRESH_MAX_SECONDS` | MQTT 分区/帧允许的最大年龄；默认 `60`。 |
| `WAKE_RESUME_RECHECK_SECONDS` | 再次尝试 Elixir 恢复前的最小间隔；默认 `10`。 |
| `WAKE_CLIMATE_OFF_GRACE_SECONDS` | 空调关闭后、空闲休眠可恢复前的宽限期；默认 `180`。 |
| `WAKE_SPEED_THRESHOLD_KMH` | 行驶速度阈值；默认 `0.5`。 |
| `WAKE_CHARGE_POWER_FLOOR_KW` | 充电功率兜底阈值；默认 `0.2`。 |
| `REQUIRED_CONTAINERS` | 看门狗检查的 Docker 容器名，逗号分隔。 |
| `XPENGMATE_CONTAINER` | 唤醒/恢复动作使用的容器名。 |

## 手动检查

```bash
python3 watchdog/xpeng_watchdog.py
python3 watchdog/xpeng_watchdog.py --test-push
python3 watchdog/xpeng_watchdog.py --wake-check
python3 watchdog/xpeng_watchdog.py --wake-daemon
```

`REQUIRED_CONTAINERS` 中的容器名应与部署的 Compose 项目匹配。如果主栈使用不同 Compose 项目名，需要相应调整。

## 安全

Ntfy 凭据只保存在环境变量文件中。脚本不打印 Ntfy 密码。不要提交看门狗环境变量文件、Token JSON 或 MQTT 凭据文件。
