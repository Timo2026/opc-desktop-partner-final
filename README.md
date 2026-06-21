# OPC Desktop Partner Final v7.1.0

> 上下文联动版AI桌面工作伙伴 — 分诊台 + 路由中枢 + 销售对话炼金师

## 这是什么

一个可被AI Agent调用的桌面工作路由Skill。不是通用聊天机器人，而是一个**诚实的桌面路由器**：

- 收到用户请求 → **Reid分诊**（判断属于内容/画布/销售/生图/邮件/日报/排程）
- 分诊后 → 调用对应**专业Skill**或**内置模板**生成产物
- 输出 → **JSON + 结构化摘要块** + 文件交付

## 核心能力

| 路由 | 功能 | 输出 |
|------|------|------|
| `@销售` | 销售对话炼金师：Reid分诊 + 风险标签 + 评分 + 改进建议 + 跟进话术 | Markdown报告 + JSON分析 |
| `@内容` | 小红书/公众号/社群文案 | 调用opc-content-suite或模板草稿 |
| `@画布` | 商业模式画布 | 模板草稿 |
| `@生图` | 视觉brief + prompt（诚实标注prompt_only） | Image brief Markdown |
| `@日报` / `@邮件` / `@排程` / `@万能` | 通用办公模板 | 结构化草稿 |

## 架构亮点

### Agent-Script 契约

借鉴 MiniCPM Pet Skill 的 `[DEPLOY_RESULT]`，每次执行输出 JSON + 结构化摘要块：

```
[OPC_RESULT]
version=7.1.0
route=sales
status=success_generated
mode=builtin_sales_alchemist
score=64
files=2
ollama_ok=True
model=qwen2.5:1.5b
[/OPC_RESULT]
```

Agent调用者先解析这个块做快速判断，不用读完整个JSON。

### 幂等缓存

相同输入 → sha256缓存 → 复用已有产物。`--force` 跳过缓存。

### 三级诊断

```bash
python scripts/main.py --status   # 快速状态
python scripts/main.py --debug    # 详细诊断
python scripts/main.py --stop     # 清理缓存
```

## 快速开始

```bash
# 环境扫描
python scripts/main.py --scan

# 状态检查
python scripts/main.py --status

# 销售对话分析
python scripts/main.py "@销售 客户：太贵了，我们再考虑一下。 销售：我们的效果是竞品两倍，今天下单有优惠。"

# 内容文案
python scripts/main.py "@内容 写一篇AI销售教练产品的小红书种草帖"

# 强制重新生成（跳过缓存）
python scripts/main.py --force "@销售 客户说太贵了..."
```

## 依赖

- Python 3.10+
- Ollama（可选，自动检测。未运行则使用内置模板）
- requests（可选，回退到urllib）

## 灵感来源

本Skill融合了以下设计思想：

| 来源 | 注入内容 |
|------|---------|
| opc-content-suite | 诚实降级（placeholder→template） |
| reid-operating-system | 分诊台 + 协议执行 + 结构化输出 |
| MiniCPM Pet Skill | 结构化输出块 + 幂等性 + 三级诊断 |

## 许可证

MIT License
