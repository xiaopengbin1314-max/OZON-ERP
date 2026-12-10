# bcserp AI 优化功能 → GeekOzon ERP 落地方案（需求分析 + 模块化适配设计）
依据：docs/bcserp-batch-optimize-spec.md（两轮 live 调研实测）+ GeekOzon ERP 代码盘点（2026-11-21）
状态：**仅调研设计，未实现**

## 1. 需求本质（一句话）
bcserp 的「批量优化评分」= 按 Ozon 官方内容评分规则（media 45% + text 25% + attributes 30%）逐项体检商品 → 对缺口调 AI 补全/优化（俄语标题、描述、属性、图片改图、幻灯片视频、富内容）→ 结果自动回写 Ozon → 评分刷新。**AI 在其后端运行，对我们不可见；我们只需复刻"规则体检 + AI 补全 + 回写"流程**，AI 用自家 LLM（工对工 API 通道）。

## 2. ERP 现状盘点（能直接复用 vs 缺口）
### 已有（可直接复用）
| 能力 | 位置 | 对应 bcserp 功能 |
|---|---|---|
| Ozon 商品/属性/描述/评分读取 | erp/shared/ozon_client.py（get_product_info/attributes/description/content_ratings…） | bizInput.product_info + known_facts + rating_groups |
| 商品反向编辑+回写 | erp/modules/online_products/reverse.py（get_edit_data / submit_edit_data → import_products，merge 模式，仅原 offer_id） | 「优化完通过接口返回→推送 Ozon」的现成通道 |
| 图片改图引擎 | erp/modules/media/image_engine.py（zoom/border/文字水印/图片水印/像素扰动/比例/fit） | AIRetouch 模板字段一一对应 |
| AI 文案生成 | erp/modules/ai/router.py（/api/ai/generate、generate-description，OpenAI 兼容，多提供商） | optimizeTitle/optimizeDescription |
| 富内容结构参考 | backend/utils/RichContent/（Desktop.json/schema.json）+ 属性 11254 | optimizeRichContent（raShowcase/raTextBlock JSON）|
| 视频属性组装 | catalog/normalize.py、selection/service.py（21845/21841）| generateVideo 结果落地 |
| 内容评分同步 | /api/online-products/sync-content-scores（rating-by-sku 批量） | 优化后评分刷新 |
| 买家前台多模态采集 | erp/shared/ozon_enricher.py（大图池/视频/长描述/标签） | 补全素材来源 |
| 在线商品页（评分列/状态tab/批量操作） | frontend-vue/modules/online-products（OnlineProductsView.vue） | 列表/勾选/入口 UI |
### 缺口（本轮要建的）
1. **评分规则体检器**（rating_groups 本地计算：media/text/attributes 三组 conditions 与 cost）
2. **批量 AI 优化编排**（任务队列 + 逐商品 session + 进度上报 + 前端进度弹窗）
3. **AI 属性补全**（类别属性缺口 → LLM 补字典值）
4. **AI 富内容生成器**（图片池 + 卖点 → raShowcase/raTextBlock JSON）
5. **幻灯片视频生成后端**（前端弹窗 UI 已有；后端 ffmpeg 图片+转场+配乐，产物上传七牛 → 21841/21845）
6. **优化历史与防重复**（per-sku 优化记录表）

## 3. 模块化设计（与 erp/modules 模式对齐）
原则：**插件式模块 + 共享服务**，任意侧边栏页面（在线商品/采集箱/商品上架/选品分析）都能调用同一套「AI 优化服务」。

```
backend/erp/
  modules/content_optimizer/            ← 新模块（核心，本轮交付物）
    manifest.py        ModuleDefinition(key="content_optimizer", router, worker_count=2)
    contracts.py       数据契约（见 §4）
    router.py          REST API（见 §5）
    service.py         编排：体检→计划→AI→回写→记录
    rule_engine.py     评分体检器（rating_groups 本地版，含 conditions/cost 表）
    attribute_filler.py 属性缺口检测 + AI 补全（字典值约束）
    rich_content_ai.py 富内容 JSON 生成器（模板库 + LLM 文案）
    video_builder.py   幻灯片视频（ffmpeg：图片序列+渐变转场+可选配乐）
    models.py          content_optimize_record 表（per-sku 历史）
  shared/ai_optimizer.py                ← 共享服务：供其它模块（采集箱/上架）调用单商品优化
frontend-vue/src/modules/content_optimizer/
  views/OptimizeCenterView.vue          ← 优化中心（任务列表/进度/结果说明）
  components/BatchOptimizeDialog.vue    ← 复刻 bcserp 三组开关弹窗
  components/ProgressDialog.vue         ← 进度弹窗（轮询）
  registry.ts                           ← 模块注册；OnlineProductsView 挂「批量优化评分」入口按钮
```
入口接入点（模块化调用示例）：
- online-products 工具栏新增「批量优化评分」→ 打开 BatchOptimizeDialog，传勾选 sku 列表
- 采集箱/商品上架 → 调 shared/ai_optimizer.optimize_one(sku, flags)（单商品、发布前预优化）
- 侧边栏新增「优化中心」独立页面（任务历史/结果明细/积分统计）

## 4. 数据契约（contracts.py 草案）
```python
OptimizeFlags:   title/description/attributes/rich_content/images/video/skip_optimized/template_id
RuleCheckReport: { sku, groups: [ {key: media|text|attributes, rating, weight,
                   conditions: [ {key, description, fulfilled, cost} ] } ], total }
OptimizeTask:    { task_id, sku, offer_id, flags, status: pending|checking|ai_running|writing|done|skipped|failed,
                   report_before, result_note, session_id, points_cost }
ResultNote:      「标题已改；描述已写；类目属性已满分；未补图(已有8张，已满8)…」同款逐项说明（AI 逐项判断）
```
## 5. REST API（router.py 草案）
```
POST /api/content-optimizer/check         body {skus} → 每商品 RuleCheckReport（纯体检，不消耗 AI）
POST /api/content-optimizer/batch         body {skus, flags} → 创建批量任务，返回 task_group_id
GET  /api/content-optimizer/progress/{group_id} → 轮询（总数/成功/进行中/跳过/逐商品说明）
GET  /api/content-optimizer/history?skus= → 优化历史（对应 bcserp ratingOptimize/query）
POST /api/content-optimizer/optimize-one  单商品（供其它模块/共享服务调用）
```
## 6. 优化流水线（每商品，对齐 bcserp 实测行为）
1. **体检**：拉 Ozon 商品（title/attrs/images/rich/video）→ rule_engine 算三组评分与缺口。
2. **跳过判定**：skip_optimized 且有成功历史 → skipped（零成本）；属性无缺口且未勾其它项 → 直接「类目属性已满分」记完成。
3. **AI 阶段**（有缺口才跑，逐项）：
   - title：ai/generate-description 风格 prompt（俄语，≤200 字符，含关键词），产出后与原文对比
   - description：属性 4191（≥100 字评级档；≥500 字更高分）
   - attributes：attribute_filler 对 pending 缺口逐个补（受字典值约束）
   - rich_content：无 11254 或勾选强制 → 模板选图 + LLM 生成 raTextBlock 文案 → 组装 JSON
   - images：有缺口（<8 张或勾套图）→ image_engine 按 template_id 改图 → 七牛上传
   - video：无 21841 → video_builder 幻灯片（9:16，10s，渐变）→ 上传 → 21841+21845
4. **回写**：payload_assembly merge → import_products（沿用 reverse.py 通道，仅原 offer_id）。
5. **记录**：写 content_optimize_record（before/after rating、flags、session、耗时）；评分由 sync-content-scores 定时刷新。

## 7. 逐项落地评估（可行性结论）
| 功能 | 可行性 | 方案 | 工作量估计 |
|---|---|---|---|
| 标题/描述 AI 优化 | ✅ 直接可实现 | 现有 ai 模块 + 俄语 prompt + 评级档位约束（≥100/≥500 字） | 小 |
| 属性智能补全 | ✅ 可实现 | 类目必填+评级建议属性缺口检测（ozon_client.get_category_attributes）+ LLM 字典值匹配；已满则零成本跳过 | 中 |
| 图片优化/改图 | ✅ 已有引擎 | image_engine 全字段对应；缺 AI 套图补图（可选增值） | 小 |
| 富内容生成 | ✅ 可实现 | JSON 结构已抓取（raShowcase+raTextBlock）；模板拼装 + LLM 文案 | 中 |
| 幻灯片视频 | ✅ 可实现 | 前端 UI 已有；后端 ffmpeg（图片序列→转场→mp4→七牛→21841/21845） | 中（需装 ffmpeg） |
| 回写 Ozon | ✅ 已有通道 | reverse.py submit_edit_data merge | 零 |
| 评分体检 | ✅ 可实现 | 按 spec §3.2 rating_groups 权重/conditions 本地复算（用 rating-by-sku 校准） | 小 |
| 批量编排+进度 | ✅ 可实现 | FastAPI 后台任务 + 轮询接口 + 进度弹窗 | 中 |
| 模块化接入 | ✅ 架构匹配 | erp/modules 模式天然支持；共享服务供任意模块调用 | 小 |

## 8. 与 bcserp 的差异点（决策记录）
- AI 推理在**我们自己的 LLM**（工对工通道），不在第三方黑盒 → 结果可控、无积分依赖，成本=自身 API 费用。
- bcserp 的「AI重写每日额度1000/积分30每张重绘/翻译套餐」等计费体系不照搬；ERP 用任务队列+自定义限流。
- 视频由本地 ffmpeg 合成（bcserp 疑似后端合成），效果对齐幻灯片式。
- 优化历史表替代 ratingOptimize/query。

## 9. 建议实施顺序
1. rule_engine + check API + 属性缺口检测（先能"体检"，不花 AI 费用）
2. title/description AI 优化 + 回写（最小闭环，跑通 1 个商品验证评分提升）
3. 批量编排 + 进度弹窗 + 历史表
4. rich_content_ai + video_builder
5. 优化中心独立页面 + 其它模块共享接入

## 10. 第三轮实测确认与架构定稿（2026-11-22，round-01~27 全链路抓包）
本轮对一个 69.5 分未优化商品做了**从点击开始到回写 Ozon 的完整 8 步抓包**（详见 spec §9），架构设计全部得到实锤确认，并新增 3 个定稿决策。

### 10.1 实锤确认（与 §3/§6 设计逐项对上）
| 设计项 | 实测确认 |
|---|---|
| rule_engine（本地体检器） | bcserp 有独立 `POST /userShop/ratingDetail`（仅 shopId+sku），返回三组 conditions/cost/fulfilled/improve_attributes 原文——**规则结构照抄即可，无需猜** |
| pending_attributes 只补缺口 | 实锤：pending = 三组 improve_attributes 并集；AI 不重写已达标项（known_facts 里已达标属性原样带入仅作上下文） |
| ai/start bizInput 组装 | product_info + known_facts（全部现有属性含富内容 JSON）+ pending_attributes + rating_groups + optimize_flags(8 项) + retouchTemplateId，结构全量已抓（spec §9.2 第 4 步） |
| 视频生成 | vision 后端流水线内合成 mp4（2.2MB 幻灯片式）→ 前端拿 OSS STS 凭证 PUT 直传 → 21841 写视频 URL。ERP 替代：本地 ffmpeg + 七牛 |
| 回写 Ozon | editOnlineProduct merge 全量属性数组只改变化项 = reverse.py submit_edit_data 同构 ✅ |
| 逐项完成说明 | 完成弹窗 6 句话与 ratingDetail 缺口 + resultJson 一一对应，ResultNote 契约（§4）成立 |
| 跳过逻辑 | 前端判定（不发请求）；纯属性优化属性已满时零请求零消耗但写历史（sessionId:null） |

### 10.2 新增定稿决策（本轮新认知 → 设计修正）
1. **模型槽位扩展（ERP AI 模块改造）**：现状 shared/ai_config.py 只有一个 active_provider，文本/生图共用。定稿：ai_models.json 扩展为分用途槽位 `{text: {provider,model}, image: {provider,model}, video: {provider,model}}`，ModelView.vue 增加用途标签；content_optimizer 按 flags 自动路由到对应槽位。**这是前置改造，排在实施顺序第 0 步**。
2. **视频合成放后端 ffmpeg 任务**（对齐 bcserp vision 服务职责划分）：video_builder 消费前端「AI 视频生成」弹窗参数（素材图≤15/9:16·1:1·16:9/时长/转场/配乐）→ mp4 → 七牛上传 → 返回 URL 由调用方写入 21841/21845。弹窗 UI 已有，不重做。
3. **体检器规则表固化为数据文件**：rule_engine 的三组 conditions/cost/improve 映射做成 JSON 常量（spec §9.2 第 3 步结构），首次上线用 ratingDetail 同款默认表，后续用 Ozon rating-by-sku 抽样校准，不硬编码。

### 10.3 更新后的实施顺序（覆盖 §9）
0. ai_config 分用途模型槽位（text/image/video）+ ModelView 用途标签（前置）
1. rule_engine（JSON 规则表）+ check API + 属性缺口检测（纯体检零 AI 成本）
2. title/description/attributes AI 补全 + pending_attributes 只补缺口逻辑 + reverse.py 回写（最小闭环，1 商品验证评分提升）
3. 批量编排（任务队列+逐商品 session）+ 进度弹窗 + content_optimize_record 历史表（对齐 ratingOptimize/query 字段）
4. rich_content_ai（模板拼装+LLM 文案）+ video_builder（ffmpeg+七牛）
5. 优化中心独立页面 + shared/ai_optimizer 共享接入（采集箱/商品上架/选品分析）
6. 「AI 补全套图」（1~3 张图时生图模型补齐至 8 张，可选项，最后做）

### 10.4 与 bcserp 的计费/黑盒差异（重申）
- AI 推理走自家工对工 LLM（text=文本模型槽位、image=生图模型槽位），无积分体系；ERP 侧用任务并发数+每日上限替代「积分低于 50 自动暂停」。
- bcserp vision 后端内部实现（视频合成/图片改图细节）不可见，我们按输入输出对齐（幻灯片式 mp4、改图模板参数），实现路径自主。
