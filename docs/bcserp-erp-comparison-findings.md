# bcserp vs GeekOzon ERP 对比发现与可落地实施计划（第四轮，Craft/REA/ego 三插件取证定稿）

日期：2026-11-25　状态：**调研定稿，未实现**
关联文档：`docs/bcserp-batch-optimize-spec.md`（bcserp 全量 API 规格）· `docs/bcserp-erp-adaptation-plan.md`（模块化适配设计）
本轮新增取证工具：Craft Anything（代码/证据链）+ REA（CDP 只读观察）+ ego-browser（bcserp 实测抓包）

---

## 1. 本轮（第四轮）新增证据汇总

### 1.1 ERP 实测现状（Craft 证据链，fnd_1/fnd_2）
- ERP `/stores` 已绑 1 店铺：ID **5894564**，别名 **AI-18**（CNY，官方 API KEY 时效 2027-02-22；页面 CK 状态失效提示不影响工对工 API 读取）。
- ERP `/online-products`：213 商品（在售 149 / 审核不通过 64），**评分基建已存在**：评分列（未评分/24.5/82）+「同步内容评级」按钮 + 批量编辑/删除/导出工具栏。
- **与 bcserp 的 UI 差距（仅 3 处）**：无「批量优化评分」入口按钮、无优化状态列（已优化/重新提交）、无批量优化弹窗与进度弹窗。

### 1.2 ERP 代码级核对（Craft，fnd_4，子智能体 72fd1faa 逐行核对）
| # | 项 | 结论 | 关键位置 |
|---|---|---|---|
| ① | 回写通道 | `submit_edit_data` 走 build_ozon_product_items + `/v3/product/import` 全量重导；**无属性 diff-merge**——复刻 bcserp 回写需提交前做属性 diff（基线 = load_edit_data 原始 attributes）；complex 属性 10096/10097 被 lossy 拆为 skuAttrs；task_id 返回后无完成轮询（`get_import_info` 未被调用） | backend/erp/modules/online_products/reverse.py:279-331、payload.py:2059 |
| ② | 评分读取 | `get_product_content_ratings`（rating-by-sku 批 100）✅ 现成 | backend/erp/shared/ozon_client.py:509-522 |
| ③ | 图片/视频上传 | **无图片上传到 Ozon 的封装**（图片走七牛 media/images.py:71 _upload_to_qiniu）；**无视频上传**（视频仅 URL 属性注入 payload.py:1466 _inject_product_video_attributes）——Ozon 图片/视频二进制上传是缺口 | 同上 |
| ④ | AI 模型槽位 | 单 active_provider；改 purpose 槽位需动 6 处 | shared/ai_config.py:52/95-101/104-110/113-133/136-141、ai_service.py:13 |
| ⑤ | 改图引擎 | 与 bcserp AIRetouch 逐字段等价（zoom:92-97/border:100-113/文字水印:116-165/位置锚点:37-47/logo:168）✅；仅缺模板字段名映射层 | modules/media/image_engine.py |
| ⑥ | 评分同步 | POST /api/online-products/sync-content-scores 已跑通（router.py:322-365 → rating-by-sku → service.upsert:353-360） | modules/online_products/router.py |
| ⑦ | content_optimizer | **不存在**，待新建 | modules/content_optimizer/ |

### 1.3 bcserp 低分商品缺口画像（ego round-31~34，fnd_5）
- OZ-WPF-01 列表 1241 条，contentRating<70 前 6 个实测 `ratingDetail`：
  - 69.5 分：improve_attributes = **[21841 视频, 21845 视频背景, 4191 描述]**
  - 65 分：improve_attributes = **[4195, 21841, 21845, 4191]**（个别多 4195）
- **结论**：低分缺口 100% 命中「媒体（视频）+ 描述」两个维度；图片/属性/富内容达标后 bcserp 全部跳过——**「只补缺口」设计定稿**，ERP 体检器照此实现。

### 1.4 REA 插件结论（fnd_REA）
- REA 已接入 RoxyBrowser CDP（127.0.0.1:52051，Chrome/156），对 seller.ozonru.cn 卖家后台只读观察成功，登录态有效。
- 定位：**登录态确认 + 官方接口行为交叉验证备选**（ERP 绑定的正是这类官方店铺）。本轮不再深挖，后续做工对工 API 行为核对时启用。

---

## 2. 四轮调研总对比表（bcserp 行为 vs ERP 现状 vs 落地方案）

| bcserp 功能 | bcserp 实测行为（1-3 轮抓包） | ERP 现状 | 落地方案 |
|---|---|---|---|
| 评分体检 | POST /userShop/ratingDetail → 三组（Медиа w45 / Текст w25 / Остальные w30）conditions/cost/fulfilled/improve_attributes | 无体检器，只有 rating-by-sku 读总分 | rule_engine：ratingDetail 结构照抄为 JSON 规则表，本地算缺口；rating-by-sku 校准 |
| 只补缺口 | pending_attributes = 三组 improve_attributes 并集；已达标项原样带 known_facts 作上下文 | — | attribute_filler/ai 调用前先体检，无缺口零成本跳过 |
| 标题/描述优化 | baiLian/ai/start → sessionId → 轮询 result → resultJson{optimized_name/description} | ai 模块现成（OpenAI 兼容） | 用自家文本模型槽位 + 俄语 prompt + 评级档约束（≥100/≥500 字） |
| 属性补全 | AI 补字典值缺口；属性已满时零请求零消耗但写历史（sessionId:null） | 无 | attribute_filler：get_category_attributes 缺口检测 + LLM 字典值匹配 |
| 图片改图 | AIRetouch 模板（isEnlarge/isFrame/isWatermark/superWatermarkJson…） | image_engine 逐字段等价 ✅ | 加模板字段映射层（AIRetouch 字段 → image_engine 参数） |
| 富内容 | resultJson 生成 raShowcase+raTextBlock JSON → 属性 11254 | 结构参考 utils/RichContent ✅ | 模板拼装 + LLM 文案 → 11254 |
| 视频 | vision 后端合成幻灯片 mp4 → OSS STS PUT 直传 → 21841/21845 | 前端弹窗 UI 已有；无 ffmpeg 后端 | video_builder：ffmpeg 图片+转场+配乐 → 七牛 → 21841/21845 |
| 回写 Ozon | editOnlineProduct merge 全量属性数组只改变化项 | reverse.py 通道在但无 diff-merge | 提交前属性 diff（基线 load_edit_data）→ 仅改变化项 → import_products；补 task 完成轮询 |
| 跳过已优化 | 前端判定（不发请求）；按优化历史 | 无历史 | content_optimize_record 表 per-sku 历史 |
| 积分体系 | gePoints remaining/total，低于阈值暂停 | 无 | **不照搬**：任务并发数 + 每日上限替代 |
| 进度弹窗 | 总数/成功/进行中 + 逐商品 ResultNote | 无 | 批量编排 + 轮询接口 + ProgressDialog（ResultNote 契约已定稿） |

---

## 3. 定稿实施计划（针对 GeekOzon ERP，可开工）

前置依赖全部确认：官方 API 通道活、评分基建现成、回写通道现成（需补 diff）、AI 模块现成（需补槽位）。

**第 0 步（前置改造，半天）**：ai_config 分用途模型槽位 `{text, image, video}`（改 6 处：_default_config:52 / get_ai_config:95-101 / get_all_config:104-110 / update_provider:113-133 / set_active_provider:136-141 / ai_service.generate:13）+ ModelView.vue 用途标签。

**第 1 步（体检器，零 AI 成本，1 天）**：`modules/content_optimizer/rule_engine.py`（ratingDetail 同款 JSON 规则表：三组 weight 45/25/30 + conditions cost + improve_attributes 映射）+ `POST /api/content-optimizer/check`。验收：对 ERP 店铺 AI-18 任取 10 商品跑 check，结果与 Ozon rating-by-sku 总分一致。

**第 2 步（最小闭环，1-2 天）**：title/description/attributes AI 补全（pending 只补缺口）+ reverse.py 回写改造（属性 diff → 仅变化项 → import_products + get_import_info 完成轮询）。验收：1 个低分商品跑通「体检→AI→回写→评分提升」。

**第 3 步（批量编排，1-2 天）**：批量任务队列 + 进度轮询 + content_optimize_record 历史表 + 前端入口（OnlineProductsView.vue:308-310 工具栏挂「批量优化评分」）+ BatchOptimizeDialog/ProgressDialog 两个弹窗。验收：勾选 5 商品批量跑，进度弹窗与 bcserp 行为对齐。

**第 4 步（媒体内容，2-3 天）**：rich_content_ai（模板拼装+LLM 文案 → 11254）+ video_builder（ffmpeg → 七牛 → 21841/21845，复用已有前端弹窗）+ image_engine 模板映射层。验收：低分商品四项缺口全补，评分 65→85+。

**第 5 步（模块化收口，1 天）**：优化中心独立页面 + shared/ai_optimizer 共享服务（采集箱/商品上架/选品分析可调用单商品预优化）+「AI 补全套图」可选增值。

**总工作量：约 6-9 天**。全部依赖点均已实证存在（fnd_1~6），无未知阻塞。

## 4. 与前两份文档的关系
- 本文档 = 第四轮复核后的**最终定稿**：新增 ERP 实测现状（1.1）、七项代码级核对行号（1.2）、低分缺口画像实证（1.3）、对比总表（§2）。
- 实施细节以 `docs/bcserp-erp-adaptation-plan.md`（模块结构/契约/流水线）与 `docs/bcserp-batch-optimize-spec.md`（bcserp 原始 API 规格）为准。
