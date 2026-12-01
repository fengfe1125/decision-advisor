# 增量提炼（检查点）与核心自我变化分类（JEV gate）· 评测

验证两项改动在真实模型下的效果：

1. **会话检查点**：同一会话再次点「提炼」时，只从上次之后的新消息里提取，之前的消息只作为背景。
2. **JEV gate**：核心自我（`00-核心自我/`）提案先分为 `conflict` / `boundary_change` / `new_rule` / `reinforcement` / `none`，只有前三类才会改写画像。

- **记忆库**：复用 `../proposal-dedup/fixture-vault/`，这是一份合成记忆库（虚构人物「林深」），不含任何真实记忆。每次运行都从一份全新副本开始。
- **提交方式**：真实调用 `POST /api/proposals/extract`，按 App 的默认勾选全部接受并提交。去重判定为 `skip` 的提案、或被 JEV 折叠的提案默认不勾选。模型调用是真实的，没有 mock。

## 三部分

| 部分 | 内容 | 对照 |
| :-- | :-- | :-- |
| A · 多轮会话 | 2 个会话，每个 4 轮：先后聊两件不相关的事；中途不说新内容再点一次提炼；再回指前面的事（“那件事后来…”）。 | `window`：每次重读最近 16 条（检查点之前的行为）<br>`checkpoint`：带 `session_id`，增量提炼 |
| B · 分类准确率 | 9 个人工标注的核心自我改动，直接交给 `classify_core_changes` 对照当前原文分类。 | 只评 JEV gate 本身 |
| C · 端到端 | 4 段对话：2 段只是重复确认已有画像，2 段真正改变画像。检查目标核心文件有没有被改写。 | `gate_off` vs `gate_on` |

A 部分每一轮的检查：

- **没有重复提案**：判断依据是关键词。提案只提到之前轮次的事、没提到本轮新内容，就算重复。
- **没有重复建档**：没有为之前轮次的事新建事件文件。
- **新信息已落库**：本轮新说的事写进了文件。
- **没有新消息时保持安静**：不出提案，也不改文件。

“回指旧事件时并入原文件”只作为参考指标，不计入通过。

B 部分的检查：

- **标签正确**。
- **重写 / 折叠决定正确**：这一项最关键。
- **引用是原文**：冲突和适用范围变化必须逐字引用当前原文里真实存在的那一句。

## 运行

在 `apps/decision-advisor/` 下执行。

用 ChatGPT 订阅：

```bash
uv run python evals/extraction-checkpoint-jev/run_eval.py --kind chatgpt_oauth --model gpt-6.2-sol --trials 2
```

用 API Key 的提供商时，Key 只从环境变量读取：

```bash
EVAL_API_KEY=sk-... uv run python evals/extraction-checkpoint-jev/run_eval.py --kind deepseek --model deepseek-v4-pro --base-url https://api.deepseek.com/v1
```

- `--parts A B C`：只跑其中几部分。只有三部分都跑时才生成报告，部分运行只写原始结果。
- `--embedding local_bge_zh|disabled`：与去重评测相同。
- 报告写到 `results/report-<时间>.md`，可以提交作为证据。原始结果 `results/raw-*.json` 已被 gitignore 排除。
- `--events <文件>`：把每一步（每次模型调用的提示词与回答、接口返回、记忆库改动、判定结果）实时追加为 JSONL，评测控制台（`evals/console/`，线上 `https://eval.sakuramu.edu.kg`）读取它做可视化。也可以直接在控制台网页上发起评测。
