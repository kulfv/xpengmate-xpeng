# 地图与逆地理编码配置

本项目的地图功能分为三个独立部分：

1. **逆地理编码：** 把已保存的经纬度转换为地址名称。
2. **栅格底图瓦片：** Web 页面和 Grafana 中显示的背景地图。
3. **外部位置链接：** 在浏览器地图中打开当前车辆位置。

## 数据流

```text
车辆 / 适配器 / Engine
        │
        ▼
PostgreSQL positions（纬度、经度）
        │
        ├──► Elixir Geocoder ──► 高德逆地理编码（已配置 AMAP_KEY 时）
        │                        └─ 否则使用 Nominatim / OpenStreetMap
        ├──► Web 地图瓦片层 ──► 高德道路瓦片
        └──► Grafana 地图面板 ──► 高德道路瓦片
```

行驶轨迹和位置历史保存在本地 PostgreSQL 数据库；只有正在查询的坐标会发送给已配置的逆地理编码服务。

## 逆地理编码

源码：`elixir/lib/teslamate/locations/geocoder.ex`。

| 条件 | 使用服务 | 接口 |
| --- | --- | --- |
| 已设置 `AMAP_KEY` | 高德逆地理编码 | `https://restapi.amap.com/v3/geocode/regeo` |
| `AMAP_KEY` 为空或未设置 | Nominatim / OpenStreetMap | `https://nominatim.openstreetmap.org/reverse` |

`AMAP_KEY` 属于服务端机密，只能放在主项目的 `.env` 文件中，不能写入 Elixir 源码、前端脚本、Grafana JSON、教程示例或 Issue。

```text
AMAP_KEY=你的高德 Web 服务 Key
```

可选的 Nominatim 代理配置：

```text
NOMINATIM_PROXY=http://代理地址:端口
```

高德逆地理编码的坐标参数顺序为 `location=经度,纬度`，代码中已按该顺序拼接。

## 栅格瓦片

### Web 页面

源码：`elixir/lib/teslamate_web/components/map_components.ex`。

当前高德瓦片地址：

```text
https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}
```

地图客户端会在 `1`、`2`、`3`、`4` 四个子域名之间轮换。当前配置下，瓦片接口不使用 `AMAP_KEY`。

### Grafana 面板

高德瓦片地址写在以下 Dashboard JSON 中：

- `grafana/dashboards/trip.json`
- `grafana/dashboards/visited.json`
- `grafana/dashboards/charging-stats.json`
- `grafana/dashboards/internal/drive-details.json`
- `grafana/dashboards/internal/charge-details.json`

如果把 Web 地图切换到其他瓦片服务商，也要同步更新这些 Grafana 面板；否则行程页面和 Grafana 地图可能使用不同底图。

## 坐标系说明

- 高德国内道路瓦片使用 **GCJ-02**。
- 上游 OpenStreetMap/Nominatim 底图和地名通常使用 **WGS-84**。
- 当前高德瓦片路径与项目保存的车辆坐标保持在同一 GCJ-02 基准上，避免标记点和瓦片之间出现偏移。

实现注意：当馈送数据 `coordType` 为 `2` 时，适配器快照元数据会记录 `coordinate_system="GCJ-02"`。Engine 的 Tesla 兼容 Provider 状态仍设置 `native_type="WGS"`；这是兼容性元数据字段，并不代表已经完成 GCJ-02 到 WGS-84 的坐标转换。

不要在没有显式坐标转换的情况下混用 WGS-84 的 OSM 瓦片和 GCJ-02 坐标。如果地图标记点偏移、轨迹线错位，通常就是瓦片坐标系和存储坐标坐标系不一致。

## 外部标记链接

车辆概览页面会打开：

```text
https://uri.amap.com/marker?position=经度,纬度
```

该链接只打开高德公开地图页面，不上传遥测数据，也不发送车辆控制指令。

## 高德 Key 配置步骤

1. 登录高德开放平台控制台，创建 Web 服务类型 Key。
2. 按服务商提供的安全限制配置来源域名或服务器 IP 白名单。
3. 只把 Key 复制到本地 `.env` 文件。
4. 修改 `AMAP_KEY` 后重启 Web/Engine 服务。

## 国内网络说明

部分国内网络环境下，Nominatim/OpenStreetMap 可能无法访问或响应很慢。如果没有配置 `AMAP_KEY` 且 Nominatim 超时，瓦片和轨迹可能正常显示，但地名会留空。

## 切回 OpenStreetMap 瓦片

如果要移除高德瓦片：

1. 修改 `map_components.ex` 中的瓦片地址为 OSM 瓦片地址。
2. 同步更新上面列出的五个 Grafana Dashboard JSON。
3. 混用 OSM WGS-84 瓦片和本项目存储坐标前，先确认坐标系转换方案。
4. 如果逆地理编码也想使用 Nominatim，保持 `AMAP_KEY` 为空。

## 隐私检查

- `AMAP_KEY`、Token、密码只保存在本地 `.env` 文件。
- 分享截图前，不要暴露真实高德 Key。
- 地图截图中应去除家庭住址、停车位置、VIN、车牌和账号标识。
- 部署前查看逆地理编码服务商的服务条款和数据政策。
