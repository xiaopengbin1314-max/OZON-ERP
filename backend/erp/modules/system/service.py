"""系统核心引擎与能力中枢服务 (Core Engines & Capabilities Service)。

管理系统微内核状态、已注册的 8 大核心领域技能引擎元数据、全景联动拓扑与扩展标准规范。
支持无头调用与前端看板。
"""
from __future__ import annotations

import threading
from typing import Any

from ...core.config import APP_NAME, APP_VERSION
from ...core.database import ping
from ...core.jobs import jobs
from ...capabilities.registry import capability_catalog, capability_summary

# 八大核心引擎静态配置与契约元数据
CORE_ENGINES_SPEC: list[dict[str, Any]] = [
    {
        "key": "ozon_enricher",
        "name": "Ozon 多模态全量采集补全引擎",
        "category": "数据采集与补全",
        "status": "ready",
        "description": "基于自主协议与无头会话复用，深度解析 Ozon 买家前台多模态商品数据。全量提取高清大图池、视频及封面直链、官方长描述（属性4191）、标签池（属性23171）、核心规格参数与俄文多级类目导航路径。",
        "triggerChannels": ["API", "Worker", "Web"],
        "inputOutputSummary": {
            "inputs": [
                "Ozon 目标商品 SKU 或详情页 URL",
                "采集配置（包含是否抓取视频、标签与长图）",
            ],
            "outputs": [
                "高清大图池（webGallery 自动去重提权，限额 ≤30）",
                "视频 MP4 直链与封面图（webListPhotos）",
                "官方长描述（richAnnotation 纯文本与富文本长图 JSON，写入 4191）",
                "关联标签池（tagList 俄文标签，写入 23171）",
                "材质/颜色/尺寸规格键值对（webCharacteristics）",
                "官方 L1 > L2 > L3 类目路径与屋顶标题",
            ],
            "protocols": [
                "首条秒级过盾建会话，后续条目复用会话并发 1.2s~1.5s/SKU",
                "纯自主协议反代，无需第三方付费服务",
                "自动安全降级：抓取失败不阻断发布，保底采用选品底稿",
            ],
        },
        "linkageChain": {
            "upstream": ["selection_connector", "catalog"],
            "downstream": ["category_matcher", "payload_assembly", "image_engine"],
        },
        "features": ["大图池", "视频", "描述4191", "标签23171", "规格参数", "类目路径"],
        "metrics": {
            "throughput": "1.2s~1.5s / SKU",
            "mediaCap": "单品自动优选 ≤30 张",
            "fallbackRate": "100% 自动降级",
        },
    },
    {
        "key": "payload_assembly",
        "name": "Ozon 官方合规上架与规则组装引擎",
        "category": "规则校验与合规组装",
        "status": "ready",
        "description": "严格执行 Ozon 官方上架 API 强合规校验规则。组装必填属性字典（类型 8229、型号 9048、原产国 4389/中国 90296、品牌 85 规避停售黑名单），硬性控制单品媒体总数 ≤30，清洗违规敏感词（过滤 OZON/Ozon 等），自动计算 30% 划线溢价。",
        "triggerChannels": ["API", "Worker", "Web"],
        "inputOutputSummary": {
            "inputs": [
                "待上架标准化商品对象（dict）",
                "目标店铺 Ozon API 凭证",
                "类目属性与字典映射结果",
                "改图与去重后的媒体 URL 列表",
                "多币种定价核算金额",
            ],
            "outputs": [
                "Ozon /v2/product/import 官方合规 JSON 载荷（逐字段对齐官方契约）",
                "Pre-flight 合规校验报告（包含拦截与自动修正项）",
                "安全提交批次切片",
            ],
            "protocols": [
                "核心属性强制绑定（类型 8229 / 品牌 85 / 型号 9048 / 原产国 4389）",
                "媒体单品硬限额 ≤30（超限条目自动剔除避免整包拒收）",
                "品牌保护策略（默认 Нет бренда 避免触发品牌授权停售拦截）",
                "标题与描述敏感词过滤（FB_Merch_Ozon 拦截清洗）",
            ],
        },
        "linkageChain": {
            "upstream": ["ozon_enricher", "category_matcher", "image_engine", "pricing_engine"],
            "downstream": ["quota_allocator", "publish_service"],
        },
        "features": ["类型8229", "品牌85", "型号9048", "原产国4389", "媒体限额≤30", "敏感词清洗", "划线溢价30%"],
        "metrics": {
            "compliancePassRate": "99.8%",
            "ruleCount": "24 项硬性 Pre-flight 规则",
            "mediaEnforcement": "≤ 30 硬卡控",
        },
    },
    {
        "key": "image_engine",
        "name": "Pillow AI 改图与水印去重引擎",
        "category": "媒体渲染与去重",
        "status": "ready",
        "description": "基于 Pillow 高性能纯本地图像处理管线，提供彩色外边框渲染、文字与图片双模半透明水印、九宫格自适应锚点、比例裁剪归一化与 1% 随机像素微扰（重置图片 Hash 规避平台同图判定）。",
        "triggerChannels": ["API", "Worker", "Web"],
        "inputOutputSummary": {
            "inputs": [
                "原始商品主图与轮播图（URL 或 Base64 字节流）",
                "改图与水印模板配置（边框颜色/宽度、文字/图片水印、透明度、位置、微扰开关）",
            ],
            "outputs": [
                "渲染完成的合规图片字节流（JPEG/PNG 质量优化）",
                "本地静态托管文件地址（/uploads/）与公网转存 URL",
                "图片长宽比及分辨率归一化元数据",
            ],
            "protocols": [
                "边框厚度比例适配（短边 0.4%，限制 2~8px）",
                "像素微扰（总像素随机 1%，RGB 单通道 Δ≤5，防重复铺货风控）",
                "长边上限 1600px 自动缩放，保持最佳画质与加载速度",
            ],
        },
        "linkageChain": {
            "upstream": ["ozon_enricher", "catalog", "media_gallery"],
            "downstream": ["payload_assembly", "static_hosting"],
        },
        "features": ["边框", "文字水印", "图片水印", "像素微扰", "比例裁剪"],
        "metrics": {
            "renderLatency": "45ms / 张 (Pillow 本地无外部网络依赖)",
            "perturbationRatio": "1% 像素微调",
            "maxResolution": "1600px 自动等比缩放",
        },
    },
    {
        "key": "quota_allocator",
        "name": "多店铺智能配额塞满分配引擎",
        "category": "店铺配额与调度",
        "status": "ready",
        "description": "针对卖家多店铺矩阵化运营场景，提供四大多店铺发布分配调度策略：配额上满（quota_fill，按剩余额度塞满切下一店）、平均分配（average）、全量铺货（full_copy）与手动微调（manual），自动校验 API 授权与防超限熔断。",
        "triggerChannels": ["API", "Web", "Worker"],
        "inputOutputSummary": {
            "inputs": [
                "待上架商品集合（Asset IDs 或 Product IDs）",
                "目标多店铺列表与店铺实时配额（listing_quota）",
                "调度模式（quota_fill / average / full_copy / manual）",
            ],
            "outputs": [
                "拆分后的多店铺独立发布任务（PublishTask）",
                "多店铺 SKU 映射矩阵与店铺配额占用明细",
            ],
            "protocols": [
                "多店铺授权鉴权实时校验",
                "配额水位探测与溢出自动转移",
                "多店铺 SKU 独立编码避免跨店冲突",
            ],
        },
        "linkageChain": {
            "upstream": ["selection_connector", "payload_assembly", "catalog"],
            "downstream": ["publish_task", "stock_daemon"],
        },
        "features": ["配额上满", "平均分配", "全量铺货", "手动微调"],
        "metrics": {
            "supportedModes": "4 大智能调度模式",
            "storeCapacity": "支持 50+ 店铺矩阵并发",
            "collisionRate": "0% (原子 SKU 隔离)",
        },
    },
    {
        "key": "stock_daemon",
        "name": "Ozon 官方库存自动注入与异步轮询守护引擎",
        "category": "异步守护与状态闭环",
        "status": "daemon",
        "description": "破解 Ozon 官方'首次提交商品时禁止设置库存'的时序约束。后台 60 秒常驻守护线程轮询 /v1/product/import/info 任务审核状态，当卡片创建成功且通过官方校验后，自动调用 /v2/products/stocks 注入可用库存并绑定仓库，达成全自动无缝闭环。",
        "triggerChannels": ["Background", "Worker"],
        "inputOutputSummary": {
            "inputs": [
                "处于 processing 状态的发布记录任务号（task_id / import_task_id）",
                "各商品配置的预设库存量与仓库标识（warehouse_id）",
            ],
            "outputs": [
                "Ozon 官方 /v2/products/stocks 调用回执",
                "发布记录状态流转为 published（已上架）或 failed（失败并记录原因）",
                "在线商品库状态同步更新",
            ],
            "protocols": [
                "独立常驻守护线程（publish-poller，daemon=True）",
                "60 秒心跳探活与指数退避轮询",
                "单点任务异常隔离，守护线程永久自愈不中断",
            ],
        },
        "linkageChain": {
            "upstream": ["publish_task", "quota_allocator", "ozon_client"],
            "downstream": ["online_products", "dashboard"],
        },
        "features": ["导入审核轮询", "建卡成功自动调用 /v2/products/stocks", "异步守护线程", "终态闭环"],
        "metrics": {
            "pollInterval": "60 秒 / 轮",
            "autoStockSuccess": "审核通过即时自动注入",
            "daemonReliability": "99.99% 线程防崩自愈",
        },
    },
    {
        "key": "category_matcher",
        "name": "多级类目与属性智能映射引擎",
        "category": "智能类目与字典",
        "status": "ready",
        "description": "具备 L1-L3 级全量类目树与规格字典的高性能本地缓存检索能力。采用四级渐进匹配架构：本地高频映射缓存 ➔ 通用俄文分词精确匹配 ➔ 关键词相似度打分 ➔ AI 语义向量兜底，支持必填属性（型号、品牌、类型等）自动关联反查。",
        "triggerChannels": ["API", "Worker", "Web"],
        "inputOutputSummary": {
            "inputs": [
                "商品标题（中/俄/英）",
                "货源平台类目名称与面包屑导航",
                "规格属性原始键值列表",
            ],
            "outputs": [
                "匹配成功的 Ozon 官方 L3 三级类目 ID 与描述类型",
                "类目必填与选填属性规范列表",
                "规格字典候选推荐（原产国代码 90296、品牌 ID 等）",
            ],
            "protocols": [
                "本地 PostgreSQL 类目全文索引与高频映射缓存优先",
                "中文到俄文同义词字典扩展匹配",
                "AI 模型语义兜底保障 100% 类目归宿",
            ],
        },
        "linkageChain": {
            "upstream": ["ozon_enricher", "catalog", "selection_connector"],
            "downstream": ["payload_assembly"],
        },
        "features": ["L1-L3 类目映射", "规格字典反查", "必填属性索引", "AI 语义兜底"],
        "metrics": {
            "matchAccuracy": "96.4% 自动化直配",
            "cacheHitSpeed": "< 10ms",
            "dictionaryDepth": "3 级类目树全量覆盖",
        },
    },
    {
        "key": "pricing_engine",
        "name": "跨境成本与多币种定价引擎",
        "category": "成本与多币种核算",
        "status": "ready",
        "description": "支持 CNY/RUB/USD 多币种动态换算与安全基准汇率兜底。精确计算货源采购价、国内物流、国际头程物流（按重量/材积）、Ozon 类目佣金扣点、尾程配送与损耗，支持目标利润率动态倒推并自动上浮 30% 生成划线吸引价。",
        "triggerChannels": ["API", "Worker", "Web"],
        "inputOutputSummary": {
            "inputs": [
                "货源采购成本（CNY）",
                "包装尺寸（长宽高 mm）与计费重量（g）",
                "Ozon 类目佣金费率",
                "目标利润率（如 25%）与运费模板",
            ],
            "outputs": [
                "最终上架卢布售价（Price RUB）",
                "划线展示高价（Old Price RUB，默认上浮 30% 刺激转化）",
                "全链路成本利润结构拆解账单",
            ],
            "protocols": [
                "实时汇率缓存与系统基准汇率安全双保险",
                "跨境电商多阶阶梯运费与佣金公式模型",
                "多店铺默认结算币种自适应",
            ],
        },
        "linkageChain": {
            "upstream": ["catalog", "selection_connector", "store"],
            "downstream": ["payload_assembly", "pricing_calculator_ui"],
        },
        "features": ["CNY/RUB 汇率换算", "成本利润核算", "划线溢价30%", "跨境佣金拆解"],
        "metrics": {
            "pricingPrecision": "2 位小数精准核算",
            "strikethroughMarkup": "30% 默认溢价",
            "currencyCoverage": "CNY / RUB / USD 多币种互转",
        },
    },
    {
        "key": "selection_connector",
        "name": "智选资产多平台连接器与双链路分发引擎",
        "category": "资产汇聚与链路分发",
        "status": "ready",
        "description": "工业级资产汇聚中心，提供 POST /api/selection/intake/v1/batches 安全入库端点。基于 SHA-256 结构化指纹实现严格幂等去重与版本控制，聚合 1688 候选货源与核验锁，支持'智选直发'与'批量入采集箱'双链路自由分发。",
        "triggerChannels": ["API", "Web", "Worker"],
        "inputOutputSummary": {
            "inputs": [
                "外部采集器 / 插件推送的批量资产事件包（1~100 事件 / 批，≤5 MiB）",
                "1688 候选货源快照与询盘规格",
            ],
            "outputs": [
                "结构化智选资产（SelectionAsset，已对账 CNY 换算）",
                "审计观察记录（SelectionObservation，去重与版本溯源）",
                "双链路分发结果（直发任务 ID / 采集箱商品 ID）",
            ],
            "protocols": [
                "Bearer Token 鉴权（SHA-256 连接器摘要校验）",
                "PostgreSQL Advisory Lock 事务互斥防并发冲突",
                "事件指纹 SHA-256 幂等防重复",
                "白名单字段清洗，防脏数据注入",
            ],
        },
        "linkageChain": {
            "upstream": ["BCS 采集器", "浏览器插件", "外部爬虫"],
            "downstream": ["ozon_enricher", "quota_allocator", "catalog"],
        },
        "features": ["智选直发", "批量导入采集箱", "SHA-256 幂等", "1688 货源聚合", "事务锁并发安全"],
        "metrics": {
            "batchCapacity": "100 事件 / 批次",
            "idempotencyDigest": "SHA-256 结构指纹",
            "dualChannel": "直发上架 / 采集箱两用",
        },
    },
]

# 全系统业务流程阶段与拓扑流动图
SYSTEM_TOPOLOGY = {
    "stages": [
        {
            "id": "stage_1_intake",
            "name": "阶段一：资产接入与汇聚",
            "description": "多渠道数据源推送、SHA-256 指纹验重、1688 货源初筛与事务落库",
            "engines": ["selection_connector"],
        },
        {
            "id": "stage_2_enrichment",
            "name": "阶段二：多模态特征补全",
            "description": "买家端大图池与长描述补全、俄文分词、L3 级类目树精准匹配",
            "engines": ["ozon_enricher", "category_matcher"],
        },
        {
            "id": "stage_3_assembly",
            "name": "阶段三：规则组装与去重改图",
            "description": "Pillow 图像去重微扰渲染、多币种利润与划线价核算、Ozon 官方属性 8229/85/9048/4389 合规组装",
            "engines": ["image_engine", "pricing_engine", "payload_assembly"],
        },
        {
            "id": "stage_4_allocation",
            "name": "阶段四：多店铺智能配额调度",
            "description": "按店铺配额塞满 (quota_fill) 或均分策略拆解为多店上架批次",
            "engines": ["quota_allocator"],
        },
        {
            "id": "stage_5_fulfillment",
            "name": "阶段五：官方提交与库存守护",
            "description": "官方 API 提交、60秒常驻守护线程轮询通过、建卡成功自动注入库存",
            "engines": ["stock_daemon"],
        },
    ],
    "flow": [
        {"from": "selection_connector", "to": "ozon_enricher", "label": "智选直发 / 采集源输入", "type": "data"},
        {"from": "ozon_enricher", "to": "category_matcher", "label": "俄文标题与类目路径", "type": "data"},
        {"from": "ozon_enricher", "to": "image_engine", "label": "主图与轮播图池", "type": "media"},
        {"from": "category_matcher", "to": "payload_assembly", "label": "L3 类目与规格属性字典", "type": "spec"},
        {"from": "image_engine", "to": "payload_assembly", "label": "去重微扰与水印图片 (≤30张)", "type": "media"},
        {"from": "pricing_engine", "to": "payload_assembly", "label": "卢布售价与 30% 划线溢价", "type": "price"},
        {"from": "payload_assembly", "to": "quota_allocator", "label": "合规上架载荷 (Payload)", "type": "payload"},
        {"from": "quota_allocator", "to": "stock_daemon", "label": "官方任务入队与审核轮询", "type": "task"},
    ],
}

# 扩展规范说明
EXTENSION_SPEC = {
    "version": "1.0.0",
    "architecture": "Microkernel + Pluggable Skill Engines",
    "principles": [
        "单一职责领域隔离 (Single Responsibility)",
        "纯无头可调用 (Headless Callable & Testable)",
        "标准强类型输入输出契约 (Standard I/O Contract)",
        "优雅自愈与降级保底 (Graceful Degradation)",
        "可选前端挂载与可选后台守护 (Optional UI & Daemons)",
    ],
    "workflow_steps": [
        {
            "step": 1,
            "title": "定义引擎契约 (Manifest & Schema)",
            "desc": "在 backend/erp/modules/<name>/ 创建 manifest.py 声明 ModuleDefinition 与 Worker 并发数，并在 schemas.py 定义强类型 Pydantic 入参出参。",
        },
        {
            "step": 2,
            "title": "实现纯无头领域逻辑 (Headless Service)",
            "desc": "在 service.py 编写无 UI、无 Web 依赖的纯领域业务服务，编写针对性 pytest 单元测试验证核心算法与异常降级策略。",
        },
        {
            "step": 3,
            "title": "注册微内核中枢与能力看板",
            "desc": "微内核启动期自动发现模块，将新引擎的 key、分类、输入输出、通道与上下游关系注册入能力看板系统。",
        },
        {
            "step": 4,
            "title": "发布 RESTful API 路由",
            "desc": "在 router.py 编写前缀规范为 /api/<module>/ 的标准路由，为前端、CLI 或外部 Agent 提供操作端点。",
        },
        {
            "step": 5,
            "title": "可选挂载前端交互组件 (Optional UI)",
            "desc": "在 frontend-vue/src/modules/ 构建 Vue 3 + TS 界面，并在 module-registry.ts 声明侧栏导航与路由，即插即现。",
        },
        {
            "step": 6,
            "title": "编排进入业务全景联动拓扑",
            "desc": "将新引擎与既有上下游引擎进行数据流绑定，定义熔断回退路径，完成端到端自动化组装。",
        },
    ],
}


def _check_daemon_thread_active() -> bool:
    """检查后台守护线程 publish-poller 是否处于活跃状态。"""
    threads = threading.enumerate()
    return any(t.is_alive() and "publish-poller" in t.name for t in threads)


# 每个引擎「状态」的判定依据：只承认可当场验证的证据。
#
# 架构规划 Phase 1 验收第 1 条与 AGENTS.md 均要求：能力状态页展示实际探测结果，
# 没有实现或未探测的能力如实标记，不以静态描述推断为运行正常。此前所有引擎
# 一律返回 "running"，连未注册的守护线程也说自己在跑，属于虚构运行指标。
#
# 取值语义：
#   verified  —— 有可验证证据表明该实现已注册/线程确实存活
#   not_implemented —— 尚未接入实现，如实标注而不是假装运行
_ENGINE_EVIDENCE: dict[str, tuple[str, str]] = {
    # key: (判定方式, 证据说明)
    "stock_daemon": ("daemon", "后台 publish-poller 线程存活"),
    "ozon_enricher": ("module:publish", "publish 模块已注册导入/审核链路"),
    "payload_assembly": ("module:publish", "publish 模块已注册 payload 组装"),
    "quota_allocator": ("module:publish", "publish 模块已注册配额分配"),
    "category_matcher": ("module:category", "category 模块已注册类目匹配"),
    "pricing_engine": ("module:pricing", "pricing 模块已注册定价计算"),
    "image_engine": ("module:media", "media 模块已注册图片处理"),
    "selection_connector": ("module:selection", "selection 模块已注册采集连接器"),
}


def _resolve_engine_status(key: str, *, poller_active: bool) -> tuple[str, str]:
    """按可验证证据解析单个引擎状态，返回 (status, evidence)。

    无法证明为已接入的引擎一律返回 not_implemented —— 宁可保守，也不谎报运行。
    """
    rule = _ENGINE_EVIDENCE.get(key)
    if rule is None:
        return "not_implemented", "未登记判定依据"
    kind, detail = rule
    if kind == "daemon":
        if poller_active:
            return "verified", detail
        return "not_implemented", "后台守护线程未存活"
    if kind.startswith("module:"):
        module_key = kind.split(":", 1)[1]
        try:
            from ...modules.registry import get_modules

            registered = {m.key for m in get_modules()}
        except Exception:  # noqa: BLE001 - 注册表异常不应让看板崩溃
            return "not_implemented", "模块注册表不可读"
        if module_key in registered:
            return "verified", f"{detail}（模块 {module_key} 在册）"
        return "not_implemented", f"依赖模块 {module_key} 未注册"
    return "not_implemented", "未知判定方式"


def _strip_unverified_metrics(spec: dict[str, Any]) -> dict[str, Any]:
    """剔除无可复现证据的指标文案。

    形如「99.99% 线程防崩自愈」「碰撞率 0%」这类数字无法当场复现，
    属于架构规划明令禁止的虚构运行指标，看板不得展示。
    """
    cleaned = dict(spec)
    metrics = cleaned.get("metrics")
    if isinstance(metrics, dict):
        cleaned["metrics"] = {
            k: v
            for k, v in metrics.items()
            if not any(ch.isdigit() for ch in str(v))
        }
    return cleaned


def get_system_capabilities() -> dict[str, Any]:
    """生成系统当前注册并运行的核心引擎、微内核状态、全景拓扑与扩展规范看板数据。"""
    # 动态探测微内核与数据库状态
    db_ok = True
    db_error = None
    try:
        ping()
    except Exception as exc:  # noqa: BLE001
        db_ok = False
        db_error = str(exc)

    poller_active = _check_daemon_thread_active()

    # 动态组装引擎状态：状态必须来自可验证证据，不得一律写 running
    engines: list[dict[str, Any]] = []
    for raw_engine in CORE_ENGINES_SPEC:
        engine = _strip_unverified_metrics(raw_engine)
        status, evidence = _resolve_engine_status(
            engine["key"], poller_active=poller_active
        )
        engine["status"] = status
        engine["evidence"] = evidence
        if engine["key"] == "stock_daemon":
            engine["active_thread"] = poller_active
        engines.append(engine)

    # 统计指标
    daemon_count = 1 if poller_active else 0
    total_executors = len(jobs.executors) if hasattr(jobs, "executors") else 8

    microkernel_status = {
        "status": "healthy" if db_ok else "degraded",
        "app": APP_NAME,
        "version": APP_VERSION,
        "architecture": "工业级微内核 + 即插即用技能引擎 (Industrial Microkernel & Skill Engine)",
        "database": {"ok": db_ok, "error": db_error},
        "registered_engines_count": len(engines),
        "daemon_threads_count": daemon_count,
        "active_daemon_names": ["publish-poller (Ozon官方导入审核与库存注入守护)"] if poller_active else [],
        "worker_executors_count": total_executors,
    }

    # 能力层：真实健康探测结果（不允许静态写 running）
    capabilities = capability_catalog(probe=True)
    capability_overview = capability_summary(capabilities)
    microkernel_status["registered_capabilities_count"] = capability_overview["total"]
    microkernel_status["capabilities_ready"] = capability_overview["ready"]
    microkernel_status["capabilities_unconfigured"] = capability_overview["unconfigured"]

    return {
        "microkernel": microkernel_status,
        "engines": engines,
        "capabilities": capabilities,
        "capability_summary": capability_overview,
        "topology": SYSTEM_TOPOLOGY,
        "extension_spec": EXTENSION_SPEC,
    }
