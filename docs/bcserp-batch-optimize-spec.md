# bcserp 批量优化评分（ozonRatingOptimize）功能规格调研
调研时间：2026-11-21（通过 ego 浏览器 live 调研 + XHR hook 抓包）
页面：https://ozon.bcserp.com/shopList（在线商品 → 商品列表数据）

## 1. 功能入口
- 工具栏按钮「批量优化评分」（New 标签，无下拉菜单，单击直接打开弹窗 `optimize-rating-dialog`）
- 前置条件：必须先勾选商品行（未勾选弹 alert「请先勾选商品」）
- 关联按钮组（同工具栏）：同步商品（下拉：同步所有商品/同步所选商品）、批量改价（勾选改价/整店改价）、批量改库存（勾选改库存/整店改库存）、批量修改图片、批量操作（下拉见 §6）

## 2. 批量优化评分弹窗结构
头部：标题「批量优化评分 / AI 补全文案、属性与媒体内容」；右侧积分额度 `remainingQuota/totalQuota`（如 426/1300）+ 立即充值按钮
统计条：已选商品 / 已优化 / 待优化 三个数字
三组配置：

### 01 文案与属性
| 选项 | 对应 flag | 默认 |
|---|---|---|
| 优化商品标题（俄语） | optimizeTitle | ✅ |
| 优化商品描述（俄语） | optimizeDescription | ✅ |
| 智能补全特征属性 | optimizeAttributes | ❌（默认关） |

### 02 媒体内容
| 选项 | 对应 flag | 默认 | 备注 |
|---|---|---|---|
| 优化图片 | optimizeImages | ✅ | 带问号说明图标 |
| 生成视频 | generateVideo | ✅ | |
| 生成富内容 | optimizeRichContent | ✅ | 带问号说明图标 |
| 改图模板 | retouchTemplateId | 下拉选择 | 模板列表来自 `/prod-api/system/AIRetouch/list`；下拉选项含「系统默认模版」+用户模板 |
| 使用AI补全套图 | forceRetouchImages（推测） | ❌ | 默认关 |

### 03 执行策略
| 选项 | 对应 flag | 默认 |
|---|---|---|
| 跳过已优化商品 | skipOptimized | ✅ |

底部按钮：开始优化

## 3. 执行流程（后端 API）
### 3.1 弹窗打开时（并行请求）
- `GET https://ozon.bcserp.com/prod-api/system/bcsPoint/gePoints` → `{remainingQuota, totalQuota}`
- `GET /prod-api/system/AIRetouch/list?pageNum=1&pageSize=500` → 改图模板列表（字段：id, templateName, isEnlarge, enlargeScale, isFrame, isFrameBlack, borderColor, isWatermark, textWatermark, watermarkPosition, isPct, width/height, superWatermarkJson, templateType[0=系统,1=用户], boundShopCount）
- `GET /prod-api/system/productTemplate/default` → 默认模板

### 3.2 点开始优化（逐商品循环，每商品一次调用）
```
POST https://vision.bcserp.com/prod-api/vision/baiLian/ai/start
Headers:
  Authorization: Bearer <JWT>
  X-Limit-Key: <userId>.<token>   (如 141186.-_g91dQw...)
  Content-Type: application/json
```
Request body（实测 9587 字符，关键字段）：
```json
{
  "appCode": "ozonRatingOptimize",
  "collectPlatform": "ozon",
  "platform": "ozon",
  "offerId": "AI-S-5322355645",           // 商品货号，一次一个商品
  "incrementalOutput": false,
  "flowStreamMode": "FULL_THOUGHTS",
  "bizInput": {
    "product_info": {
      "title": "Лежанка для кошек и собак 47x33 см",
      "description_category_id": 17028674,
      "type_id": 95203,
      "images": ["https://ir.ozone.ru/s3/...jpg", ...],   // 全部主图 URL
      "sku": 6394850847,
      "offer_id": "AI-S-5322355645"
    },
    "known_facts": [                       // 商品现有全部特征属性（Ozon attribute 格式）
      {"complex_id": 0, "values": [{"dictionary_value_id": 324936226, "value": "IKEA"}], "id": 85},
      ...
    ],
    "pending_attributes": [{"id": 4191, "name": "简介"}],   // 待补全属性（描述字段 id）
    "category_attributes": [],
    "rating_groups": [                     // 内容评分明细（来自平台内容评级）
      {"key": "media", "name": "Медиа", "rating": 100, "weight": 45, "conditions": [{"key": "media_video_or_video_cover", "description": "Добавлена видео...", "fulfilled": true, "cost": 40}, ...], "improve_attributes": [], "improve_at_least": 0},
      {"key": "text", "name": "Текстовое описание", "rating": 50, "weight": 25, "conditions": [...], "improve_attributes": [{"id": 4191, "name": "简介"}], "improve_at_least": 1},
      {"key": "other_attributes", "name": "Остальные атрибуты", "rating": 100, "weight": 30, ...}
    ],
    "description_attr_id": 4191,
    "optimize_flags": {
      "optimizeTitle": true,
      "optimizeDescription": true,
      "optimizeRichContent": true,
      "optimizeImages": true,
      "forceRetouchImages": false,
      "generateVideo": true,
      "optimizeAttributes": false,
      "skipOptimized": true,
      "retouchTemplateId": 159160
    }
  }
}
```
Response:
```json
{"msg":"操作成功","code":200,"data":{"sessionId":"<uuid>","estimatedTime":30,"estimatedPoints":null,"remainingPoints":null,"message":null}}
```

### 3.3 轮询结果（前端约每 3-10s 一次）
```
GET https://vision.bcserp.com/prod-api/vision/baiLian/ai/result/<sessionId>
→ {"code":200,"data":{"sessionId":"...","status":"PROCESSING|COMPLETED|FAILED","resultType":"json","resultText":"...","resultJson":{...},"resultUrl":null,"errorMsg":null,"createTime":"...","dataSource":"REDIS|NEW_TABLE"}}
```
实测耗时 ~3-4 分钟/商品。COMPLETED 时 resultJson：
```json
{
  "optimized_name": "Кровать для кошки IKEA из натурального джута с когтеточкой и подушкой, овальная",
  "optimized_description": "Овальная кровать среднего размера для кошки...",
  "optimized_attributes": []
}
```

### 3.4 跳过逻辑
- 勾选「跳过已优化商品」且商品「已优化」时，前端直接标「跳过/已优化，已跳过」，**不发 start 请求**（实测确认）
- 不勾选则对已优化商品也重新优化（弹窗统计「已优化」数）

### 3.5 认证
- `Authorization: Bearer eyJhbGciOiJIUzUxMiJ9...`（JWT，login_user_key 模式）
- `X-Limit-Key: <userId>.<nonce>`（限流标识，userId=141186）
- token 在页面 JS 运行时（axios 拦截器），不在 localStorage/cookie

## 4. 进度弹窗（执行中）
- 进度条 + 处理中/全部处理完成；计数：总数/成功/进行中（或 跳过）
- 表列：货号 / 商品 / 优化前评分 / 状态（进行中|成功|跳过|失败）/ 说明（"AI 优化中…" / "已优化，已跳过" / 完成后显示逐项结果说明，见 §5）
- 提示「任务执行中，请勿关闭页面」；完成后「成功优化 N 个商品，平台内容评级约 5–10 分钟后更新」+ 完成 按钮
- 积分消耗实测：单商品全选项优化约 9~12 积分（416→407→395）

## 5. 优化状态回写与结果落地（实测确认）
- 商品表「优化状态」列：未优化 / 已优化（+时间 + 「重新提交」按钮）；「内容评级」列：评分数字（如 83/87.5）+ 高/中/低
- 优化完成时完成弹窗显示每个商品的结果说明，例：「标题已改；描述已写；类目属性已满分；未补图(已有8张，已满8)；未加视频(已有视频)；富内容跳过(已有富内容)」——即 AI 判断每项该改则改、已有达标内容则跳过
- **回写方式：bcserp 后端自动把优化结果推送到 Ozon（商品编辑 API），无需用户手动确认**（弹窗无"应用结果"按钮，但说明显示"标题已改/描述已写"，且 contentRating 83→87.5 自动更新）
- bcserp 本地库 `name` 字段是缓存，优化后不立即更新（实测旧标题仍在），需「同步商品」后从 Ozon 拉回新标题
- contentRating 按提示约 5-10 分钟后从平台刷新（实测约 20 分钟内到位）
- 积分实测：单商品 9~12 积分（395/1300 剩余）
- 补充接口：
  - 商品列表：`GET /prod-api/system/ozonRecord/ozonShop/list?filter=ALL&pageNum=1&pageSize=10&username=<手机号>&shopId=<店铺id>&visibility=ALL&lastId=查询成功&dataType=false&parentLastId=&optimizeFilter=`（分页 lastId 语义特殊，返回 rows[] 全字段：offerId/sku/name/contentRating/categoryId/typeId/price/minPrice/commissionPercent/brandName/image 等）
  - 批量优化状态查询：`POST /prod-api/system/userShop/ratingOptimize/query` body `{shopId, skus:[...]}`（skus 必须与当前页一致，随意传会 5900 异常；响应 data:{} 空对象，用途待定）
  - 仓库/库存联动请求：`/system/ozonRecord/warehouse`、`/system/ozonInves/product/stocks-by-warehouse/batch`、`/system/userShop/productErrors`

## 6. 同页其它批量功能（批量操作下拉，shoplist-batch-op-popper）
批量尺寸重量 / 批量修改货号 / 批量归档 / 批量设置品牌 / 批量主题标签 / 调整特征属性 / 准备货源 / 批量标记商品 / 批量设置条码 / 批量修改商品(New，含同类目/不同类目两个 dialog) / 名称违规检测(New，nv-detect-dialog) / 修复缺陷代码(nv-detect-dialog) / 导出更新记录(New) / WHD商品
行内「更多操作」下拉：同步商品(实时) / 修改价格 / 归档 / 删除
其它弹窗盘点（页面预挂载 el-dialog，38+ 个）：批量改价/批量设置当前价格/批量整店价格/批量修改价格、批量修改库存/修改库存/整店修改库存、批量设置品牌、选择类目、提交进度、定时商品×2、批量修改特征属性(batch-numeric-attr-dialog)、增加特征属性、批量尺寸重量、批量录入货号×2、一键设置货号前缀、批量特征设置、批量商品标记、批量设置条形码、批量修改商品(同类目/不同类目)、AI重写对比、修改图片/批量修改图片、视频编辑/视频封面编辑/上传视频、修改富内容、名称违规检测/修复缺陷代码、WHD退货、Cookie检测结果、编辑货源信息/批量匹配货源/搜货源、商品推送日志 drawer、OZON通知 drawer

## 7. 复刻到 GeekOzon ERP 的要点
1. 前端：勾选商品 → 弹窗（3 组开关+模板下拉+积分显示）→ 进度弹窗（轮询渲染）
2. 后端等价物：
   - 商品数据源：Ozon API（title/category/attributes/images/sku/offer_id）
   - rating_groups 需自行按 Ozon 内容评级规则构建（media 45% + text 25% + attributes 30%，conditions 同 §3.2）
   - AI 优化：将 bizInput 发给 LLM（俄语标题/描述/属性补全），流式返回可用 flowStreamMode
   - 任务模型：每商品一个 session（start → poll result），状态机 PROCESSING/COMPLETED/FAILED
   - 图片处理：改图模板（放大/边框/水印/像素干扰）按 AIRetouch 模板字段实现
   - 视频/富内容生成：generateVideo / optimizeRichContent flag 传给 AI 流水线
   - 积分计费：gePoints 扣减，全选项约 9 分/商品
3. 抓包文件：C:\Users\Administrator\ego\bcserp-batch-optimize-research-20261121\round-*.mjs（可重放）

## 8. 第二轮补充实测结论（2026-11-21 下午，round-56~127）
### 8.1 属性补全（optimizeAttributes）的真实行为
- **纯属性优化在属性已满时完全走本地判定，不发任何网络请求**（round-80/84/86/89 连续 4 次实测 hook XHR+fetch 均零捕获）。
- 完成说明固定为「类目属性已满分」，且积分不消耗；但服务端仍会写一条优化历史记录（`ratingOptimize/query` 可查到 `optimizedAt/optType=AI_BATCH/sessionId:null/contentRatingAfter:null`）。
- 结论：属性补全逻辑 = 前端/后端先比对 `known_facts` 是否覆盖全部 pending_attributes；无缺口则零成本标记完成，有缺口才调 AI session。**ERP 复刻时应照此设计：先做属性完整性校验（类目必填+评级建议属性），有缺口才请求 AI 补全，无缺口直接跳过**。
- 实测两个评分 69.5 的商品（AI-S-4697665543 / AI-S-1794921138）属性均已满 → 低分来自 media/text 维度，不是属性缺失。属性维度缺失的商品店铺里暂未找到，pending_attributes 实际填充样例未捕获（仅第一次全量抓包见过 `[{"id":4191,"name":"简介"}]`）。

### 8.2 富内容 JSON 格式（实测抓取，rich-content-sample.txt）
bcserp 编辑商品页（/shopList/add?editOnline=1&productId=..&shopId=..）富内容存储为 **Ozon 官方 contentRating widget JSON**，写入属性 11254：
```json
{
  "version": 0.3,
  "content": [
    { "widgetName": "raShowcase", "type": "roll", "blocks": [ { "img": { "src": "https://ir.ozone.ru/s3/...jpg", "position": "width_full", "positionMobile": "width_full", "widthMobile": 1500, "heightMobile": 1500, "srcMobile": "…", "alt": "" }, "imgLink": "" }, … ] },
    { "widgetName": "raTextBlock", "padding": "type2", "theme": "default", "gapSize": "m",
      "title": { "size": "size3", "color": "color1", "align": "left", "items": [ { "type": "text", "content": "Товар от официального дистрибьютора бренда,5654398,9BQNGZMC0EP9" } ] },
      "text":  { "size": "size2", "color": "color1", "align": "left", "items": [ …同 title ] } }
  ]
}
```
- 与我们库内参考 `backend/utils/RichContent/Desktop.json/schema.json` 一致（Ozon 官方 widget 规范：raShowcase 轮播图 + raTextBlock 文本块是 AI 生成富内容的两种主力 widget）。
- 编辑页富内容区提供：更新模板 / 富内容缩略预览（模块计数）/ 智能处理图片 / 复制JSON / 修改JSON（textarea 编辑）/ 粘贴 JSON / 编辑 / 清除富内容（保留内容|清空内容）。

### 8.3 编辑页富内容「智能处理图片」弹窗（ai-modify-picture-dialog，功能全景）
- 通用：积分额度显示；处理对象=编辑中栏富内容图片（8/30 上限）；左侧变体列表勾选分配（分配JSON富文本 / 确认分配 / 还原图片 / 移除图片 / 打乱）。
- 子功能面板：
  1. **AI改图**：改图模板（系统默认模版/БРЕНД ПРОВЕРЕН • ОРИГИНАЛ，即 AIRetouch 模板）逐张「编辑」。
  2. **智能处理图片**（含 图片翻译：翻译语言 中文→俄文/中文→英文/英文→俄文、不翻译商品主体开关、翻译套餐额度）。
  3. **智能消除水印**（限免，进入编辑器）。
  4. **视觉工坊**(New)：图片重绘（主图/文案语言俄语/生成模型 GPT Image 2.5·Flare/生成质量低/清晰度1K/图片比例3:4/预估消耗 30积分每张/补充要求）+ 智能换背景 + 图生套图。
- ERP 对应：media 模块 image_engine.py 已覆盖 改图模板 全部字段；图片翻译/重绘/换背景为增值项，可接现有 ai_image.py + LLM 视觉能力。

### 8.4 编辑页其它 AI 能力（复刻参考）
- **AI重写标题**：编辑页标题栏「AI重写：每日额度 1000/1000 + 增量包额度 + 充值」，产出走 AI重写对比 dialog（对比原文/新文，点「使用AI重写结果」落库）——即 AI 改标题有独立每日配额体系。
- 违禁词检测 + 一键清除违禁词（标题栏旁）。
- 类目模板：选择类目模板/管理模板/保存当前产品信息为新模板/应用模板（cat-tpl-select-dialog）。
- 变体表列含 视频封面/视频 一键同首行（与 ERP reverse.py 的 21845/21841 对应）。

### 8.5 视频生成结论
- 批量优化的「生成视频」= 幻灯片式（图片轮播 + 转场），AI 判定已有视频则跳过（「未加视频(已有视频)」）。
- bcserp 无独立前端视频制作流程暴露（无 ffmpeg 前端迹象），判定为后端服务合成或第三方 API；ERP 已有「AI 视频生成」弹窗雏形（素材图/预设比例/时长/转场/音乐/预览），后端用 ffmpeg 图片序列+渐变转场+配乐即可对齐，产物推 21841（描述视频）与 21845（视频封面）。

### 8.6 ratingOptimize/query 接口实测修正
- `POST /prod-api/system/userShop/ratingOptimize/query` body `{shopId, skus:[...]}` 返回按 sku 键控的**优化历史记录**：`{sku, optimizedAt, contentRatingBefore, contentRatingAfter, sessionId, optimizeType:"AI_BATCH", optTitle, optDescription, optRichContent, optImages, optVideo, optAttributes}`——可直接用于 ERP 的「优化状态列」展示与防重复优化判断。skus 传未优化过的 sku 时返回 `data:{}`（无历史，非报错）。

## 9. 第三轮深度复测（2026-11-22，ego space "bcserp-deep-research3"，round-01~27）
本轮在选定具体店铺（OZ-WPF-01，shopId 1841638）后，对**一个未优化商品**（AI-S-5721723082，SKU 6394849480，productId 7033635881，优化前评分 69.5）做了从点击开始到回写 Ozon 的**全链路抓包**，闭环确认如下。

### 9.1 弹窗 tooltip 全景（hover ? 图标原文）
- 积分额度：`积分低于50时将自动暂停优化剩余商品`
- 优化图片：`Ozon 内容评分建议 8 张图。勾选后：主图+附图已有 4～7 张时，基于原图进行 AI 改图将图片补齐至8张；少于 4 张或已满 8 张则跳过`
- 生成富内容：`无富内容时用商品图生成`
- 使用AI补全套图：`勾选后，主图+附图仅 1~3 张时会调用AI套图生成补齐图片；只有 0 张（无图）则无法生成`
- 8 个 checkbox 确认：优化商品标题（俄语）/优化商品描述（俄语）/智能补全特征属性/优化图片/生成视频/生成富内容/使用AI补全套图（默认不勾）/跳过已优化商品（默认勾）。
- 前置条件：顶部店铺筛选为「全部店铺」时弹窗打不开（toast「请先选择店铺」），必须先选具体店铺。

### 9.2 完整请求链路（8 步，全部实测 200）
1. `GET /prod-api/system/bcsPoint/gePoints`（开弹窗/开始前/结束后共 3 次）→ 本次 376→366，**消耗 10 积分**。
2. `GET /prod-api/system/ozonCollect/onlineDetail?productId=…&shopId=…` → 商品全量数据（与编辑页同源：title/sellPrice/oldPriceList/categoryName/goodsSkuList/sizeList/属性数组）。
3. **`POST /prod-api/system/userShop/ratingDetail`** body `{"shopId":1841638,"sku":6394849480}` → **评分体检器接口**，返回三组评分明细：
   ```json
   media 60分/weight45: [
     {"key":"media_video_or_video_cover","cost":40,"fulfilled":false,"improve_attributes":[21841,21845],"at_least":2},
     {"key":"media_images_1_2","cost":10,"fulfilled":false},
     {"key":"media_images_3_4","cost":30,"fulfilled":false},
     {"key":"media_images_5_7","cost":50,"fulfilled":false},
     {"key":"media_images_8plus","cost":60,"fulfilled":true}]
   text 50分/weight25: [
     {"key":"text_annotation_100_chars","cost":100,"fulfilled":false},
     {"key":"text_annotation_500_chars","cost":50,"fulfilled":false},
     {"key":"text_rich","cost":50,"fulfilled":true,"improve_attributes":[4191],"at_least":1}]
   other_attributes 100分/weight30: [
     {"key":"attr_15_50","cost":25,"fulfilled":false},
     {"key":"attr_50_70","cost":50,"fulfilled":false},
     {"key":"attr_70plus","cost":100,"fulfilled":true}]
   ```
   **前端拿它算缺口**：pending_attributes = 三组 improve_attributes 的并集（本例 = [21841视频,21845视频背景,4191简介]），AI 只补缺口，不重写已达标项。
4. `POST vision.bcserp.com/prod-api/vision/baiLian/ai/start`（7379 字符）：bizInput = product_info{title/category_id/type_id/images[8]/sku/offer_id} + known_facts（全部现有属性，含 4191 描述文本、11254 富内容完整 JSON、23171 标签等 19 项）+ pending_attributes（=第3步并集）+ rating_groups（=第3步原样三组）+ description_attr_id 4191 + optimize_flags（8 项与弹窗 checkbox 一一对应，含 forceRetouchImages/retouchTemplateId）→ sessionId。
5. `GET vision…/baiLian/ai/result/<sessionId>` 轮询约 16 次（5s 间隔）→ COMPLETED：optimized_name（俄语新标题，含品牌+规格）+ optimized_description（俄语，写入 4191）+ optimized_attributes（本例 []，视频/富内容由流水线另行产出）。
6. **视频生成实锤**：视频 mp4（2.2MB）由 vision 后端在 ai 流水线内合成 → `GET /prod-api/oss/sts/credentials?fileName=…_1_xqa9szvq.mp4&fileSize=2213692` 返回阿里云 OSS STS 临时凭证（bucket mjgdoss / endpoint oss-cn-hongkong.aliyuncs.com / objectKey ozon/prod/images/202611/22/…mp4 / domain oss.bcserp.com / callbackUrl /oss/sts/callback）→ 前端 `PUT` 直传 OSS。**前端不做视频合成，只负责上传**。
7. `POST /prod-api/system/ozonCollect/editOnlineProduct` 回写 Ozon：body（8000 字符）= shopIdsStr/sizeList/sellPrice/oldPriceList/goodsSkuList/title（AI 新标题）/categoryName + **content[] 属性数组（20 项）**——4191 替换为 optimized_description、11254 富内容原样保留、21841 新增视频 URL `https://oss.bcserp.com/ozon/...mp4`，其余属性（85品牌/9048/23171标签/11063/4958/5363/4382/11122/11123/4386/10096/10097/4384/22232海关编码/23536/4389/4082/4180/4497/9024货号）原样 merge + priceList/height/ossPath。
8. `POST /prod-api/system/userShop/ratingOptimize/query` body `{"shopId":…,"skus":[当前页全部 sku]}` → 按 sku 键控的优化历史：`{sku, optimizedAt, contentRatingBefore, contentRatingAfter(null，评分异步刷新), sessionId(null=纯属性补全无 AI 调用), optimizeType:"AI_BATCH", optTitle/optDescription/optRichContent/optImages/optVideo/optAttributes}`。

### 9.3 完成弹窗逐项说明 ↔ 缺口对应（实测确认）
「标题已改；描述已写；类目属性已满分；未补图(已有8张，已满8)；已加视频；富内容跳过(已有富内容)」
- 标题已改 ← resultJson.optimized_name
- 描述已写 ← 4191 替换
- 类目属性已满分 ← other_attributes 70%+ 已达标（无 pending 字典属性）
- 未补图 ← images 已满 8 张（tooltip 规则：4~7 补齐至 8；<4 或满 8 跳过）
- 已加视频 ← 21841 从无到有（media 组唯一硬缺口）
- 富内容跳过 ← 11254 已有富内容

### 9.4 第三轮新结论（修正/加固前文）
1. ratingDetail 是独立体检接口，与 ai/start 解耦——复刻时**体检器可完全本地实现**（规则固定三组），用 Ozon rating-by-sku 校准总分。
2. pending_attributes = improve_attributes 并集，**AI 只补缺口**——这是「不浪费积分/不重写达标项」的关键设计，ERP 必须照搬。
3. 视频在服务端合成、前端拿 STS 直传对象存储——ERP 用本地 ffmpeg 合成 + 现有七牛通道上传即可，无需 STS 层。
4. editOnlineProduct 回写 = merge 全量属性数组，**只改变化项**，与 ERP reverse.py submit_edit_data 完全同构。
5. 跳过逻辑在前端（已优化商品不发任何请求）；纯属性优化在属性已满时零请求零消耗但写优化历史（sessionId:null）。
6. 踩坑：店铺筛选「全部店铺」弹窗打不开；v-modal 残留拦截点击；hook 请求每条重复 3 次需去重；@ref 跨轮过期用 DOM click。
