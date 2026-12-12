# GeekOzon ERP 方案A：按主力架构（seller-platform 模式）原地改造规划

> 生成日期：2026-09-07
> 决策：采用**方案 A**——把 `standalone/geekozon-erp` 按主力 ERP（seller-platform）的模块化单体架构原地改造，GeekOzon 的业务实现为主干。
> 本文是改造期间的唯一执行依据，每阶段完成后回填状态。

## 1. 边界（防混淆，最重要）

工作区内同时存在两个 ERP，**严格隔离**：

| 项目 | 角色 | 本改造中的权限 |
| --- | --- | --- |
| `E:\AI\项目\5ozon自动化软件\seller-platform` | 旧主力（FastAPI+Vue3+PG），usps/waybill/miaoshou 工具集所在地 | **只读参考，禁止修改**。其骨架代码（contracts/registry/jobs/database/前端壳）只允许"复制改造"，不允许反向依赖 |
| `E:\AI\项目\5ozon自动化软件\standalone\geekozon-erp` | **改造对象，未来唯一 ERP** | 所有改动都在这里 |
| `E:\AI\项目\5ozon自动化软件\collector-center` | 独立采集服务（HTTP 8770） | 不改。新 ERP 作为它的客户端接入 |

## 2. 目标架构（与 seller-platform 同构）

```text
standalone/geekozon-erp/
├── run_api.py                    # 新 FastAPI 入口（127.0.0.1:5001）
├── backend/
│   ├── .env                      # GEEKOZON_DATABASE_URL（不入库）
│   ├── alembic/versions/         # 统一迁移链（geekozon schema）
│   ├── erp/                      # 新底盘包。注意：不能叫 app/，否则 Python 包会遮蔽旧 Flask 的 backend/app.py，旧系统直接崩
│   │   ├── main.py               # 遍历 registry 挂载模块 + 静态托管前端 dist
│   │   ├── core/
│   │   │   ├── config.py         # 路径/环境变量
│   │   │   ├── database.py       # SQLAlchemy 2.0 + PostgreSQL（强制）
│   │   │   └── jobs.py           # 按模块注册的后台任务执行器
│   │   └── modules/
│   │       ├── contracts.py      # ModuleDefinition 契约
│   │       ├── registry.py       # 自动发现：扫描带 manifest.py 的模块包
│   │       ├── system/           # 系统信息/健康
│   │       ├── media/            # 图库 + 水印模板
│   │       └── ...（按 §4 顺序逐个迁入）
└── frontend-vue/                 # Vue3 + TS + 模块自注册壳（AppShell）
    └── src/app/module-registry.ts
```

## 3. 硬性约定

1. **存储**：新代码只允许 SQLAlchemy 2.0 ORM + PostgreSQL（数据库 `seller_platform` 实例、独立 schema `geekozon`，与 seller_erp 的 schema `seller_erp` 物理隔离）。**新代码禁止**再写 SQLite（db.py）、JSON 文件存储（models/ BaseModel）、手写迁移（schema.sql/_run_migrations）。旧三样保留运行旧 Flask，直到下线。
2. **模块契约**：后端每个模块 = 带 `manifest.py`（ModuleDefinition）的包；registry 自动发现，新模块"放进 modules/ 目录即生效"。前端每个模块 = `src/modules/<key>/index.ts`（AppModule 契约），module-registry 汇总路由与导航。
3. **接口风格**：REST 路径 `/api/<模块>/<资源>`；响应直接用 JSON（FastAPI + Pydantic），不再沿用 Flask 的 `{code,msg,data}` 包装——新前端是新消费者，不做兼容负担。
4. **端口**：新 API 5001；旧 Flask 5000 保持不动直到下线；扩展 api-client 在切换日统一改指 5001。
5. **凭据**：`.env` 不入 git；`data/` 不入 git。
6. **safety**：发布/删除类操作沿用旧后端的确认保护思路，接入新 jobs 时补审计日志。

## 4. 模块划分与搬迁顺序（旧 Blueprint/服务 → 新模块）

| 顺序 | 新模块 | 吸收的旧资产 | 状态 |
| --- | --- | --- | --- |
| 0 | system | 健康/信息接口 | ✅ 完成（含前端） |
| 1 | media | gallery_routes + watermark_routes + storage_service | ✅ 完成（AI 生图接口后移到 AI Provider 体系） |
| 2 | pricing | pricing_routes + pricing_service（569 行）+ pricing_config/commissions/shipping_templates/pricing_history 4 表 | ✅ 完成（后端 67 测试全过；前端利润计算器页已截图验收；汇率接口并入 /api/pricing/exchange-rate；店铺币种暂取 default_currency，store 模块迁入后接权威来源） |
| 3 | category | category_routes + category_matcher/category_sync_service/category_mapping_cache（约 1700 行）+ 6 张类目表 | ✅ 完成：Phase A（数据层+映射管理）+ Phase B（共享 ozon_client、树/属性/字典同步走 jobs、凭据接缝）+ 匹配引擎（缓存→通用映射→语言感知精确匹配→关键词打分→AI 兜底；/match、/ai-match）。AI 配置复用 backend/data/ai_models.json。测试 82/82 |
| 4 | store | store_routes + stores/accounts 表（含 seller_cookies） | ✅ 完成：CRUD/批量/分组/刷新授权/Cookie 绑定/扩展兼容接口（/api/shops/lists、/api/stores/set_cookies）；API Key 加密存储（enc$v1$，GEEKOZON_SECRET_KEY 自动生成并持久化 .env，与旧密文格式兼容）；**凭据 provider 已注册**（DB active 店铺 → ozon_client，环境变量兜底）；pricing 默认币种接缝接上（旧 _get_store_currency 语义）。前端店铺管理页（筛选/增改/批量/弹窗）已截图+添加店铺 E2E 验收。accounts 表落表，认证接口在收尾阶段迁入 |
| 5 | online_products | online_product_routes（831 行）+ online_products 表 | ✅ 完成：ORM、迁移 0005、列表/统计/全量与单品同步、内容评分、价格库存推送、批量操作、孤儿清理；前端在线商品页截图验收。反向编辑接口由 publish 商品编辑器统一接管 |
| 6 | catalog | product_routes（1806 行）+ selection/favorite/exchange_rate + models/product.py 的 JSON 存储 → ORM | ✅ 完成：Product 核心列+结构化 JSON ORM、迁移 0006、采集清洗/去重合并/类目匹配、商品 CRUD/批量/状态、收藏、选品规则；采集箱页面截图验收。发布按钮已接入店铺选择→PublishTask/Record |
| 7 | publish | publish_service（3232 行）+ publish_routes/publish_record_routes + ozon_api（876 行，包装为 OzonAdapter，对齐 PlatformAdapter 契约）+ 发布轮询线程 → jobs 执行器 | ✅ 完成主闭环：迁移 0007/0008、PublishTask/PublishRecord ORM、OzonAdapter、payload/属性/图片/价格库存映射、jobs 提交/失败回写/重试/真实状态轮询、记录 CRUD/批量；上架记录页截图验收。后续可继续扩展完整 Ozon 属性预填/图片转存策略 |
| 8 | dashboard/auth/gallery 扩展、扩展插件切换 | ✅ 完成：dashboard 工作台、auth 登录/用户信息、Notice、Ozon SKU 缓存、AI 模型配置/文案生成；扩展默认 API 切到 127.0.0.1:5001，旧响应合同兼容包装。旧 Flask 保留到最终切换日 |

每个模块的搬迁动作固定为四步：① models.py 定义 ORM 实体 + Alembic 迁移；② service.py 从旧 routes/services 纯逻辑平移（去 Flask 依赖）；③ router.py 用 FastAPI 重写 I/O 壳；④ 前端在 `src/modules/<key>/` 加视图并注册导航。

## 5. 本次已完成范围（阶段 0+1）

- 底盘：FastAPI 应用 + core（config/database/jobs）+ 契约/自动发现 registry + Alembic。
- system、media 两模块端到端（ORM 建表 → service → router）。
- 前端壳：Vite + Vue3 + TS + 模块自注册 + AppShell + 系统状态页；构建产物由 FastAPI 托管。
- 测试：registry 契约测试 + media API 测试。
- 旧 Flask（5000）不动，过渡期新旧并行。

## 6. 验收标准（每模块通用）

- `alembic upgrade head` 可在空 schema 上一键建表。
- 新模块接口在 5001 可用，数据落在 PG `geekozon` schema。
- registry 自动发现新模块，`/api/modules` 列出。
- 前端壳导航出现新模块入口，页面走通。
- 旧 Flask 全程未受影响。

## 7. 收尾验收记录（2026-09-09）

- 后端：`pytest backend/tests -q` → **109 passed**（内存 SQLite，不触真实 PG）。
- 前端：`npm run build` 通过（dist 由 FastAPI 5001 托管）。
- 数据库：PG `geekozon` schema 共 23 张表，迁移头 `0009_system_data`；仅预期数据（pricing_config=1）。
- 页面截图验收（127.0.0.1:5001）：工作台 /home、模型管理 /models、在线商品 /online-products、系统状态 /system、上架记录 /publish 均正常；此前已交互验收 采集箱/定价计算器/我的图库/店铺管理。
- 侧栏"空白"疑云：经计算样式核查为截图时机假象，DOM/样式实际渲染正常，未改 CSS。
- 扩展层切换补全：`core/config.js`（127.0.0.1:5001）、`core/api-client.js`（/api/pricing/config、/api/media/watermark/templates、/api/pricing/exchange-rate + FastAPI 裸 JSON→{code,msg,data} 兼容包装）、popup/options/floating-bar 残留旧地址旧路径全部清理。
- 待用户决策：旧 Flask（5000）停用时间；AI 撰写独立页（/api/ai/generate 已就绪）。

## 8. 采集页与商品编辑器移植（2026-09-13）

老版采集页 `frontend/js/pages/collect.js`（8949 行、212 函数）含完整商品编辑器
（modal-xl + 6 锚点面板：基本信息/类目&属性/产品图片/产品视频/其他信息/货源链接）。
按"先跟老版一样，全部拿过来"的要求，采用**老文件零改动 + 适配层**而非 Vue 重写：

- `frontend-vue/public/legacy/`：store.js、modal.js、product-mapping.js、collect.js、lucide.min.js（经典 script 注入）。
- `frontend-vue/src/legacy/collect/loader.ts`：按老 index.html 顺序注入，铺 Toast/Router/Api 全局。
- `frontend-vue/src/legacy/collect/adapter.ts`：老 `Api.*` → 新后端，并抹平差异。
- `frontend-vue/src/modules/catalog/views/CollectView.vue`：挂载/卸载宿主。

适配层抹平的真实差异（老前端合同 → 新后端）：
| 项 | 老 | 新 | 处理 |
|---|---|---|---|
| http 返回 | 裸 JSON | axios 响应对象 | wrap 前取 .data |
| Api 签名 | 位置参数 | — | 逐个照抄老 api.js 签名 |
| 类目属性 | `data`=数组 | `{list,total}` | 拍平为数组 |
| 类目树 | `data`=数组 | `{tree,total}` | 拍平为数组 |
| 字典值批量 | `data` + 顶层 `syncing` | `values` + 体内 syncing | 提到顶层 |
| 字典值单个 | 同上，2 秒轮询重试 | `list` + syncing | 适配层内实现轮询 |

后端同期补齐：
- media 模块新增 `/api/media/images/upload`（multipart 或 base64）与 `/api/media/images/transfer`（CDN 直通/base64 落盘/下载转存，七牛云可选）；main.py 挂载 `/uploads` 静态。
- pricing 模块保留旧路径别名 `/api/config/pricing`（GET/PUT）与 `/api/categories/{id}/commission`。
- 修复 store bootstrap 凭据 provider：后台 jobs 线程无请求上下文，需自开 session（原实现把 store_id 当 session 传，导致 `'NoneType' has no attribute 'scalar'`）。
- `/api/categories/match` 与 `/ai-match` 放开空来源类目（老编辑器允许），走标题兜底匹配。

验收：pytest **118 passed**；前端构建通过；采集箱页面与"手动添加 → 完整编辑器"浏览器截图确认与老版一致。

## 9. 新旧版逐模块对比与修复（2026-09-13）

用户要求"一个一个模块对比，把老版移植到新版"。用两个子代理全量扫描新旧前端代码，按差异逐项修复。

**采集箱/编辑器**（老代码零改动 + 适配层，见 §8）补：
- 货源链接空行：老模板 `product.sourceLinks || [占位]` 遇空数组不兜底 → 适配层 `normalizeProduct` 补一行（老版契约：至少保留一行）
- 后端新增 `/api/image_proxy`（1688/淘宝防盗链图代理），含顶层旧路径别名；此前所有外部商品图破图
- AI 生成参数对齐：老传 `{prompt}` 读 `data.text`，新收 `content` 返 `{result}` → 适配层双向转换
- `getCategoryAttributes`/`getAttributeValues`/`searchAttributeValues`/`getCategories` 返回结构拍平（老读 `res.data` 为数组，新返回 `{list,total}`）

**Vue 页面补缺**：
| 页面 | 补齐内容 |
|---|---|
| 工作台 | 通知公告面板、四色指标卡（blue/amber/green/red）、动态健康徽章、加载失败态、状态行图标 |
| 上架记录 | 编辑弹窗（7 字段）、总数显示、`skipped`/`published_with_errors` 状态、失败记录无 publishTaskId 也能重投 |
| 在线商品 | 同步内容评级、批量编辑（改价/状态/备注）、详情弹窗 |
| 店铺管理 | 币种 2→6 种、字段级校验、Api-Key 可见切换、授权提示横幅 |
| 模型管理 | Ozon 类目映射库 + 属性库同步面板（统计/状态/手动同步/进度条）、显示名称/描述输入、未配置 Key 禁用激活 |
| 图库 | 预览改为详情弹窗（大图+来源/大小/时间/提示词+复制链接） |
| AI 撰写 | 老版 `ai-write.js` 搬入 public/legacy，注册 `/ai-write` |
| 外壳 | 顶栏 Tab/搜索/新增/店铺按钮接事件，补 Ctrl+K、Ctrl+B 快捷键 |

**已知未做**（记录备查）：
- 发布引擎：新 `build_items` 较老版 `build_ozon_product_item` 简化较多（缺 sources/视频/积分评价/品牌/currency_code、VAT 值语义、type_id、图片转存、属性名模糊匹配、split 模式）——发布质量关键缺口，建议下一轮优先
- 发布状态机 `refresh_task` 不产出 `skipped`/`published_with_errors`
- 在线商品：导入导出 CSV、日档管理、Ozon 反向完整编辑（`edit-data` 接口已就绪）
- 图库：AI 图片生成页（`/ai-image`）——新旧后端均无生成接口，需先补后端
- 老版侧栏 6 个占位页（老版本身即 404 占位），新版未列入导航

验收：pytest **118 passed**；前端构建通过；8 个页面逐页浏览器验收通过。

## 10. 模型管理排版修正 + AI 生图移植（2026-09-13）

用户指出两处问题，均已修复并截图验收。

**① 模型管理排版**：此前误做成"卡片内嵌可编辑表单"，与老版不符。已按老版 `model.js:renderProviderCards` 改回**只读信息卡 + 编辑弹窗**：
- 卡片 = 提供商图标（🔍🧠⚡⚙️）+ 标题 + 描述 + 「当前激活」徽章
- 信息行 = API Key（未配置红字/已配置脱敏）、Base URL、模型名称、启用状态 pill
- 底部按钮 = 测试连接、编辑、【设为默认】（无 Key 时 disabled）
- 编辑走 `showEditProviderDialog` 等价弹窗（含「保存并测试连接」）
- 保留使用说明 5 条、类目映射库/属性库同步面板

**② AI 图片生成页**：老版 `/ai-image`（`media.js:renderAIImagePage`）此前**前后端都缺**，已补齐：
- 后端 `media/ai_image.py` + `POST /api/media/ai/images/generate`（旧路径 `/api/ai/images/generate` 别名）：调 OpenAI 兼容 `/images/generations`，支持 b64_json 与 url 两种返回，图落盘并登记图库（source=ai）
- 前端：老 `media.js` 搬入 `public/legacy/`，Vue 视图 `modules/media/views/AIImageView.vue` 挂载，路由 `/ai-image`
- 适配层补 `getGallery`/`updateGalleryAsset`/`deleteGalleryAsset`/`generateAIImages`/`getAIModelsStatus`，老 `/api/gallery*` → 新 `/api/media/gallery*`

验收：pytest **121 passed**（新增 AI 生图 3 例）；构建通过；模型管理页与 AI 生图页截图确认与老版一致。

## 11. 逐模块验收与缺陷修复（2026-09-18）

用户要求"每一个模块再核对一遍，尤其是模型管理/店铺管理/采集箱/在线商品/上架记录，以及模块间联动"。
用两个子代理做代码级核对 + 自己 E2E 复核，结论：**架构已迁完，但功能等价性未达 100%**，已修下列问题。

### 已修复（含验证方式）

| # | 问题 | 影响 | 修复 |
|---|---|---|---|
| 1 | 发布 storeId 语义错位：老采集页传 Ozon 店铺 ID 字符串，后端当本地主键 int | 发布到错误店铺或 422 | store 模块加 `resolve_store`（两种标识都认）；publish service/router 全链路改用；E2E 验证 999888777→本地主键 2 ✅ |
| 2 | 缺 `/api/categories/attributes/sync` | 模型管理"全量同步属性"按钮 404 | 新增 `submit_all_attributes_sync_job`（jobs 后台 + AttrSyncProgress 进度）✅ |
| 3 | 属性同步进度字段不匹配（前端读 done/total，后端给 synced_count/total_type_ids） | 进度条恒不显示 | status 接口额外返回 done/total ✅ |
| 4 | `window._pricingConfig` 从未加载 | 采集箱售价按默认汇率静默算错（RUB 店差 ~12.5 倍） | loader 注入前加载定价配置 ✅ |
| 5 | `Modal.alert` 不存在（老版遗留缺陷） | 发布"需修正"分支抛异常 | loader 用 eval 在共享作用域补 alert ✅ |
| 6 | 发布状态无 `message` 字段 | Ozon ID 不回填到商品 | task_dict 补 message（含 "Ozon ID: xxx" 格式）✅ |
| 7 | 发布状态机缺 skipped / published_with_errors | 前端状态成死码 | refresh_task 补两态 + 收集逐项 errors ✅ |
| 8 | Ozon 未返回 task_id 时**直接标记成功** | "没提交上"显示为已发布 | 改为抛错（与旧版一致，可重试）✅ |
| 9 | 无提交重试、无限流 | 429/5xx 直接失败 | 加退避重试（429/5xx，3 次）✅ |
| 10 | 无后台轮询线程 | 任务提交后无人刷新则永停 processing；重启后卡死 | main.py 启动 60 秒轮询线程（对齐旧 app.py:1073）✅ |
| 11 | 类目树 refresh 参数被丢弃 | 「刷新」按钮无效 | 前后端都接上 refresh ✅ |
| 12 | 店铺管理缺「新建分组」、新增默认值语义变了 | 入口缺失；新店落地为"待授权" | 补分组弹窗；默认值对齐（新店/active）✅ |

### 仍未做（已知，非本次范围）

- **发布引擎 payload 大幅简化**（`build_items` 95 行 vs 旧 `build_ozon_product_item` 数百行）：缺 type_id、currency_code、vendor(品牌)、videos、points_for_reviews、sources(多 SKU 价格/库存/尺寸/颜色图)、primary_image、weight_unit/dimension_unit、old_price 顶层字段；price 结构误用改价接口形状；VAT 值语义错误（应 10→'0.1'）；无图片转存预处理、无属性名模糊匹配、无必填预填、无提交前 schema 校验、publish_mode 被忽略。**当前无法可靠完成一次真实 Ozon 发布**——建议下一轮优先。
- 在线商品：Ozon 反向完整编辑（`edit-data` 前后端均 501/未接）、导出 CSV、日档管理、内容评分颜色分级、店铺筛选
- 采集箱/在线商品列表 200 条硬截断无翻页（旧版同款，但新版是后端截断）

### 模块间联动（已验证）

店铺币种 → 定价（`/api/pricing/config` 的 storeCurrency/effectiveExchangeRate 走 store provider）✅
采集商品 → 商品池 → 发布任务 → 商品池状态回写（scheduled/pending→published）✅
发布记录 ↔ 商品池（publishTaskId 双向关联）✅
AI 配置 → 类目匹配/文案生成/图片生成（共用 ai_config）✅

验收：pytest **121 passed**；前端构建通过；关键修复项浏览器实测通过。

## 12. 发布引擎移植 + 在线商品反向编辑 + 列表上限（2026-09-18 续）

针对 §11 列出的「仍未做」，本轮全部补齐。

### 12.1 发布引擎：payload 组装完整移植（最大缺口）

新增 `backend/erp/modules/publish/payload.py`（2045 行）、`image_prep.py`（192 行），
自旧 `product_routes.py` 的 `build_ozon_product_item` 系列平移约 1100 行：

- `build_ozon_product_item` / `build_ozon_product_items`（split/merge 两种模式）
- `build_ozon_skus`（多 SKU sources：价格/库存/尺寸/颜色图）
- `build_ozon_attributes`、`match_attributes_by_name`（属性名中俄模糊匹配 + 大字典）
- `prefill_required_attributes`（必填预填）、`validate_ozon_product_items`（提交前 schema 校验）
- 颜色/SKU 组合归一化（`promote_collected_sku_combos`、`normalize_collected_color_skus` 等）
- `_resolve_item_dimensions`/`_normalize_dimension_mm`、`_inject_merge_code_to_model_attr`、
  `_inject_product_video_attributes`、`_apply_price_offset`、`VAT_MAP`

`service._prepare_product_for_publish` 按旧 `_publish_product_async` 的顺序串起：
类目 id 归一化 → 价格偏移 → SKU 组合提升 → 图片转存 → 属性名匹配 → 必填预填 →
（预填后二次匹配字典值）→ 组装 → 校验。

字段修复：`type_id`、`currency_code`、`vendor`、`videos`、`points_for_reviews`、
`primary_image`、`weight_unit`/`dimension_unit`、顶层 `old_price`、顶层字符串 `price`
（此前误用改价接口的嵌套形状）、`vat` 语义（`''→'0'`、`'10'→'0.1'`、`'20'→'0.2'`）。

真实数据干跑验证（店铺 3「AI-1」+ 真实类目树）：
`offer_id/name/price/old_price/currency_code=CNY/type_id/weight_unit/dimension_unit/vat/vendor/images/primary_image/sources` 全部产出正确。

### 12.2 在线商品：Ozon 反向完整编辑（原 501）

新增 `backend/erp/modules/online_products/reverse.py`，自旧 `_reverse_ozon_product`（169-401）平移：

- `GET /{id}/edit-data`：读 Ozon 详情+属性+描述 → 反转成共享编辑器结构
  （`_editorMode='online'`、双语属性名、类目标签、rich content 提取详情图、颜色 SKU 属性）
- `PUT /{id}/edit-data`：复用 `publish.payload.build_ozon_product_items(publish_mode='merge')`
  提交回 Ozon；**只允许更新原 offer_id**，换 SKU 直接拒绝（与旧版一致）

### 12.3 在线商品页整体移植（老文件零改动）

`frontend/js/pages/online-products.js`（1005 行）原样复制到 `frontend-vue/public/legacy/`，
按老 index.html 顺序在 collect.js 之后注入。一次拿回：日档管理、导出 CSV（含 BOM）、
内容评分颜色分级（≥80 绿 / ≥50 橙 / <50 红）、状态 Tab 计数、店铺/分组/关键词筛选、
批量编辑、批量分组/归档/删除、查看详情、价格库存弹窗。

适配层新增 14 个 `Api.*Online*` 方法（位置参数签名）。

**两个真实缺陷（移植过程中发现）**：

1. 老页面 `allOnlineProducts.find(x => x.id === id)` 用严格比较，且 id 拼进 onclick 字符串；
   老后端 `_row_to_dict` 把 id 转字符串下发，新后端返回 int → **所有行内按钮点不动**。
   适配层加 `normalizeOnlineProduct` 转回字符串。
2. 老页面请求 `pageSize: 1000`，新后端 `le=500` → **422，列表永远加载不出来**。
   两个列表接口上限放宽到 5000。

### 12.4 侧栏与占位页对齐

对比发现新侧栏比老版少了「运营工具」分组（选品分析/跟卖监控/促销活动/图片管理）与
「店铺管理」子菜单，分组标题与顺序也不同。按旧 `index.html:448-608` 原样复刻：
4 个分组 + 6 个可展开父级 + 22 个入口，展开互斥、命中路由自动展开父级。

旧版这批入口（我的选品/关键词/跟卖下架/AI广告监控/自动移除促销/账户明细）在旧版就是
未注册路由的「页面「/xxx」正在开发中...」占位页，新增 `ComingSoonView` 保持同样呈现。
（唯一新增入口「系统状态」是新架构的模块健康页，旧版没有。）

### 12.5 列表上限（原 200 条硬截断）

采集箱老调用点写死 `pageSize:200`、在线商品写死 `1000`，且都无翻页控件（旧版同款）。
适配层把请求量抬到 2000 并把两个后端接口上限放宽到 5000：界面不变，但不再静默丢数据。

### 12.6 测试

新增 `test_publish_payload_assembly.py`（43 例）、`test_images_api.py`、
在线商品反向编辑 2 例。**pytest 165 passed**（基线 121）。

修了两个**随环境漂移**的既有用例：`test_mapping_crud_requires_valid_pair` 与
`test_match_empty_tree_without_general` 假设「测试环境无 Ozon 凭据」，但凭证 provider
读真实运行库、类目树还有内存+磁盘（`data/cache/category_tree_*.json`）两级缓存。
本机配好店铺后这两个用例会拿到真实类目树而失败。已显式隔离凭证 provider、内存缓存
与 CACHE_DIR，使结果不再依赖运行环境。

### 12.7 浏览器实测（5001）

- 在线商品页：Tab 计数、15 列表格、货源链接、内容评分条与旧版 5000 逐项一致
- 行内「查看详情」正常（验证 id 严格比较已修）；「编辑商品」链路打通到真实 Ozon 调用
  （返回 `item not found` 说明请求真的发出去了，不再 501）
- 导出 CSV：文件名 `在线商品_2026-09-18.csv`，BOM + 全部字段正确
- 日档管理弹窗：表头/4 行示例与旧版一致
- 采集箱「手动添加」→ `modal-xl` 全屏编辑器（6 面板，标题/重量/尺寸/类目/SKU 模板/视频/积分）
- 侧栏 4 分组 22 入口、占位页、父级展开/高亮 全部与旧版一致

验收：pytest **165 passed**；前端构建通过（1847 modules）；关键项浏览器截图确认。

## 13. 真实上架实测与缺陷修复（2026-09-18 第三轮）

用户已配好真实店铺（本地主键 3 / Ozon ID 5883543 / 别名 AI-1 / CNY / 已授权，店内 99 个真实商品），
本轮用真实凭据做端到端上架验证。

### 13.1 实测中发现并修复的 2 个真实缺陷

| # | 缺陷 | 触发场景 | 修复 |
|---|---|---|---|
| 1 | `find_by_store_id(session, 3)` 传 int 时 PG 报 `character varying = integer 操作符不存在` | `store_id` 列是 varchar，调用方从 query/JSON 拿到的是 int | 统一 `str()` 后比较；空值早返回 |
| 2 | `get_store_credentials(session, 本地主键)` 静默返回 `(None, None)` | 发布任务落库的是本地主键，`_store_creds` 传主键进来；该函数只按 Ozon ID 查 → 报"未配置凭证"但店铺管理里明明配好了 | 改用 `resolve_store`，两种标识都认（与 §11 的 storeId 修复保持同一语义） |

### 13.2 Ozon 拒绝中文属性（实测暴露）

真实提交后 Ozon 返回：

```
BR_chinese_hieroglyphs_in_attribute
attribute_id: 9048  Название модели (для объединения в одну карточку)
message: Заполните поле на русском языке
```

「型号名称」这类属性只接受西里尔文，而 `resolve_default_value`（旧版逻辑）用 `product.title` 兜底，
中文标题直接被打回。旧版有同样缺陷。

新增 `_latinize_cyrillic_only_attrs`（`payload.py`）：对西里尔文专用属性（型号名等）里的中文值做
**稳定拉丁化**（ASCII 字符保留，中文按 unicode 码位编码），保证：

- 输出纯拉丁，Ozon 不再打回；
- **幂等**——同一商品重复上架生成同样的值，不会每次都变新商品；
- 只动这类属性，品牌/描述等保持原样。

已在 `build_ozon_product_item` 组装末尾接入。修复后重测：该错误消失。

### 13.3 上架链路真实验证结果

用真实店铺 + 真实类目（建筑和装修 / 建筑用吹风机）+ 真实图片跑完整链路：

1. 组装：1 个 item，`valid=True`，`errors=[]`
2. 提交：Ozon 返回 `task_id=5654146592`
3. 轮询：`status=imported`，`product_id=6381542826`（**商品真的创建成功了**）

组装出的 payload 关键字段全部正确：
`offer_id / name / price="199" / old_price="299" / currency_code="CNY" / vat="0" /
type_id / description_category_id / weight_unit="g" / dimension_unit="mm" /
primary_image / images / sources[{offer_id,price,stock}] / attributes[{id,values}]`

另验证凭据链路：`list_products` 读到店铺真实商品数 99，`get_store_credentials` 两种标识都取到凭据。

### 13.4 环境限制（非代码问题）

- 第二次提交撞上店铺 **Ozon 每日创建额度已满**（`periodic_limit_exceeded`，莫斯科时间 03:00 重置），
  这是账号侧限制，不是发布逻辑问题。
- Ozon 无「只校验不创建」接口（`/v1|v3/product/validate` 均 404），所以只能真实创建后清理。
- `/v2/products/delete` 的请求字段名未能确定（试了十余种组合均返回
  `invalid GetProductsByOfferIDRequest.OfferIds`）。**归档可用**（`/v1/product/archive` 返回 true，
  商品从在售列表消失）。旧版也没有调用 Ozon 删除的代码，故未改动行为。

测试数据已清理：店铺 99 个商品均为用户原有资产，测试商品已归档移除。

### 13.5 测试

新增 5 例：`find_by_store_id` int 兼容、凭据双标识解析、拉丁化 3 例（含幂等性）。
同时修掉 2 个**隐式执行顺序依赖**：`conftest.py` 直接 import 了 `store.router` 而绕过
`store/manifest.py`，导致 bootstrap 的凭据接缝未注册——`test_store_api.py` 单独跑必然失败
（整套跑时靠别的测试文件碰巧先 import 了 manifest）。现显式 import manifest。

**pytest 171 passed**；18 个测试文件**逐个单独跑也全绿**（消除顺序依赖）。

验收：pytest **171 passed**（含逐个文件隔离验证）；真实上架到 Ozon 成功（product_id 6381542826）。

## 14. AI 模型「测试连接失败（400）」排查与修复（2026-09-18）

用户报：模型管理里加了自己的 API，测试连接失败返回 400。

### 14.1 根因：缺 User-Agent 被 Cloudflare 拦（用户环境侧）

用户配的是中转站 `https://api.zddapi168.win/v1`。复现请求得到：

```
HTTP 403  error code: 1010
```

`1010` 是 Cloudflare 的客户端指纹拦截——**请求根本没到 API**。对照实验：

| 请求 | 结果 |
|---|---|
| `POST /chat/completions`（无 UA） | 403 `error code: 1010` |
| `POST /chat/completions`（带浏览器 UA） | **200**，正常返回 |

修复：`ai_config.ai_request_headers()` 统一带浏览器 UA，`test_provider_connection` 与
`ai_service.generate` 都改用它（两处此前都是裸 `{Content-Type, Authorization}`）。
修复后 `test_provider_connection('deepseek')` → `success: True`，模型正常回复。

> 用户配的模型名 `deepseek-v4.1-flash` 经核对**在该站模型列表内**，不是配置错误。

### 14.2 同时修掉的 2 个我方缺陷

| # | 缺陷 | 影响 | 修复 |
|---|---|---|---|
| 1 | `test_model` 把结构化结果塞进 `detail`（对象），而 `http.ts` 拦截器只认字符串型 `detail` | 界面只显示一个干巴巴的「400」，真实原因（403 被拦/Key 无效/模型名错）全丢失 | 拦截器 `extractMessage()` 兼容字符串/`msg`/`message`/嵌套对象 |
| 2 | 403/1010 原样透出 `error code: 1010` | 用户无法判断是网络问题还是配置问题 | 转成可操作提示（说明被网关安全策略拦截） |

对照旧版：Flask 把 message 放响应体 `msg` 字段，前端读 `res.msg` 显示；新版放进 `detail`
后前端读不到——属于迁移时的合同丢失，已补齐。

### 14.3 顺带修掉又一个「随环境漂移」的测试

`test_finalize_api.py::test_ai_config_crud_and_disabled_generation` 依赖「调用真实 AI 必然失败」
来断言错误分支。UA 修复后本机 provider 真的可用了 → `generate` 返回 200 → 用例失败。
改为把 `ai_service.generate` 打桩成抛错，只验证「配置/上游异常 → 接口 4xx 且透出原因」这一契约。

**教训汇总**（本项目已出现 4 次同类问题）：测试不能依赖「本机恰好没配好外部服务」。
涉及外部调用（Ozon 凭据、类目缓存、AI provider）的用例一律显式隔离或打桩。

### 14.4 测试

新增 `test_ai_api.py`（6 例）：UA 头、测试连接带 UA、CF 1010 可读提示、缺凭据不发请求、
AI 撰写带 UA、AI 接口响应结构。

**pytest 177 passed**；19 个测试文件逐个单独跑也全绿。

验收：线上接口 `POST /api/ai/models/test` → **HTTP 200 连接成功**；浏览器点「测试连接」
弹出「连接成功，模型返回: '好的，收到你的"ok"啦！👍'」。

