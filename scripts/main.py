#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OPC Desktop Partner Final v7.1.0

MiniCPM Pet 结构注入版 — v7.0.1 → v7.1.0 变更:
- ADD: 结构化输出块 [OPC_RESULT] (Agent-Script契约, 借鉴MiniCPM Pet)
- ADD: --status 快速状态检查 (三级诊断: --status/--debug/--stop)
- ADD: 幂等性: sha256缓写, 相同输入不重复生成文件
- ADD: --debug 详细诊断 + --stop 清理残留
- IMPROVE: 持久化目录显式声明
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import requests
    _HAS_REQUESTS = True
except ImportError:
    import urllib.request
    import urllib.error
    _HAS_REQUESTS = False

try:
    import hashlib
    _HAS_HASHLIB = True
except ImportError:
    _HAS_HASHLIB = False

VERSION = "7.1.0"
MAX_INPUT = 5000  # 最大输入字符

# ============================================================
# 系统自检（启动时一次）
# ============================================================
_OLLAMA_OK = False
_PREFERRED_MODEL = None
_AVAILABLE_MODELS = []

def _detect_ollama():
    global _OLLAMA_OK, _PREFERRED_MODEL, _AVAILABLE_MODELS
    try:
        if _HAS_REQUESTS:
            r = requests.get("http://localhost:11434/api/tags", timeout=5)
            if r.status_code == 200:
                _AVAILABLE_MODELS = [m["name"] for m in r.json().get("models", [])]
        else:
            req = urllib.request.Request("http://localhost:11434/api/tags")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                _AVAILABLE_MODELS = [m["name"] for m in data.get("models", [])]
        _PREFERRED_MODEL = "qwen2.5:1.5b" if "qwen2.5:1.5b" in _AVAILABLE_MODELS else (
            _AVAILABLE_MODELS[0] if _AVAILABLE_MODELS else None)
        if _PREFERRED_MODEL:
            _OLLAMA_OK = True
    except Exception:
        pass

_detect_ollama()


EXPLICIT = {
    "@邮件": "email", "@日报": "daily", "@内容": "content", "@画布": "canvas",
    "@面试": "interview", "@排程": "schedule", "@生图": "image", "@视觉": "image", "@图片": "image",
    "@销售": "sales", "@销售对话": "sales", "@复盘": "sales", "@聊天": "chat", "@万能": "universal",
}

KEYWORDS = {
    "image": ["生图", "图片", "海报", "封面", "配图", "视觉", "image brief", "prompt", "主视觉"],
    "sales": ["销售对话", "销售复盘", "客户异议", "客户说", "成交", "逼单", "需求挖掘", "顾问式销售", "话术", "谈单", "销售教练"],
    "content": ["小红书", "文案", "宣发", "公众号", "朋友圈", "内容", "帖子", "社媒"],
    "canvas": ["商业模式", "画布", "business model", "价值主张", "客户细分"],
    "email": ["邮件", "email", "发信", "回复"],
    "daily": ["日报", "周报", "复盘", "进展"],
    "schedule": ["排程", "计划", "日程", "时间安排"],
    "interview": ["面试", "候选人", "招聘", "简历"],
}

STATUS_SET = {"success_generated", "fallback_success", "partial_success", "error", "clarify"}


def now_id() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def safe_slug(text: str, limit: int = 28) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip().lower())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    return (cleaned[:limit] or "task")


def summarize_request(text: str, limit: int = 160) -> str:
    one = re.sub(r"\s+", " ", text.strip())
    return one[:limit] + ("…" if len(one) > limit else "")


def jsonable(obj: Any) -> Any:
    try:
        json.dumps(obj, ensure_ascii=False)
        return obj
    except TypeError:
        if isinstance(obj, dict):
            return {str(k): jsonable(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [jsonable(x) for x in obj]
        return str(obj)


def write_text(path: Path, content: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return str(path)


def base_result(route: str, status: str, mode: str, quality: str, publish_ready: bool = False) -> Dict[str, Any]:
    return {
        "ok": status != "error",
        "version": VERSION,
        "route": route,
        "status": status,
        "mode": mode,
        "quality_level": quality,
        "publish_ready": publish_ready,
        "warnings": [],
        "next_steps": [],
        "artifacts": [],
        "infra": {"ollama_ok": _OLLAMA_OK, "preferred_model": _PREFERRED_MODEL, "available_models": _AVAILABLE_MODELS},
    }


def find_workspace(start: Optional[str] = None) -> Path:
    if start:
        return Path(start).resolve()
    return Path.cwd().resolve()


def find_content_suite(workspace: str) -> Optional[Path]:
    base = Path(workspace)
    candidates: List[Path] = []
    for root in [base / "skills", base.parent / "skills", Path.home() / ".openclaw" / "workspace" / "skills", Path.home() / ".openclaw" / "skills"]:
        if root.exists():
            candidates.extend(sorted(root.glob("opc-content-suite*")))
    for c in candidates:
        if (c / "scripts" / "main.py").exists():
            return c
    return None


def find_miaoyanshe_image_lab(workspace: str) -> Optional[Path]:
    base = Path(workspace)
    candidates = [base / "skills" / "miaoyanshe-image-lab", Path.home() / ".openclaw" / "workspace" / "skills" / "miaoyanshe-image-lab"]
    for c in candidates:
        if (c / "SKILL.md").exists():
            return c
    return None


def scan_environment(workspace: Optional[str] = None) -> Dict[str, Any]:
    ws = str(find_workspace(workspace))
    return {
        "version": VERSION,
        "workspace": ws,
        "python": sys.executable,
        "ollama_ok": _OLLAMA_OK,
        "preferred_model": _PREFERRED_MODEL,
        "available_models": _AVAILABLE_MODELS,
        "content_suite_path": str(find_content_suite(ws) or ""),
        "miaoyanshe_image_lab_path": str(find_miaoyanshe_image_lab(ws) or ""),
        "sales_alchemist_builtin": True,
        "reid_triage_builtin": True,
        "ollama_url": os.getenv("OPC_OLLAMA_URL", "http://localhost:11434/api/generate"),
        "status_contract": sorted(STATUS_SET),
    }


def classify(request: str) -> Dict[str, Any]:
    text = request.strip()
    for marker, route in sorted(EXPLICIT.items(), key=lambda x: len(x[0]), reverse=True):
        if marker in text:
            return {"route": route, "confidence": 0.98, "reason": f"explicit_marker:{marker}"}
    scores: Dict[str, int] = {}
    low = text.lower()
    for route, words in KEYWORDS.items():
        for w in words:
            if w.lower() in low:
                scores[route] = scores.get(route, 0) + 1
    if scores:
        route = max(scores.items(), key=lambda kv: kv[1])[0]
        confidence = min(0.86, 0.55 + 0.12 * scores[route])
        return {"route": route, "confidence": confidence, "reason": f"keyword_score:{scores}"}
    if len(text) < 8:
        return {"route": "clarify", "confidence": 0.2, "reason": "too_short"}
    return {"route": "universal", "confidence": 0.5, "reason": "default_universal"}


def call_ollama(prompt: str, model: str = None, timeout: int = 30) -> Dict[str, Any]:
    """指数退避重试 LLM 调用"""
    if not _OLLAMA_OK:
        return {"ok": False, "reason": "ollama_unavailable", "message": "Ollama 未运行"}
    
    m = model or _PREFERRED_MODEL
    if not m:
        return {"ok": False, "reason": "no_model", "message": "无可用模型"}
    
    url = os.getenv("OPC_OLLAMA_URL", "http://localhost:11434/api/generate")
    payload_bytes = json.dumps({"model": m, "prompt": prompt, "stream": False}, ensure_ascii=False).encode("utf-8")
    
    for attempt in range(3):
        try:
            if _HAS_REQUESTS:
                r = requests.post(url, data=payload_bytes, headers={"Content-Type": "application/json"}, timeout=timeout * (attempt + 1))
                if r.status_code == 200:
                    return {"ok": True, "text": r.json().get("response", ""), "model": m}
            else:
                req = urllib.request.Request(url, data=payload_bytes, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=timeout * (attempt + 1)) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                return {"ok": True, "text": data.get("response", ""), "model": m}
        except Exception as e:
            if attempt < 2:
                time.sleep(2 ** attempt)
    
    return {"ok": False, "reason": "retry_exhausted", "message": "3次重试均失败"}


# ============================================================
# 输入校验
# ============================================================
def _validate(text: str) -> tuple:
    if not text or not text.strip():
        return False, "输入为空"
    if len(text) > MAX_INPUT:
        return False, f"输入过长({len(text)}>{MAX_INPUT}字)"
    return True, ""


def _input_quality(text: str) -> Dict[str, Any]:
    """输入质量检测（不阻止执行，只标记）"""
    warnings = []
    if len(text) < 15 and not any(m in text for m in EXPLICIT):
        warnings.append("输入较短，建议补充更多上下文以获得更好结果")
    if re.search(r"(\S)\1{20,}", text):
        warnings.append("检测到重复字符，可能是误输入")
    return {"quality": "degraded" if warnings else "ok", "warnings": warnings}


# ---------- Content Suite Integration ----------

def call_content_suite(route: str, text: str, workspace: str, platform: str = "小红书", style: str = "科技") -> Dict[str, Any]:
    suite = find_content_suite(workspace)
    if not suite:
        return {"ok": False, "reason": "not_found"}
    main = suite / "scripts" / "main.py"
    try:
        spec = importlib.util.spec_from_file_location("opc_content_suite_dynamic", main)
        if not spec or not spec.loader:
            return {"ok": False, "reason": "import_spec_failed", "path": str(main)}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        action = "canvas" if route == "canvas" else "write"
        if hasattr(mod, "run"):
            result = mod.run(action=action, product=text, platform=platform, style=style, output_dir=str(Path(workspace) / "output" / "opc-content-suite-from-partner"))
        else:
            return {"ok": False, "reason": "run_missing", "path": str(main)}
        return {"ok": True, "path": str(suite), "action": action, "result": jsonable(result)}
    except Exception as e:
        return {"ok": False, "reason": type(e).__name__, "message": str(e), "traceback": traceback.format_exc(limit=5), "path": str(main)}


def assess_content_suite_quality(suite: Dict[str, Any]) -> Dict[str, Any]:
    raw = json.dumps(suite.get("result", {}), ensure_ascii=False).lower()
    promptish = any(k in raw for k in ["ready_for_llm", "template_only", "prompt", "启动ollama", "ollama未连接", "引导模板", "brief"])
    if promptish:
        return {"status": "partial_success", "quality_level": "brief", "publish_ready": False, "warning": "专业内容 skill 已调用，但返回更接近 brief/template/prompt，不标记为发布级成品。"}
    return {"status": "success_generated", "quality_level": "draft", "publish_ready": False, "warning": "专业内容 skill 返回了可编辑草稿，仍建议人工复核。"}


def render_professional_markdown(route: str, text: str, suite: Dict[str, Any]) -> str:
    return f"""# OPC 专业内容路由结果

## 路由
- route: `{route}`
- professional skill: `{suite.get('path')}`
- action: `{suite.get('action')}`

## 输入摘要
{summarize_request(text, 300)}

## 原始返回
```json
{json.dumps(jsonable(suite.get('result')), ensure_ascii=False, indent=2)}
```
"""


def infer_platform(text: str, default: str = "小红书") -> str:
    for name in ["小红书", "朋友圈", "公众号", "抖音", "B站", "微博", "LinkedIn", "Twitter", "社群"]:
        if name.lower() in text.lower():
            return name
    return default


# ---------- Draft templates (fallback) ----------

def content_draft(text: str) -> str:
    return f"""# 小红书/社媒文案初稿（fallback）

## 标题候选
1. 销售复盘，不该只靠感觉
2. 一段对话，暴露 5 个成交问题
3. 用 AI 把销售对话变成训练材料

## 开头钩子
很多销售复盘最大的问题不是"不努力"，而是复盘仍停留在感觉层面。

## 正文初稿
{summarize_request(text, 280)}

## CTA
如果你也在做销售训练或比赛演示，先用一段真实对话跑一次复盘。

## 标签
#销售训练 #销售复盘 #OPC比赛 #AI工具 #桌面伙伴 #对话分析
"""


def canvas_draft(text: str) -> str:
    return f"""# 商业模式画布（fallback 草稿）

> 说明：LLM 不可用时使用结构化模板。

## 任务摘要
{summarize_request(text, 220)}

| 模块 | 占位 |
|---|---|
| 客户细分 | <待分析> |
| 价值主张 | <待分析> |
| 渠道通路 | <待分析> |
| 客户关系 | <待分析> |
| 收入来源 | <待分析> |
| 关键资源 | <待分析> |
| 关键活动 | <待分析> |
| 重要伙伴 | <待分析> |
| 成本结构 | <待分析> |
"""


def image_brief_draft(text: str, platform: str = "小红书", strategy_detected: bool = False) -> str:
    platform = infer_platform(text, platform)
    size = {"小红书": "1242x1660 / 3:4 竖图", "朋友圈": "1080x1080 方图", "公众号": "1200x675 首图", "抖音": "1080x1920 竖版", "B站": "1920x1080 横版"}.get(platform, "1080x1350 或按平台适配")
    source = "已检测到 miaoyanshe-image-lab。" if strategy_detected else "未检测到 miaoyanshe-image-lab，使用内置视觉 brief 模板。"
    return f"""# Image Brief / 生图提示词包（prompt-only）

> 说明：{source}
> 当前仅生成 image brief 和 prompt，没有真实生成图片。

## 任务摘要
{summarize_request(text, 260)}

## 平台与尺寸
- 平台：{platform}
- 建议尺寸：{size}
- 交付级别：prompt_only / brief

## 内容运营判断
- 目标人群：对 AI 工具、销售训练、比赛展示感兴趣的人。
- 第一眼 hook：让观众意识到"销售复盘不该只靠感觉"。
- 核心卖点：上传销售对话后，系统自动统计、诊断、评分并给改进建议。
- 情绪方向：专业、可信、有一点比赛冲刺感。
- CTA：引导用一段真实对话试跑。

## 视觉方向
- 主体：半透明数据看板/对话分析界面，旁边有销售教练评分卡。
- 背景：深蓝到紫色科技渐变，轻微网格和数据流。
- 构图：中心大屏 + 右侧诊断卡片 + 前景人物剪影或手持平板。
- 色彩：科技蓝、荧光青、少量暖橙强调行动建议。

## 生图 Prompt
Create a modern SaaS product promotional visual for an AI sales coaching system. Show a translucent dashboard analyzing a sales conversation, with conversation turns, score cards, diagnosis tags, and actionable coaching suggestions. Deep blue-purple tech gradient background, subtle data streams, clean UI panels, professional business atmosphere, high clarity, social media cover composition. No readable tiny text, no messy layout.

## Negative Prompt
low quality, blurry, cluttered layout, unreadable dense text, distorted UI, watermark, logo imitation

## 建议叠加文字（后期加字）
- 主标题：销售复盘，不再靠感觉
- 副标题：AI 销售教练自动诊断对话问题
"""


def email_draft(text: str) -> str:
    return f"""# 邮件初稿（fallback）

主题：关于 {summarize_request(text, 24)} 的沟通

您好，

我想就以下事项与您同步：{summarize_request(text, 180)}

初步建议先确认目标、时间节点和需要对齐的材料。
谢谢。
"""


def daily_draft(text: str) -> str:
    return f"""# 工作日报/复盘（fallback）

## 今日完成
- 围绕事项进行整理：{summarize_request(text, 180)}
- 梳理当前进展、风险和下一步。

## 当前问题
- 目标和验收口径需要进一步确认。

## 明日计划
- 补齐关键输入。
- 形成可交付初稿。
"""


def schedule_draft(text: str) -> str:
    return f"""# 排程建议（fallback）

## 任务
{summarize_request(text, 220)}

## 建议安排
1. 需求确认：15 分钟
2. 材料收集：30-60 分钟
3. 初稿产出：60-90 分钟
4. 评审修改：30 分钟
5. 最终交付：15 分钟
"""


def interview_draft(text: str) -> str:
    return f"""# 面试/候选人评估提纲（fallback）

## 背景
{summarize_request(text, 220)}

## 建议问题
1. 请介绍一个最能体现你能力的项目。
2. 最难的问题是什么？如何解决？
3. 如果重做一次，如何改进？
4. 如何与业务团队协作？
"""


def universal_draft(text: str) -> str:
    return f"""# 通用任务拆解（fallback）

## 用户请求
{summarize_request(text, 300)}

## 建议拆解
1. 明确最终交付物。
2. 补齐输入材料和约束。
3. 生成可评审初稿。
4. 根据反馈迭代。
"""


# ---------- Sales Alchemist ----------

def reid_sales_triage(text: str) -> Dict[str, Any]:
    flags: List[str] = []
    if any(w in text for w in ["太贵", "预算", "便宜", "价格", "贵"]): flags.append("price_objection")
    if any(w in text for w in ["考虑", "再说", "以后", "下次", "暂时"]): flags.append("delay_objection")
    if any(w in text for w in ["不需要", "没兴趣", "不用", "已有供应商", "竞品"]): flags.append("need_or_competitor_objection")
    if any(w in text for w in ["领导", "老板", "采购", "财务", "法务"]): flags.append("multi_stakeholder")
    if any(w in text for w in ["生气", "投诉", "不满意", "骗子", "忽悠"]): flags.append("emotion_risk")
    if any(w in text for w in ["合同", "付款", "定金", "发票", "报价"]): flags.append("commercial_stage")
    has_dialogue = ("客户" in text and ("销售" in text or "我" in text)) or "：" in text or ":" in text
    complexity = "high" if len(flags) >= 4 or len(text) > 1500 else "medium" if len(flags) >= 2 or len(text) > 500 else "low"
    stage = "成交推进" if "commercial_stage" in flags else "异议处理" if any("objection" in f for f in flags) else "需求诊断" if has_dialogue else "销售建议"
    template = "sales_dialogue_review" if has_dialogue else "sales_playbook"
    return {"domain": "sales", "type": stage, "flags": flags, "complexity": complexity, "template": template, "confidence": 0.82 if has_dialogue else 0.62}


def speaker_lines(text: str) -> List[Dict[str, str]]:
    lines: List[Dict[str, str]] = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        m = re.match(r"^(销售|客户|顾问|我|用户|买家|卖家|S|C)[:：]\s*(.+)$", raw)
        if m:
            speaker = m.group(1)
            if speaker in ["S", "我", "顾问"]:
                speaker = "销售"
            if speaker in ["C", "用户", "买家"]:
                speaker = "客户"
            lines.append({"speaker": speaker, "text": m.group(2).strip()})
    return lines


def sales_dialogue_analysis(text: str, adapter: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]:
    """销售对话炼金核心函数"""
    triage = reid_sales_triage(text)
    lines = speaker_lines(text)
    customer_utts = [x["text"] for x in lines if x["speaker"] == "客户"]
    sales_utts = [x["text"] for x in lines if x["speaker"] == "销售"]
    facts: List[str] = []
    assumptions: List[str] = []
    risks: List[str] = []
    improvements: List[str] = []
    if customer_utts or sales_utts:
        facts.append(f"识别到客户发言 {len(customer_utts)} 轮，销售发言 {len(sales_utts)} 轮。")
    else:
        assumptions.append("输入不像完整逐字稿，以下按销售场景描述进行诊断。")
    flag_map = {
        "price_objection": "客户存在价格/预算异议，需要先回到价值与损失，而不是直接让价。",
        "delay_objection": "客户有拖延信号，需要明确下一步、决策人和时间点。",
        "need_or_competitor_objection": "客户需求或替代方案未被充分拆开。",
        "multi_stakeholder": "涉及多决策角色，需要补齐决策链地图。",
        "emotion_risk": "存在情绪风险，建议先共情降温。",
        "commercial_stage": "已触及商务条款，应输出报价依据和成交下一步。",
    }
    for f in triage["flags"]:
        risks.append(flag_map.get(f, f))
    if not risks:
        risks.append("暂未识别强异议，但仍需确认客户目标、预算、决策流程。")
    if len(sales_utts) > len(customer_utts) + 2:
        improvements.append("销售发言可能偏多，建议增加开放式问题。")
    improvements.extend([
        "按 OPC/顾问式销售顺序补齐：目标 Outcome → 痛点 Problem → 约束 Constraint → 下一步 Commitment。",
        "把泛泛卖点改成客户业务语言。",
        "每次回应异议后都要落一个微承诺。",
    ])
    next_questions = [
        "这件事如果三个月不解决，会影响哪个业务指标？",
        "除了您之外，最终还需要谁确认？他们最关心什么？",
        "您现在比较的是价格、效果、交付风险，还是内部推动成本？",
        "如果我们能把风险降到可控，您愿意推进到哪一个下一步？",
    ]
    score = 72
    if "emotion_risk" in triage["flags"]: score -= 8
    if "delay_objection" in triage["flags"]: score -= 5
    if not lines: score -= 8
    score = max(0, min(100, score))
    payload: Dict[str, Any] = {"triage": triage, "facts": facts, "assumptions": assumptions, "risks": risks, "improvements": improvements, "next_questions": next_questions, "score": score, "lines": lines[:60]}
    if adapter:
        try:
            payload["adapter_result"] = adapter(payload)
        except Exception as e:
            payload["adapter_error"] = str(e)
    return payload


def sales_report_markdown(text: str, analysis: Dict[str, Any]) -> str:
    triage = analysis["triage"]
    facts = "\n".join(f"- {x}" for x in (analysis["facts"] or ["未识别到足够事实"]))
    assumptions = "\n".join(f"- {x}" for x in (analysis["assumptions"] or ["以下结论基于当前输入"]))
    risks = "\n".join(f"- {x}" for x in analysis["risks"])
    improvements = "\n".join(f"- {x}" for x in analysis["improvements"])
    qs = "\n".join(f"- {x}" for x in analysis["next_questions"])
    sample = summarize_request(text, 260)
    return f"""# 销售对话炼金报告（OPC Desktop Partner Final v{VERSION}）

## 1. Reid 分诊
- Domain: `{triage['domain']}`
- Type: `{triage['type']}`
- Complex: `{triage['complexity']}`
- Confidence: `{triage['confidence']}`
- Flags: {', '.join(triage['flags']) if triage['flags'] else '无高风险标签'}

## 2. 事实 / 假设分离
### 事实
{facts}

### 假设与待验证
{assumptions}

## 3. 成交风险
{risks}

## 4. 销售沟通评分
- **{analysis['score']} / 100**

## 5. 改进建议
{improvements}

## 6. 下一轮建议问题
{qs}

## 7. 可复用跟进话术
> 我理解您现在最担心的是投入和效果是否匹配。为了不让您承担不确定风险，我们可以先把目标指标、现有流程和决策人关切对齐，再给您一版范围清晰的试点方案。您看我们先约 20 分钟把这三点确认掉，可以吗？

## 8. 输入摘要
{sample}
"""


DRAFTERS = {
    "content": content_draft, "image": image_brief_draft, "canvas": canvas_draft,
    "email": email_draft, "daily": daily_draft, "schedule": schedule_draft,
    "interview": interview_draft, "universal": universal_draft, "chat": universal_draft,
}


# ---------- Memory ----------

def save_memory(base: Path, request: str, route: str, enabled: bool, result: Dict[str, Any]) -> None:
    result["memory"] = {"enabled": enabled, "saved": False}
    if not enabled:
        return
    mem_file = base / "memory" / "partner_memory.jsonl"
    item = {"time": dt.datetime.now().isoformat(timespec="seconds"), "route": route, "summary": summarize_request(request, 100)}
    mem_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with mem_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
        result["memory"] = {"enabled": True, "saved": True, "file": str(mem_file), "policy": "only short request summary is saved"}
    except (IOError, json.JSONDecodeError) as e:
        result["memory"] = {"enabled": True, "saved": False, "error": str(e)}


# ---------- Route Handlers ----------

def handle_clarify(request: str, base: Path, routing: Dict[str, Any]) -> Dict[str, Any]:
    res = base_result("clarify", status="partial_success", mode="router_clarification", quality="clarification")
    md = f"""# 需要进一步确认

我还不能稳定判断这属于哪类任务。

## 你可以这样指定
- `@邮件` 写邮件 | `@日报` 写日报 | `@内容` 写社媒/宣发
- `@画布` 商业模式画布 | `@销售` 复盘销售对话/客户异议
- `@生图` 视觉 brief / prompt | `@排程` 计划安排 | `@万能` 通用拆解

## 原始请求
{request}
"""
    path = write_text(base / "output" / "opc-partner" / f"clarify-{now_id()}.md", md)
    res["artifacts"].append({"type": "markdown", "path": path})
    res["warnings"].append("路由置信度不足，未强行生成。")
    res["routing"] = routing
    return res


def handle_route(route: str, text: str, base: Path, use_llm: bool, model: str = None, platform: str = "小红书", routing: Dict[str, Any] = None, prefer_professional: bool = True, style: str = "科技") -> Dict[str, Any]:
    if route == "clarify":
        return handle_clarify(text, base, routing or {})

    if route == "sales":
        analysis = sales_dialogue_analysis(text)
        md = sales_report_markdown(text, analysis)
        rid = f"sales-report-{safe_slug(text)}-{now_id()}"
        report_path = write_text(base / "output" / "opc-partner" / f"{rid}.md", md)
        json_path = write_text(base / "output" / "opc-partner" / f"{rid}.json", json.dumps(jsonable(analysis), ensure_ascii=False, indent=2))
        res = base_result("sales", status="success_generated", mode="builtin_sales_alchemist", quality="structured_draft")
        res.update({
            "reid_triage": analysis.get("triage"),
            "score": analysis.get("score"),
            "warnings": ["规则化销售诊断已跑通；通过 adapter 可注入知识库评分。"],
            "next_steps": ["补充完整逐字稿", "核对客户阶段与决策链", "把建议问题用于下一轮跟进"],
            "artifacts": [{"type": "sales_report_md", "path": report_path}, {"type": "sales_analysis_json", "path": json_path}],
        })
        return res

    if route == "image":
        lab = find_miaoyanshe_image_lab(str(base))
        body = image_brief_draft(text, platform=platform, strategy_detected=bool(lab))
        res = base_result("image", status="partial_success", mode="visual_brief", quality="brief")
        res["visual"] = {"image_generated": False, "deliverable": "prompt_only", "visual_strategy_skill_detected": bool(lab)}
        res["warnings"].append("当前只生成生图 brief/prompt，没有真实图片文件。")
        path = write_text(base / "output" / "opc-partner" / f"image-brief-{safe_slug(text)}-{now_id()}.md", body)
        res["artifacts"].append({"type": "image_brief_md", "path": path})
        res["next_steps"] = ["如需真图，把 prompt 交给生图工具。", "标题文字建议后期叠加。"]
        return res

    professional_error = None
    if prefer_professional and route in {"content", "canvas"}:
        suite = call_content_suite(route, text, str(base), platform=platform, style=style)
        if suite.get("ok"):
            quality = assess_content_suite_quality(suite)
            body = render_professional_markdown(route, text, suite)
            res = base_result(route, status=quality["status"], mode="professional_skill", quality=quality["quality_level"])
            res["professional"] = suite
            res["warnings"].append(quality["warning"])
            path = write_text(base / "output" / "opc-partner" / f"{route}-professional-{safe_slug(text)}-{now_id()}.md", body)
            res["artifacts"].append({"type": "markdown", "path": path})
            res["next_steps"] = ["检查专业 skill 原始返回。", "确认是否需要真实图片/PPT。"]
            return res
        professional_error = suite

    drafter = DRAFTERS.get(route, universal_draft)
    prompt = f"请为以下办公请求生成高质量中文初稿，类别={route}：\n{text}"
    llm = call_ollama(prompt, model=model) if use_llm else {"ok": False, "reason": "llm_disabled", "message": "未启用 LLM"}
    if llm.get("ok") and llm.get("text"):
        body = llm["text"]
        res = base_result(route, status="success_generated", mode="enhanced_llm", quality="draft")
        res["llm"] = {"used": True, "model": llm.get("model"), "attempts": llm.get("attempts")}
    else:
        body = drafter(text) if route != "image" else image_brief_draft(text, platform=platform)
        res = base_result(route, status="fallback_success", mode="builtin_fallback", quality="template_draft")
        res["llm"] = {"used": False, "reason": llm.get("reason"), "message": llm.get("message")}
        res["warnings"].append("未使用外部模型，当前为内置模板初稿。")
        if professional_error:
            res["professional_error"] = professional_error
            res["warnings"].append("专业 skill 调用失败，已降级到内置模板。")
    path = write_text(base / "output" / "opc-partner" / f"{route}-{safe_slug(text)}-{now_id()}.md", body)
    res["artifacts"].append({"type": "markdown", "path": path})
    return res


def run(request: str = "", workspace: Optional[str] = None, route: Optional[str] = None,
        use_llm: Optional[bool] = None, model: str = None, platform: str = "小红书",
        style: str = "科技", memory: bool = False, prefer_professional: bool = True,
        scan: bool = False, force: bool = False, **kwargs: Any) -> Dict[str, Any]:
    base = find_workspace(workspace)
    
    if scan:
        return scan_environment(str(base))
    
    if not request:
        return {"ok": False, "version": VERSION, "status": "error", "error": "request is required"}
    
    # 输入校验
    ok, err = _validate(request)
    if not ok:
        return {"ok": False, "version": VERSION, "status": "error", "error": err}
    
    # 输入质量警告（不阻止）
    quality = _input_quality(request)
    
    # LLM 默认值：Ollama 可用即自动启用
    if use_llm is None:
        use_llm = _OLLAMA_OK
    
    routing = classify(request)
    chosen = route or routing["route"]
    if routing.get("confidence", 0) < 0.35 and not route:
        chosen = "clarify"
    
    # v7.1.0: 幂等性检查
    if not force:
        cached_artifact = _idempotent_check(base, request, chosen)
        if cached_artifact:
            result = {
                "ok": True, "version": VERSION, "route": chosen,
                "status": "success_generated", "mode": "idempotent_cache",
                "quality_level": "cached", "publish_ready": True,
                "warnings": [f"幂等命中，复用已有产物: {cached_artifact}"],
                "artifacts": [{"type": "cached_file", "path": cached_artifact}],
                "routing": routing, "input_quality": quality,
                "cached_from": cached_artifact,
            }
            rec = base / "output" / "opc-partner" / f"cache-hit-{now_id()}.json"
            write_text(rec, json.dumps(jsonable(result), ensure_ascii=False, indent=2))
            result["run_record"] = str(rec)
            return result
    
    result = handle_route(chosen, request, base, use_llm=use_llm, model=model or _PREFERRED_MODEL,
                         platform=platform, routing=routing, prefer_professional=prefer_professional, style=style)
    result["routing"] = routing
    result["input_quality"] = quality
    
    # v7.1.0: 幂等缓存写
    artifacts = result.get("artifacts", [])
    if artifacts:
        first_artifact = artifacts[0].get("path", "")
        if first_artifact:
            _idempotent_save(base, request, chosen, first_artifact)
    
    save_memory(base, request, chosen, memory, result)
    record = base / "output" / "opc-partner" / f"run-record-{now_id()}.json"
    write_text(record, json.dumps(jsonable(result), ensure_ascii=False, indent=2))
    result["run_record"] = str(record)
    return result


# ============================================================
# v7.1.0: Structured Output Block (借鉴 MiniCPM Pet [DEPLOY_RESULT])
# ============================================================

OPC_SESSION_FILE = "opc_partner_state.json"

def _output_dir(base: Path) -> Path:
    d = base / "output" / "opc-partner"
    d.mkdir(parents=True, exist_ok=True)
    return d

def _input_hash(text: str) -> str:
    if _HAS_HASHLIB:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return str(abs(hash(text)) % (10 ** 12))

def _idempotent_check(base: Path, request: str, route: str) -> Optional[str]:
    """幂等性检查: 相同输入+路由 → 返回已有文件路径, None表示需新生成"""
    odir = _output_dir(base)
    h = _input_hash(request)
    cache_file = odir / f".idem_{route}_{h}.json"
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            artifact = cached.get("artifact", "")
            if artifact and Path(artifact).exists():
                return artifact
        except (json.JSONDecodeError, KeyError):
            pass
    return None

def _idempotent_save(base: Path, request: str, route: str, artifact_path: str) -> None:
    odir = _output_dir(base)
    h = _input_hash(request)
    cache_file = odir / f".idem_{route}_{h}.json"
    cache_file.write_text(json.dumps({
        "route": route, "hash": h, "artifact": artifact_path,
        "time": dt.datetime.now().isoformat(timespec="seconds")
    }, ensure_ascii=False), encoding="utf-8")

def _opc_result_block(result: Dict[str, Any]) -> str:
    """生成结构化输出块 — Agent解析用"""
    artifacts = result.get("artifacts", [])
    files = ",".join(a.get("type", "?") for a in artifacts) if artifacts else "none"
    warnings = ",".join(result.get("warnings", [])[:3]) or "none"
    lines = [
        "[OPC_RESULT]",
        f"version={VERSION}",
        f"route={result.get('route','?')}",
        f"status={result.get('status','?')}",
        f"mode={result.get('mode','?')}",
        f"quality={result.get('quality_level','?')}",
        f"score={result.get('score','N/A')}",
        f"files={len(artifacts)}",
        f"file_types={files}",
        f"ollama_ok={result.get('infra',{}).get('ollama_ok',_OLLAMA_OK)}",
        f"model={result.get('infra',{}).get('preferred_model',_PREFERRED_MODEL or 'none')}",
        f"warnings={warnings}",
        "[/OPC_RESULT]",
    ]
    return "\n".join(lines)


# ---------- Status / Debug / Stop ----------

def partner_status(base: Path) -> Dict[str, Any]:
    """--status: 快速状态检查"""
    odir = _output_dir(base)
    record_files = sorted(odir.glob("run-record-*.json"), reverse=True)
    last_run = None
    if record_files:
        try:
            last_run = json.loads(record_files[0].read_text(encoding="utf-8"))
        except (json.JSONDecodeError, IOError):
            pass
    artifacts = sorted(list(odir.glob("[!.]*.md")) + list(odir.glob("[!.]*.json")), key=lambda p: p.stat().st_mtime, reverse=True)
    idem_cache = list(odir.glob(".idem_*.json"))
    state = {
        "version": VERSION,
        "ollama_ok": _OLLAMA_OK,
        "preferred_model": _PREFERRED_MODEL,
        "available_models": _AVAILABLE_MODELS,
        "output_dir": str(odir),
        "total_runs": len(record_files),
        "total_artifacts": len(artifacts),
        "cached_inputs": len(idem_cache),
        "last_route": last_run.get("route") if last_run else None,
        "last_status": last_run.get("status") if last_run else None,
        "last_time": str(record_files[0].name[:19]) if record_files else None,
        "recent_artifacts": [str(a.name) for a in artifacts[:5]],
    }
    return state

def status_block(state: Dict[str, Any]) -> str:
    return "\n".join([
        "[OPC_STATUS]",
        f"version={state['version']}",
        f"ollama={state['ollama_ok']}",
        f"model={state['preferred_model'] or 'none'}",
        f"runs={state['total_runs']}",
        f"artifacts={state['total_artifacts']}",
        f"cached={state['cached_inputs']}",
        f"last_route={state['last_route'] or 'none'}",
        f"last_status={state['last_status'] or 'none'}",
        "[/OPC_STATUS]",
    ])

def partner_debug(base: Path) -> Dict[str, Any]:
    """--debug: 详细诊断"""
    odir = _output_dir(base)
    deb = {
        "version": VERSION,
        "python": sys.executable,
        "python_version": sys.version,
        "workspace": str(base),
        "output_dir": str(odir),
        "output_exists": odir.exists(),
        "output_writable": os.access(str(odir), os.W_OK) if odir.exists() else False,
        "ollama_url": os.getenv("OPC_OLLAMA_URL", "http://localhost:11434/api/generate"),
        "ollama_ok": _OLLAMA_OK,
        "preferred_model": _PREFERRED_MODEL,
        "available_models": _AVAILABLE_MODELS,
        "content_suite_path": str(find_content_suite(str(base)) or ""),
        "miaoyanshe_image_lab_path": str(find_miaoyanshe_image_lab(str(base)) or ""),
        "has_requests": _HAS_REQUESTS,
        "has_hashlib": _HAS_HASHLIB,
        "disk_free_gb": round(os.statvfs(str(base)).f_frsize * os.statvfs(str(base)).f_bavail / (1024**3), 1),
        "max_input": MAX_INPUT,
    }
    record_files = sorted(odir.glob("run-record-*.json"), reverse=True)
    deb["run_count"] = len(record_files)
    if record_files:
        deb["latest_record"] = str(record_files[0].name)
    return deb

def partner_stop(base: Path) -> Dict[str, Any]:
    """--stop: 清理残留（本skill无后台进程，主要清理缓存）"""
    odir = _output_dir(base)
    idem_files = list(odir.glob(".idem_*.json"))
    count = len(idem_files)
    for f in idem_files:
        f.unlink()
    return {"version": VERSION, "action": "stop", "cleared_cache": count, "note": "幂等缓存已清理，下次相同输入将重新生成"}


# ============================================================
# 主函数
# ============================================================

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=f"OPC Desktop Partner Final v{VERSION}")
    parser.add_argument("request", nargs="*", help="用户请求文本")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--route", default=None)
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--status", action="store_true", help="快速状态检查")
    parser.add_argument("--debug", action="store_true", help="详细诊断信息")
    parser.add_argument("--stop", action="store_true", help="清理幂等缓存")
    parser.add_argument("--no-llm", action="store_true", help="禁用LLM（强制fallback模板）")
    parser.add_argument("--model", default=None, help=f"LLM模型（默认自动检测: {_PREFERRED_MODEL}）")
    parser.add_argument("--platform", default="小红书")
    parser.add_argument("--style", default="科技")
    parser.add_argument("--memory", action="store_true")
    parser.add_argument("--no-professional", action="store_true", help="禁用专业skill调用")
    parser.add_argument("--force", action="store_true", help="强制重新生成（跳过幂等缓存）")
    args = parser.parse_args(argv)
    base = find_workspace(args.workspace)
    
    # --status / --debug / --stop (子命令)
    if args.status:
        state = partner_status(base)
        sys.stdout.write(status_block(state))
        sys.stdout.write("\n")
        return 0
    if args.debug:
        deb = partner_debug(base)
        sys.stdout.write(json.dumps(jsonable(deb), ensure_ascii=False, indent=2))
        sys.stdout.write("\n")
        return 0
    if args.stop:
        stopped = partner_stop(base)
        sys.stdout.write(json.dumps(jsonable(stopped), ensure_ascii=False, indent=2))
        sys.stdout.write("\n")
        return 0
    
    # 正常执行
    request = " ".join(args.request)
    result = run(
        request=request, workspace=str(base), route=args.route,
        use_llm=not args.no_llm, model=args.model, platform=args.platform,
        style=args.style, memory=args.memory,
        prefer_professional=not args.no_professional, scan=args.scan,
        force=args.force
    )
    sys.stdout.write(json.dumps(jsonable(result), ensure_ascii=False, indent=2))
    sys.stdout.write("\n")
    # v7.1.0: 结构化输出块
    sys.stdout.write(_opc_result_block(result))
    sys.stdout.write("\n")
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
