# Ozon 官方 API 内容评级（Content Rating）调研结论

> 调研时间：2026-11-25。基于官方 seller API（api-seller.ozon.ru，Bearer api-key）实测 + 卖家网页前端（seller.ozonru.cn）content-rater 网关抓包。

## 1. 官方 Open API（可直连，ERP 已有能力覆盖）

### 1.1 POST /v1/product/rating-by-sku ✅ 实测可用
- 请求：`{"skus": [6455311859]}`（≤100 个，int 数组）
- 响应（与卖家后台「内容评级」弹窗同源，即 bcserp ratingDetail 的官方版）：
```json
{"products": [{
  "sku": 6455311859,
  "rating": 95.5,
  "groups": [
    {"key": "media", "name": "Медиа", "rating": 90, "weight": 45, "conditions": [
      {"key": "media_video_or_video_cover", "description": "Добавлена видео или видеообложка", "fulfilled": true,  "cost": 40},
      {"key": "media_images_1_2",           "description": "Добавлено от 1 до 2 изображений", "fulfilled": false, "cost": 10},
      {"key": "media_images_3_4",           "description": "Добавлено от 3 до 4 изображений", "fulfilled": false, "cost": 30},
      {"key": "media_images_5_7",           "description": "Добавлено от 5 до 7 изображений", "fulfilled": true,  "cost": 50},
      {"key": "media_images_8+",            "description": "Добавлено от 8 изображений",      "fulfilled": false, "cost": 60}],
     "improve_attributes": [{"id": 4195, "name": "图片"}], "improve_at_least": 1},
    {"key": "text", "name": "Текстовое описание", "rating": 100, "weight": 25, "conditions": [
      {"key": "text_annotation_100_chars", "description": "Аннотация более 100 знаков и до 500", "fulfilled": false, "cost": 100},
      {"key": "text_annotation_500_chars", "description": "Аннотация более 500 знаков",          "fulfilled": true,  "cost": 50},
      {"key": "text_rich",                 "description": "Заполнен Rich-контент",               "fulfilled": true,  "cost": 50}],
     "improve_attributes": [], "improve_at_least": 0},
    {"key": "other_attributes", "name": "Остальные атрибуты", "rating": 100, "weight": 30, "conditions": [
      {"key": "other__15_to_50_percent", "description": "Заполнено от 15% до 50% атрибутов", "fulfilled": false, "cost": 25},
      {"key": "other__50_to_70_percent", "description": "Заполнено от 50% до 70% атрибутов", "fulfilled": false, "cost": 50},
      {"key": "other_70_percent",        "description": "Заполнено от 70% атрибутов",        "fulfilled": true,  "cost": 100}],
     "improve_attributes": [], "improve_at_least": 0}
]}]}
```
- 注意：`skus` 必须是**主 SKU**（商品列表的 SKU 列，即产品内容里的主 SKU），不是 product_id；传 product_id 返回 `{"products": []}`。
- ERP 现状：`backend/erp/shared/ozon_client.py:509 get_product_content_ratings()` 已封装（`:100` 批量 100 个），online_products `sync-content-scores` 已在用（只存总分 rating，未存 groups 明细）。

### 1.2 其余官方端点探测结果（全部 404，官方 Open API 无这些）
- /v1/product/rating/history、/v1/product/rating-history、/v1/product/content-rating、/v1/product/content-rating/history、/v1/product/rating-by-sku/history、/v2/product/rating-by-sku → 404
- 推荐类：/v1/product/recommend-attributes、/v1/product/attribute-recommendations、/v1/product/attributes/recommendations、/v1/product/recommended-attributes、/v1/product/recommendation、/v1/product/content-recommendations、/v1/product/improve-content-attributes、/v1/product/improvement-recommendations、/v1/product/rating-improvements、/v1/product/content-rating-recommendations → 404
- **结论：官方 Open API 只有 `rating-by-sku` 一个内容评级端点**；「推荐（该补什么属性）」就藏在响应里的 `improve_attributes` + `improve_at_least`，没有独立推荐端点。

### 1.3 ERP 可复刻「三模块」明细
`rating-by-sku` 的 groups 即卖家后台弹窗的三模块：媒体(media, w45) / 特征与描述(text, w25) / 其它属性(other_attributes, w30)。
ERP 要展示三模块明细只需把 groups 存库/透传前端，不需要新 API。

## 2. 卖家网页前端 content-rater 网关（需网页登录态，非 Open API）

网页「内容评级」弹窗实际调用（POST https://seller.ozonru.cn，header 必须带 `x-o3-company-id: <company_id>` + `x-o3-app-name: seller-ui` + `x-app-type: sc` + `x-o3-language: zh-Hans` + `x-o3-page-type: products`，走 cookie 登录态）：

| 端点 | body | 作用 |
|---|---|---|
| /api/content-rater/rating/get-by-sku/v2 | `{"sku":["6467023676"]}` | 单商品评分明细（同 rating-by-sku 结构） |
| /api/content-rater/rating/get-average-by-category/v2 | `{"category_id":"43435756"}` | 类目平均分（弹窗里「该类目商品的平均评分」） |
| /api/content-rater/attribute-groups/get-by-category/v2 | `{"category_id":"43435756"}` | 类目→三模块属性分组（media/text/other 各含哪些属性 id） |
| /api/content-rater/rating/get-by-attributes/v2 | `{"category_id":"43435756","attributes":[{"id":"4191","value":"..."},...]}` | **模拟评分**：按假想属性数组预测评分——AI 优化后可先调它预检能拿几分 |
| /api/videos/get-by-items | - | 商品视频 |
| /api/get-generator-info | - | 生成器信息 |

- category_id 用的是网页内部 id（43435756），不是 Open API 的 description_category_id（17028733）；两套 id 不同。
- get-by-attributes/v2 响应实测：`{"rating":67,"groups":[...conditions/fulfilled/improve_attributes...]}` —— 传入优化后的属性数组即得预测分与剩余缺口。**这是 AI 批量优化闭环的预检利器**（省去「改完再等 5-10 分钟刷新」）。
- 网页版弹窗展示的「图片应是怎样 / 照片上传」等区块即按 get-by-sku 的 conditions 渲染。
- ERP 复刻价值：ERP 有自己的 api-key 走 Open API 已够；content-rater 网关只在需要「类目平均分」或「模拟预检」时用（需网页 cookie，不能服务器无人值守，仅适合本机 ERP 侧带登录态代理）。

## 3. 对「批量优化评分」适配的定稿结论

1. **体检器**：官方 `/v1/product/rating-by-sku` 一步到位（batch 100），三组 conditions+improve_attributes 全有 → ERP 体检规则表无需本地硬编码，直接吃官方响应；bcserp 的 ratingDetail 与它同构。
2. **只补缺口**：`improve_attributes` + `improve_at_least` 就是官方「推荐补什么」，pending_attributes = 三组 improve 并集（与 bcserp 实测一致）。
3. **优化后预检（可选增强）**：有网页登录态时可调 `/api/content-rater/rating/get-by-attributes/v2` 用优化后的属性数组预测分数，不满足再迭代；无登录态则改完等官方 rating-by-sku 刷新。
4. **无独立历史端点**：优化历史 ERP 自己存（score 前后对比），官方没有 rating history API。
5. ERP 侧改动点（对照 docs/bcserp-erp-comparison-findings.md fnd_4）：sync-content-scores 存 groups 明细列（JSON）→ 前端评分列点开弹窗复刻三模块明细 + improve 建议 → AI 优化模块（content_optimizer）按 improve_attributes 生成 pending。
