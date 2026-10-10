# 能力层（Capabilities）

可插拔技能的注册中心。业务模块（`listing` / `publish` 等）通过 **Capability Port**
调用能力，不直接依赖具体 provider，因此卖家精灵、生图、文案可以各自独立替换、
独立升级、独立健康探测。

## 与 modules/ 的区别

| | `modules/` | `capabilities/` |
| --- | --- | --- |
| 面向 | 业务流程 | 能做什么 |
| 持有 | 自己的表、状态机、API | 外部 API / 模型 / MCP 调用 |
| 例子 | `listing`、`selection`、`publish` | 卖家精灵、生图、文案 |

能力层**不建表**：产物由调用它的业务模块落库（如 `listing_images` / `listing_contents`）。

## 已注册能力

| key | 名称 | 通道 | 复用实现 |
| --- | --- | --- | --- |
| `sellersprite` | 卖家精灵竞品情报 | API / MCP / CSV | `capabilities/sellersprite/client.py` |
| `image_generation` | AI 生图 / 重绘 | API / Worker | `modules/media/ai_image.py` + `image_engine.py` |
| `copy_generation` | 文案（标题/五点/长描述/关键词） | API / Worker | `shared/ai_service.py` |

## 设计约束

1. **不做动态插件系统**：能力在 `bootstrap.py` 里显式白名单注册，可审计。
2. **健康状态必须真实探测**：`probe()` 要么做一次轻量真实调用，要么检查配置完整性；
   禁止写静态 `running`。四态取值：`ready / degraded / unconfigured / unavailable`。
3. **凭据不进前端、不进日志**：只有 `load_config(with_secrets=True)` 能拿到明文，
   对外一律掩码（`ab12****cd34`）。
4. **错误分类统一**：所有失败抛 `CapabilityError(message, kind=..., retryable=...)`，
   上层据此决定是否重试。

## 新增一个能力

```python
# capabilities/my_skill/port.py
from ..contracts import CapabilityDescriptor, CapabilityHealth

class MySkillPort:
    descriptor = CapabilityDescriptor(
        key="my_skill", name="我的技能", category="外部数据源", version="1.0.0",
        description="...", channels=("API",),
        inputs=("...",), outputs=("...",),
    )

    def probe(self) -> CapabilityHealth:
        return CapabilityHealth(state="ready", detail="...")
```

然后在 `bootstrap.py` 的 `BUILTIN_PORTS` 里加一行即可，无需改路由或前端。

## 卖家精灵配置

配置文件：`backend/data/sellersprite.json`（API Key 加密存储）。

- 通道选择：`channel` = `api` / `mcp` / `csv`
- `api`：`base_url` + `api_key`
- `mcp`：`transport` = `stdio`（`command` + `args`）或 `http`（`url`）
- `csv`：把竞品 CSV 放进 `backend/data/sellersprite/`，列名含 `asin`；
  关键词 CSV 额外含 `keyword / search_volume / competition / conversion`

**注意**：REST 与 MCP 的**具体接口路径 / 工具名**按官方文档调整，集中在两点：
`sellersprite/client.py` 的 `_request` 与各 `fetch_*` 方法。Key 与文档到位后只改这一个文件。

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/system/capabilities/detail` | 只返回能力层（元数据 + 真实健康） |
| POST | `/api/system/capabilities/probe` | 强制重新探测 |
| GET | `/api/system/skills/sellersprite/config` | 读配置（Key 掩码） |
| PUT | `/api/system/skills/sellersprite/config` | 写配置（Key 传掩码/空串=不修改） |
| POST | `/api/system/skills/sellersprite/config/clear-key` | 清空 Key |

旧的 `/api/system/capabilities` 保持兼容，新增 `capabilities` 与 `capability_summary` 字段。
