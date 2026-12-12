# 06 · 与本仓库（GeekOzon ERP）的对接判断

> 目的：把"插件有的能力"映射到我们已经有的模块，明确**哪些是重复造轮子、哪些是真缺口**。
> 依据：`backend/erp/modules/*` 与 `frontend-vue/src/modules/*` 的实际目录（截至 2026-12-08）。

## 1. 模块映射

| 插件能力 | 我们已有的模块 | 现状判断 | 建议 |
|---|---|---|---|
| 1688/淘宝/PDD/Ozon 采集 | `selection`（选品）、`catalog`（商品库） | 有选品域，但**浏览器侧采集器缺失**（无 MAIN world 脚本） | 采集器做成独立扩展/脚本，产物写 `catalog` 草稿 |
| 精铺工作台（变体/图片/视频/提交） | `publish`、`media`、`ai` | 有发布与媒体域，工作台交互未对齐 | 以本调研 02 的字段表为需求清单补齐 |
| AI 标题/描述/类目/属性 | `ai`、`content_optimizer`、`category` | **基本覆盖**（内容优化 + 类目） | 只补"Ozon 类目属性 schema 缓存"与"中文类目 RAG" |
| AI 图片（换背景/换脸/场景/翻译/白底/消除） | `media` + `ai` | 媒体域有上传/处理，能力项不全 | 走第三方（易可图/百炼），不要自研模型 |
| AI 视频（翻译/图生视频） | `media` | 缺口最大 | 先做"视频翻译"（需求最硬），图生视频后置 |
| 定价/利润计算 | `pricing` | 有定价域 | 补"定价模板 CRUD + 个人模板(100) + 税费/广告/尾程三口径" |
| 定时上架/批量改价 | `publish`、`online_products` | 有在线商品与发布 | 定时任务用**持久化 job**，插件只提交 |
| 店铺与 Cookie 矩阵 | `store` | 有店铺域 | 补 `cookie 快照 + 快登 + 巡检状态`三张表 |
| 订单/发货/客服 | `orders` | 已有 | 插件不做，保持后端 |
| 透视眼看板 | `dashboard` | 我们有自有看板 | **不复刻**（绕过付费墙，风险最高） |
| 模板（产品/定价/防跟卖/改图/话术） | `template` | 有统一模板域 | 五类模板收敛到一张 `template` 表 + `type` 区分 |

## 2. 真正的缺口（按优先级）

1. **浏览器侧采集层**：没有任何 MAIN world 脚本，无法读 1688/Ozon 的 `__INIT_DATA`。这是一切的上游。
2. **Ozon 卖家会话管理**：`store` 有店铺，但没有"Cookie 快照 / 一键切换 / 失效巡检"。
3. **视频处理链路**：`media` 只有图片能力；视频翻译需要 ffmpeg + 任务编排。
4. **类目属性 schema**：Ozon 类目属性是发布必填项，需要缓存 + 中文映射。
5. **发布任务的幂等与断点**：现有 `publish` 是否支持"草稿心跳 + 重连 + 去重"需核对（插件用 `AI_AUTO_SELECT_DRAFT_*` + `LISTED_*` 两层）。

## 3. 最小兼容接口清单（若要让"插件"直连我们的 ERP）

插件的请求都走 `PROXY_FETCH` + `baseUrl`，只要实现下列端点即可被复用（路径可改，字段建议对齐）：

```
POST /pluginLogin                     -> { token, user }
GET  /getInfo                         -> { user, roles, memberLevel }
GET  /system/ozonIndex/memberInfo     -> { level, expireAt }
GET  /system/usage/packageUsage       -> { packageType, used, total }
GET  /system/sku/shops                -> [{ id, name, clientId }]
PUT  /system/ozonShop/cookie          -> { ok }
GET  /system/ozonQuickLogin/user/list -> [{ id, name }]
GET  /system/ozonQuickLogin/{id}      -> { cookies: [...] }
POST /system/goods/plugin/aiCreateV2  -> { taskId } | { offerId }
POST /system/scheduleListing/create   -> { taskId }
GET  /system/ozonCategoryAttrJson/getOne?categoryId= -> { attributes: [...] }
POST /oss/product/upload              -> { url }
GET  /system/html/get-image?imageUrl= -> image/*（防盗链代理）
```

> 不建议 1:1 复制路径：我们应把"插件协议"当**适配层**（adapter），内部仍走 `backend/erp/modules/*` 的领域服务。

## 4. 字段映射建议（商品）

| 插件字段 | 我们的落点 | 备注 |
|---|---|---|
| `offerId` | `online_products.offer_id` | 与 `shop_id` 组成唯一键（幂等） |
| `sku` | `catalog.variant.sku` | Ozon SKU 为数字串 |
| `price` / `oldPrice` | `pricing.price` / `list_price` | 分为单位存储，避免浮点 |
| `stock` | `catalog.variant.stock` | |
| `weight/length/width/height` | `catalog.variant.package` | 单位统一 g / mm |
| `attributes[]` | `publish.attribute_values` | 需存 `attribute_id + values[]` 原始结构 |
| `images[]` | `media.asset` | 存 OSS key，不存外链 |
| `descriptionJson` | `content_optimizer.rich_text` | 用插件的 `{version:"0.3", widgets}` 结构做中间层 |
| `categoryId` | `category.ozon_category_id` | 需带类目树版本号 |

## 5. 不要做的事

- **不要**做"动态插件系统/万能执行器"来兼容它的所有脚本——与仓库架构基准冲突；
- **不要**把 Cookie 明文存前端或日志；
- **不要**复刻"透视眼"；
- **不要**让插件直连数据库或绕过 `publish` 的领域校验。

## 6. 若只做一件事

> 先做**采集器 + 草稿箱**：把 1688/Ozon 商品变成结构化草稿（含图片、SKU、属性），
> 复用现有 `selection/catalog/publish`，先跑通"采集 → 编辑 → 发布"一条线，
> 再逐步补 AI 图片/视频与定价模板。这样投入最小、验证最快。
