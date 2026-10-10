# List 制作模块 — 规划与 1:1 复刻方案

> 日期：2026-10-08
> 目标项目：standalone/geekozon-erp（5001 主线）
> 状态：规划稿（本文件只描述方案，未实施代码改动）
> 触发需求：把「视频里的模块」做进 ERP，形成「勾选自选商品 → 自动生图 → 自动生成标题 → 产出一条 List」的流水线。

---

## 0. 结论速览（TL;DR）

1. 建议新增独立模块 listing（前端命名「List 制作」），不动现有模块的结构与数据边界；
   通过 service/API 复用 selection（智选资产）、catalog（采集箱/收藏）、media（图库/AI 生图/改图引擎）、
   ai（文本生成）、template（商品模板）、publish（上架发布）。
2. 「视频里的模块」在本地找到了三份可对齐的参考实现（无需从零猜逻辑）：
   - 卖家国度-Ozon AI（ozonAI上品助手 v2.2.8）：本地包内含完整 sourcemap，可还原出原始 TS/Vue 源码。
     已提取 41 个关键源文件到 external-research/ozonAI上品助手-v2.2.8-source。
   - 黑左采集器自己版本：含「丝滑上架」全链路（Edge 驱动 + MV3 扩展 + 本地 API + 上架记录）。
   - external-research/OZON-ERP-main：开源 Ozon ERP 参考。
   这三份能覆盖「前端 UI 结构 / AI 帮填步骤 / 图片处理 / 批量提交 / 上架记录」四块。
3. 视频文件本身当前不在工作区（已全盘搜索无果）。拿到视频/链接/截图后，用本机
   screenshot-to-code-local 技能抽帧复刻 UI；在拿到视频之前，流程与结构按参考实现对齐，先做后端骨架。
4. 实施拆 4 期：后端骨架 → 真实引擎+队列 → 前端 UI → 与 publish 串联+真店 dry-run。
   每期都有可执行验收命令与回滚包要求，保持既有 208 项测试与前端构建全绿。

---

## 1. 需求还原：目标流程

现有 ERP 已有「自选商品」概念（智选资产库的收藏 is_favorite，以及采集箱收藏
/api/products/favorites）。需求是在此基础上增加一个制作工作台：

1. 在智选资产库 / 采集箱勾选 N 个自选商品，点「引入 List 制作」；
2. 新模块对每条商品自动执行制作流水线（可配置开关与顺序）：
   - 取图：货源图 / 竞品原图 / 当前主图；
   - 生图 / 改图：AI 生图、AI 重绘、图片翻译、白底、水印、尺寸与比例规整；
   - 标题：AI 生成俄语 Ozon 标题（可带关键词与模板提示词）；
   - 可选：描述、类目属性、价格换算、货号；
3. 每条产出一张「List 卡片」：主图 + 标题 + 价格 + 店铺/模板 + 状态；
4. 人工复核（可跳过）后批量提交到 publish 模块上架；
5. 全过程可暂停、断点续跑、单条重试，结果留痕（任务/事件/版本）。

状态机（每条 List）：

    draft → queued → generating_images → images_ready
          → generating_title → ready → reviewing → approved
          → publishing → published / failed / rejected

---

## 2. 现状盘点（geekozon-erp / 5001）

### 2.1 已有可复用能力

| 模块 | 关键能力 | 复用方式 |
|---|---|---|
| selection | 智选资产、收藏 is_favorite、核验、转入采集箱 / 直接上架 (/api/selection/assets/to-catalog、/assets/publish) | 作为数据来源 + 状态回写 |
| catalog | 采集箱商品池、收藏 (/api/products/favorites)、字段完整 (images/videos/sku_list/variants) | 作为数据来源 |
| media | AI 生图 /api/media/ai/images/generate；改图引擎 image_engine.py（水印/边框/放大/像素扰动）；图库资产 | 生图与改图直接复用 |
| ai | /api/ai/generate 文本生成（title/keywords/description/translate）；模型配置 ai_config.py | 标题生成直接复用 |
| template | product_templates：ai_title_enabled、title_prompt、ai_image_enabled、image_prompt、image_input_source、watermark_template_id | 作为每个批次的制作策略 |
| publish | publish_tasks / publish_records、批量提交、重试、库存同步 | 作为下游发布通道 |
| core/jobs | JobStore（JSON 持久化，按模块线程池） | 首期复用；二期评估升级为 PG 持久任务 |

### 2.2 缺口（正是新模块要补的）

1. 没有「以单条 List 为中心」的制作流水线状态与事件表；
2. 生图/改图/标题是分散入口，没有按商品自动串联、没有队列与断点；
3. 生成结果没有版本化留痕（同一商品多轮 AI 迭代不可回溯）；
4. 没有批量制作工作台 UI（勾选 → 进度 → 复核 → 提交）。

---

## 3. 参考实现调研结果（1:1 复刻依据）

### 3.1 参考 A：卖家国度-Ozon AI（ozonAI上品助手 v2.2.8）★最贴近

- 本地位置：C:/Users/Administrator/Desktop/ozonAI上品助手/.../ozonAI上品助手V2.2.8
- 关键发现：index.ts.js.map 含完整 sourcesContent（287 个源文件），已还原 41 个与 AI 制作
  直接相关的原始 TS/Vue 源文件到：
  external-research/ozonAI上品助手-v2.2.8-source（MANIFEST.txt 为索引）。
- 可作为行为规范的核心文件：
  - src/content/components/AiAutoSelect/AiAutoSelectModal.vue（工作台主弹窗）
  - src/content/components/AiAutoSelect/AiAutoSelectResultModal.vue（结果卡片列表）
  - src/content/components/common/AiProcessStepBlock.vue（AI 步骤勾选块）
  - src/content/components/AiCollectModal.vue（采集弹窗）
  - src/content/utils/aiAutoSelect/*（runner、aiProcessing、draftStorage、productValidation 等）
  - src/content/utils/ozonAiFillAndSubmit.ts（帮填+提交，86KB）
  - src/content/utils/productSession/imageRepaint.ts、src/utils/imageProcessor.ts、imageOssUpload.ts
  - src/utils/aiApi.ts（类目检索、属性字典、积分额度接口）
- 可复刻的流程要素：
  - 「AI 帮填」步骤：图片翻译、AI 图片重绘、AI 改图、富内容、标题/属性/价格；
  - 两种模式：半自动 / 全自动；单条与批量队列；断点暂停（aiFillPause）与恢复；
  - 卡片状态：waiting_ai → ai_processing → ai_success → 待提交 → 已上架/失败；
  - 进度显示：AiProcessStepBlock + useAiLogStream + aiFillProgress。

### 3.2 参考 B：黑左采集器「丝滑上架」（Edge 方案）

- 本地位置：E:/AI/项目/11黑左采集器自己版本
- 构成：backend/local_api_server.py（47821 本地 API）、edge_listing_driver.py（Edge 常驻驱动）、
  plugin-ozon-listing（MV3 扩展：content.js/utils.js）、上架记录 listing_record_store.py。
- 可借鉴点：浏览器前台采集（绕过风控）、单窗口批量流转、悬浮进度面板、上架记录留档。
- 结论：本期不做浏览器方案；但「上架记录」「进度浮层」「扩展回传」形态可作为三期参考。

### 3.3 参考 C：开源项目（external-research）

| 项目 | 用途 | 结论 |
|---|---|---|
| OZON-ERP-main | 完整 Flask+Vue ERP，含采集/上架路由 | 参考模块切分与 API 设计 |
| a-ulianov/OzonAPI | Ozon 官方 API Python 封装（import/pictures/stocks） | 参考 payload 与限流实现 |
| Shawn220528/ozon-erp | NestJS 发布服务 | 参考任务状态机 |
| zhangjin1542/ozon-erp | Prisma+TS 简单实现 | 低优先，随手参考 |
| abi/screenshot-to-code | 截图/录屏 → Vue 原型 | 本期 UI 复刻主工具（本机已有技能） |

### 3.4 复刻保真度定义

- L1 视觉：布局、配色、间距、图标、文案与参考一致（截图对拍）；
- L2 交互：勾选、批量、进度、暂停/恢复、错误重试、抽屉编辑与参考一致（逐状态录制对拍）；
- L3 结果：同一输入商品产出字段结构与参考一致（图片数、标题语言、报价字段）。
说明：以参考实现为「行为规范」重写为 ERP 模块代码，不直接搬运第三方源码文件。

---

## 4. 后端设计

### 4.1 模块边界

- 新模块：backend/erp/modules/listing/
- 只通过 service/API 依赖：selection、catalog、media、ai、template、publish；
- 不跨模块直写对方表（沿用 docs/能力中枢与采集上架架构规划.md 的边界规则）。

### 4.2 新增文件清单

    backend/erp/modules/listing/__init__.py
    backend/erp/modules/listing/manifest.py        # key="listing", label="List 制作"
    backend/erp/modules/listing/models.py          # 4 张表（见 4.3）
    backend/erp/modules/listing/schemas.py         # Pydantic DTO
    backend/erp/modules/listing/router.py          # /api/listing/*
    backend/erp/modules/listing/service.py         # 批次/条目 CRUD 与状态机
    backend/erp/modules/listing/pipeline.py        # 流水线编排（图→标题→组装）
    backend/erp/modules/listing/adapters.py        # 调 media/ai/template/selection/publish 的能力端口
    backend/alembic/versions/0025_listing_module.py
    backend/tests/test_listing_api.py
    backend/tests/test_listing_pipeline.py

### 4.3 数据模型（Alembic 0025）

1. listing_batches：批次（来源、模板、店铺、选项快照、进度计数、状态）
2. listing_items：单条 List（关联 asset_id/product_id、标题、图片、价格、状态、错误、版本）
3. listing_item_images：图片版本（来源：货源/竞品/AI 生图/改图/水印；provider、prompt、顺序、选中标记）
4. listing_item_events：事件流水（步骤、开始/结束、耗时、错误、重试次数、操作人）
（可选 5：listing_profiles：命名提示词/步骤配置组合，替代直接引用 template 行）

要点：batch 与 item 分离；item 有幂等键 (batch_id, source_type, source_id)；
所有 AI 结果写版本表，不覆盖历史；状态变更全部落 events，便于复核与回滚。

### 4.4 API 契约（草案）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | /api/listing/batches | 由勾选商品创建批次（source: selection/catalog/manual，含模板与选项） |
| GET | /api/listing/batches | 批次列表（状态/来源/时间筛选） |
| GET | /api/listing/batches/{id} | 批次详情 + 条目分页 |
| POST | /api/listing/batches/{id}/run | 启动/继续流水线（支持 items 子集） |
| POST | /api/listing/batches/{id}/pause | 暂停（当前条目完成后停） |
| POST | /api/listing/items/{id}/retry | 单条重试（可指定步骤：images/title/assemble） |
| PUT | /api/listing/items/{id} | 人工编辑（标题、图片顺序、价格、店铺、模板） |
| POST | /api/listing/items/{id}/images/regenerate | 单条重生成图（可换 provider/prompt/输入图） |
| GET | /api/listing/items/{id}/events | 事件流水 |
| POST | /api/listing/batches/{id}/submit | 复核通过后批量提交 publish |
| GET | /api/listing/options | 模板、模型、店铺、素材来源等选项聚合 |

### 4.5 流水线（pipeline.py）

单条执行顺序（每步可配置跳过；每步前后写 events）：

    A. intake      读取商品事实 → 组装上下文（图片候选、类目、关键词、成本）
    B. images      选输入图 → 图片处理（AI 生图/重绘/改图/水印）→ 落 listing_item_images
    C. title       AI 生成标题（按模板提示词+语言）→ 校验长度与敏感词 → 写 item
    D. assemble    生成 List 草稿（主图、标题、价格、店铺、模板、状态=ready）
    E. review      人工核对/编辑（可自动通过，取决于批次选项）

工程要求：
- 幂等：同一 item 同一步骤重复调用返回已有结果，除非显式 retry；
- 断点：步骤失败只重试该步；批次可暂停/恢复；服务重启后未完成 item 标记 interrupted；
- 限流：AI 调用并发上限可配（默认 2），失败指数退避；
- 全程记录 provider/model/prompt/版本，禁止无痕覆盖。

### 4.6 引擎适配

- 图片生成：复用 media/ai_image.py 的 generate_images（OpenAI 兼容 /images/generations）；
  如需「重绘/翻译/改图」类接口，在 adapters.py 增加 provider 路由（参考 imageRepaint.ts 的步骤模型）。
- 改图：复用 media/image_engine.py（水印、边框、缩放、像素扰动、比例）。
- 标题：复用 shared/ai_service.py 的 prompts(content_type="title")；后续按模板加关键词与类目约束。
- 模板：读 template 模块的 product_templates 字段作为批次默认值。

---

## 5. 前端设计（1:1 复刻载体）

### 5.1 模块落位

    frontend-vue/src/modules/listing/index.ts            # 注册 AppModule
    frontend-vue/src/modules/listing/views/ListingStudioView.vue
    frontend-vue/src/modules/listing/components/
      ImportDrawer.vue         # 从自选商品/采集箱勾选引入
      BatchToolbar.vue         # 批量生图/标题/暂停/重试/提交
      PipelineBoard.vue        # 条目卡片墙（状态、进度、错误）
      ItemCard.vue
      ItemDetailDrawer.vue     # 右侧抽屉：图片版本、标题、价格、事件
      StepConfigPanel.vue      # 步骤开关与选项（对照 AiProcessStepBlock）
      ProgressBar.vue / StepBadge.vue / LogStream.vue

- 路由：/listing；侧栏建议置于「刊登管理」分组（采集箱之后），图标 list-checks。
- 复用：@/shared/api/http、toast、PageHeader、现有设计 token 与 Element Plus。

### 5.2 页面结构（线框）

    ┌──────────────────────────────────────────────────────────────┐
    │ List 制作            [从自选商品引入] [步骤配置] [开始制作]      │
    ├───────────────┬──────────────────────────────┬───────────────┤
    │ 批次列表        │ 制作看板（条目卡片）            │ 详情抽屉       │
    │ ├ 批次A 12/20  │ □ 卡片: 图 | 标题 | 状态 | ⚙  │ 图片版本 1/2/3 │
    │ ├ 批次B  3/50  │ □ 卡片: ...                   │ 标题编辑       │
    │ └ ...          │ □ 卡片: 失败(重试)             │ 事件流水       │
    └───────────────┴──────────────────────────────┴───────────────┘

### 5.3 交互细节（对齐参考实现）

- 引入抽屉：来源 Tab（智选资产 / 采集箱 / 手动），表头全选、搜索、按任务/分类筛选；
- 步骤配置：图片翻译 / AI 重绘 / AI 改图 / 富内容 / 标题 开关 + 选项（对照 formatAiStepDetailLines 的文案口径）；
- 卡片状态：待制作/生图中/待生成标题/可复核/已提交/失败，配进度条与耗时；
- 批量操作：批量生图、批量标题、批量提交、批量删除、单条重试；
- 错误态：卡片显示失败步骤与原因，详情抽屉可查看上游返回；
- 复核：抽屉内可直接换图（编辑/删除/点击查看原图）、编辑标题、调整顺序。

---

## 6. 拿视频后的 1:1 复刻流程

1. ffmpeg 抽帧（场景变化检测 + 每秒 1 帧兜底），生成关键帧与时间轴清单；
2. 用 screenshot-to-code-local 技能把关键帧转成 Vue 原型；
3. 逐屏对齐：布局/组件/文案/状态（L1），再录屏对拍交互（L2）；
4. 把原型中的 mock 数据与本地状态替换为 listing 模块 API 与任务状态（L3）；
5. 产出对拍表：帧号 → 页面 → 组件 → 实现文件 → 验收截图。

（视频未提供前的替代物：参考 A 的 AiAutoSelectModal / AiAutoSelectResultModal /
AiProcessStepBlock 三个文件可直接作为「视频同款」的 UI 结构依据。）

---

## 7. 实施计划

### Phase 1 — 后端骨架与数据模型（0.5～1 天）

- [ ] 建 listing 模块（manifest/模型/schemas/router/service 空实现）
- [ ] Alembic 0025 四张表 + 回滚
- [ ] 从 selection / catalog 勾选创建批次；批次/条目 CRUD；events 落库
- [ ] 假引擎（echo）跑通状态机与幂等
- 验收：pytest 新增用例 + 全量回归；手工 curl 建批次→run→看状态

### Phase 2 — 接入真实引擎与队列（1～2 天）

- [ ] adapters 接 media 生图/改图、ai 标题、template 配置
- [ ] 队列与断点重试；单条/批量步骤重试
- [ ] 事件流水 + provider/model/prompt 记录
- 验收：3 条真实商品跑通「图→标题→ready」；失败注入测试可重试

### Phase 3 — 前端 UI（1～2 天）

- [ ] ListingStudioView + 5 个组件；侧栏与路由注册
- [ ] 从自选引入抽屉、批量工具栏、卡片墙、详情抽屉、步骤配置
- [ ] 加载/空/错误/进行中状态；响应式基本适配
- 验收：npm run build 通过；浏览器实测全流程 page errors = 0

### Phase 4 — 串联 publish 与真店 dry-run（1 天）

- [ ] 复核通过 → publish 模块批量提交；回写状态到 item 与来源资产
- [ ] 断点恢复、幂等提交（重复点击不重复上架）
- [ ] 备份/回滚包：baseline 哈希、diff、验证记录、rollback 脚本
- 验收：mock 店铺全链路 + 真实店铺 1 条 dry-run（用户确认后）

---

## 8. 待确认事项（不出答案也能按默认开工）

1. 视频来源：本地文件、微信/B站链接还是口头描述？用于最终 UI 对拍。
2. 生图后端：沿用现 ERP 的 OpenAI 兼容配置，还是接参考 A 的中转站（卖家国度）？
3. 标题语言与规则：仅俄语，还是中俄双语草稿？标题长度/关键词策略是否沿用模板字段？
4. 店铺与模板：批次是否需要「一商品多店铺」分配，还是先单店铺？
5. 上架通道：官方 API（publish 模块现状）还是后续兼容 Edge 丝滑上架？

默认取值（未确认时按此推进）：视频待补；生图沿用 ERP 现有配置；标题俄语；
先单店铺；先官方 API，Edge 通道列二期。

---

## 9. 交付物与参考索引

- 本规划：E:/AI/项目/5ozon自动化软件/standalone/geekozon-erp/docs/List制作模块-规划与1比1复刻方案.md
- 参考源码（已还原）：E:/AI/项目/5ozon自动化软件/external-research/ozonAI上品助手-v2.2.8-source
  （含 MANIFEST.txt，41 个文件；AiAutoSelectModal.vue、AiProcessStepBlock.vue、aiProcessing.ts 等）
- 开源 ERP：E:/AI/项目/5ozon自动化软件/external-research/OZON-ERP-main
- 丝滑上架参考：E:/AI/项目/11黑左采集器自己版本
- 技能：screenshot-to-code-local（C:/Users/Administrator/.agents/skills/screenshot-to-code）
- 既有架构基线：docs/能力中枢与采集上架架构规划.md、docs/架构统一与加固-进度.md

---

## 10. 变更记录

- 2026-10-08：初稿。完成现状盘点、参考实现调研（含 sourcemap 源码还原）、模块边界、数据模型、
  API 契约、UI 结构与四期实施计划。
