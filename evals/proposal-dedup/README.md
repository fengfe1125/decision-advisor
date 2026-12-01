# 记忆提案写入前去重 · A/B 评测

验证 v0.34 的写入前去重（`app/proposal_dedup.py`）是否比之前（v0.33，只提炼、不去重）更好。

- **记忆库**：`fixture-vault/` 是一份合成记忆库（虚构人物「林深」，16 篇），不含任何真实记忆。
- **场景**：`scenarios.json` 共 14 个，每个都有标注的期望结果：
  - `duplicate` ×4：复述已经记录过的事。
  - `update` ×3：给已记录的事补充新细节。
  - `backfill` ×2：补录比现有记忆更早的旧信息。
  - `new` / `near_miss` ×5：真正的新事件，其中 3 个与旧记忆主题相近，用来检验是否会误合并。
- **流程**：每个场景从一份全新的记忆库副本开始，真实调用 `POST /api/proposals/extract`，分别关闭（baseline）和开启（dedup）去重；按 App 的默认勾选接受全部提案并提交，再把记忆库的变化和标注比对。模型调用是真实的，没有 mock。
- **判定**：一个场景所有检查都满足才算通过。检查项包括：
  - 没有为已记录的事新建重复文件；
  - 真正的新事件单独成文；
  - 新信息写进了文件；
  - 目标文件原有事实和 `<private>` 段落没有丢；
  - 无关的旧记忆没有被改动。

  评分两个方向都会扣分：去重太激进（把新事件也跳过或误合并）同样判失败。

## 运行

在 `apps/decision-advisor/` 下执行。

用 ChatGPT 订阅：需要先在本机后端完成一次 Sign in with ChatGPT，令牌保存在已被 gitignore 的 `chatgpt_oauth.local.json`。

```bash
uv run python evals/proposal-dedup/run_eval.py --kind chatgpt_oauth --model gpt-6.2-sol --trials 3
```

用 API Key 的提供商：Key 只从环境变量读取。

```bash
EVAL_API_KEY=sk-... uv run python evals/proposal-dedup/run_eval.py --kind deepseek --model deepseek-v4-pro --base-url https://api.deepseek.com/v1 --trials 3
```

- `--embedding local_bge_zh`（默认，与线上一致，首次运行会下载约 100 MB 的 BGE 模型）或 `disabled`（只用关键词兜底）
- `--only dup-offer near-10k`：只跑指定场景
- 报告写到 `results/report-<时间>.md`（可提交作为证据）；逐次原始结果 `results/raw-*.json` 已被 gitignore 排除。
- `--events <文件>`：把每一步（每次模型调用的提示词与回答、接口返回、记忆库改动、判定结果）实时追加为 JSONL，评测控制台（`evals/console/`，线上 `https://eval.sakuramu.edu.kg`）读取它做可视化。也可以直接在控制台网页上发起评测。
