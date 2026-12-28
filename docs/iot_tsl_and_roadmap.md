# Tian-Admin IoT 模块架构、TSL 规范与 AI 交接文档

> **用途**：供后续研发人员或其他 AI Agent 快速接手开发，包含线上环境拓扑、接口契约、工程约定与下一步待办任务清单。

---

## 1. 当前线上基础设施拓扑

所有前端 API 请求统一经由 **Nginx → Apache APISIX 网关 → Nacos 动态服务发现 → 对应微服务**。

| 组件 | 容器名 | 宿主机端口 | 账号 / 密码 / 库 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| 前端控制台 (Nginx) | `ehs-web` | `5173` | `admin` / `Admin@123456` | SPA + `/iam-api/`、`/iot-api/` 反代 |
| 网关 (Apache APISIX 3.11) | `ehs-apisix` | `9080` | Standalone 无 etcd | 限流 600/60s，响应头 `X-Gateway: apache-apisix` |
| 注册/配置中心 (Nacos 2.4.3) | `ehs-nacos` | `8848` / `9848` | 本地免登录 | 默认配置：`platform-common.yaml`、`iam-service.yaml`、`apisix-routes.yaml`、`iot-service.yaml` |
| 核心控制面 (iam-service) | `ehs-iam-service` | `8001` | 库 `ehs_iam_catalog_db` | 租户/RBAC/表单/流程/字典/上传配置 |
| 物联网微服务 (iot-service) | `ehs-iot-service` | `8002` | **独立库 `tian_iot_db`** | 插件/产品/TSL/设备/影子/遥测/MQTT 消费 |
| PostgreSQL 16 | `ehs-postgres` | `5432` | `ehs` / 见 `.env` 的 `POSTGRES_PASSWORD`（无默认值） | 含 `ehs_iam_catalog_db`、`tian_iot_db` |
| Valkey 8 (Redis 兼容) | `ehs-valkey` | `6379` | 无密码 / DB `0` | 权限缓存与后续 Celery Broker |
| NATS JetStream | `ehs-nats` | `4222` / `8222` | 无密码 | 异步事件总线 |
| RustFS 对象存储 (Apache 2.0) | `ehs-rustfs` | `9000` / `9001` | 见 `.env` 的 `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY`（无默认密钥） | 默认存储渠道 `rustfs-default`（兼容 MinIO/S3/OSS/COS） |
| MQTT Broker (Mosquitto 2) | `ehs-mosquitto` | `1883` | 本地匿名 | 订阅主题：`tian/+/telemetry` |

---

## 2. 工程目录与关键文件

- 共享 SDK：`libs/tian-auth-sdk`（包名 `tian-auth-sdk`，模块 `tian_auth_sdk`；**禁止重新引入 `ehs-auth-sdk`**）
- IoT 独立微服务：`services/iot-service/`
  - `Dockerfile`：独立构建镜像，非 root 用户 `tian`（uid `10002`），持久化插件卷 `iot_plugins:/app/data/iot-plugins`
  - `src/iot_service/models.py`：`iot_plugins`、`iot_plugin_instances`、`iot_products`、`iot_devices`（含 `shadow_reported`/`shadow_desired`）、`iot_telemetry`
  - `src/iot_service/plugin_runtime.py`：`.zip` 插件包 AST 静态安全校验（无执行风险）+ 示例插件包生成
  - `src/iot_service/mqtt_worker.py`：纯标准库异步 MQTT 3.1.1 客户端（零新增依赖）
  - `src/iot_service/nacos_client.py`：纯标准库 Nacos 配置初始化、服务注册与 10s 心跳
  - `src/iot_service/main.py`：REST API、TSL `min`/`max` 越限自动告警判定
- 前端管理页：`web/src/pages/IotManagePage.tsx`（4 Tab：设备台账 / 协议插件 / 产品与物模型 / 遥测与告警）
- 网关配置：`ops/apisix/config.yaml`、`ops/apisix/apisix.yaml`
- MQTT 配置：`ops/mosquitto/mosquitto.conf`

---

## 3. IoT 契约规范

### 3.1 厂商插件包规范（`.zip`）
```text
vendor-xxx-1.0.0.zip
├── manifest.json   # 必填: plugin_code, name, version, protocol, entry_point ("driver:ClassName")
└── driver.py       # 必须包含 entry_point 指定的类及 decode 方法
```
- 后端 `POST /iot-api/api/v1/iot/plugins/upload` 以 `multipart/form-data`（字段 `file`）接收。
- 可直接从 `GET /iot-api/api/v1/iot/plugins/sample-package` 下载标准示例包。

### 3.2 MQTT 遥测协议
- Topic：`tian/{device_code}/telemetry`
- Payload（JSON 对象）：如 `{"temperature": 43.2, "humidity": 68}`
- `iot-service` 订阅后自动：
  1. 查找 `device_code` 对应设备及其 `product.tsl_schema.properties`；
  2. 若属性为 `int`/`float` 且配置了 `min`/`max`，越限自动将 `is_alarm=true` 并将设备状态置为 `ALARM`；
  3. 更新 `iot_devices.shadow_reported` 与 `last_seen_at`，写入 `iot_telemetry`。

### 3.3 当前 TSL 结构（`iot_products.tsl_schema`）
```json
{
  "properties": [
    {
      "code": "temperature",
      "name": "环境温度",
      "data_type": "float",
      "unit": "°C",
      "access": "r",
      "min": -20,
      "max": 40,
      "step": 0.1,
      "required": true,
      "description": "超出范围自动告警"
    },
    {
      "code": "work_mode",
      "name": "工作模式",
      "data_type": "enum",
      "access": "rw",
      "enum_specs": [
        { "value": "0", "name": "自动" },
        { "value": "1", "name": "手动" }
      ]
    },
    {
      "code": "position",
      "name": "安装位置",
      "data_type": "struct",
      "fields": [
        { "code": "longitude", "name": "经度", "data_type": "float", "unit": "°" },
        { "code": "latitude", "name": "纬度", "data_type": "float", "unit": "°" }
      ]
    }
  ],
  "events": [
    {
      "code": "high_temp_alarm",
      "name": "高温告警",
      "level": "WARN",
      "output_params": [
        { "code": "temperature", "name": "当前温度", "data_type": "float", "unit": "°C" }
      ]
    }
  ],
  "services": [
    {
      "code": "set_interval",
      "name": "设置周期",
      "call_type": "sync",
      "input_params": [
        { "code": "interval", "name": "上报周期", "data_type": "int", "unit": "s", "min": 1 }
      ],
      "output_params": [
        { "code": "accepted", "name": "是否接受", "data_type": "bool" }
      ]
    }
  ]
}
```

---

## 4. 下一步待办任务（可直接交给其他 AI 执行）

1. **完善 TSL 编辑器（P0，已完成 2026-12-22）**
   - 编辑器采用主从工作台布局：左侧切换属性 / 事件 / 服务，右侧编辑当前条目；
   - 已支持 `enum_specs` 枚举键值列表与 `struct` 递归子字段可视化编辑；
   - 已支持 `Events.output_params` 与 `Services.input_params / output_params` 可视化编辑；
   - 已支持 TSL JSON 文件导入 / 导出，导入时校验必填结构并回填；
   - 校验与序列化逻辑位于 `web/src/lib/tsl.ts`，测试位于 `web/tests/tsl.test.mjs`（`cd web; npm test`）。
2. **TSL 版本化（草稿 / 发布）（P1）**
   - `iot_products` 增加 `version` 与 `publish_status`（`DRAFT` / `PUBLISHED`），避免直接改动影响存量设备规则。
3. **独立告警规则引擎（P1）**
   - 新增 `iot_alarm_rules`、`iot_alarm_events` 表（阈值、持续次数、静默窗口、状态机：触发→确认→关闭）。
   - 告警触发后通过 **NATS JetStream** 解耦推送，并可联动 `iam-service` 工作流自动派单。
4. **插件子进程隔离运行 & 插件实例管理（P2）**
   - 将上传的插件 `driver.py` 放到独立受限 worker 进程执行，完善前端 `iot_plugin_instances` CRUD 界面（复用 Formily 根据 `config_schema` 动态渲染配置表单）。
5. **时序存储演进（P2）**
   - 当 `iot_telemetry` 增长至千万级时，先启用 PostgreSQL 16 按月 Range 分区，后续平滑切换 TimescaleDB 或 TDengine。

---

## 5. 开发与协作强制约定

- **Shell 环境**：Windows PowerShell 5.1（使用 `;` 分隔命令，不要使用 `&&`）。
- **命名规范**：统一使用 `tian` 前缀（如 `tian-auth-sdk`、`.tian-required`、`--tian-*`），保持平台通用性，不要重新引入业务耦合词。
- **前端规范**：
  - 统一使用 `web/src/components/ui/Button.tsx` 与 `ModalDialog.tsx`（原生 `<dialog>.showModal()`）；
  - 必填项使用 `.tian-required` 红色 `*`；
  - `GlobalErrorBanner` 使用 Popover API（`popover="manual"`）保证提示永远在弹窗之上；
  - `apiClient.ts` 对 `FormData` 原样透传，不要强设 `Content-Type: application/json`。
- **代码提交规则**：每次修改并验证通过后直接 `git commit` 并推送至 `origin main`：
  ```powershell
  git -c http.proxy=http://127.0.0.1:7890 -c https.proxy=http://127.0.0.1:7890 push origin main
  ```
