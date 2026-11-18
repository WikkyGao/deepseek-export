---
name: deepseek-to-obsidian
slug: deepseek-to-obsidian
displayName: DeepSeek 会话迁移到 Obsidian
version: 1.0.0
description: 把 DeepSeek 网页版（chat.deepseek.com）的全部历史会话批量导出为 Markdown 并迁移进 Obsidian vault，也支持之后增量同步新会话。当用户提到导出/迁移/备份 DeepSeek 聊天记录、把 DeepSeek 会话变成笔记、DeepSeek 记录存到本地、同步 DeepSeek 到 Obsidian 时使用——即使用户没有明确说"批量"或"Obsidian"。
---

# DeepSeek 会话迁移到 Obsidian

把 chat.deepseek.com 的历史会话通过其内部 API 拉取为结构化 JSON，再转换成 Obsidian 友好的 Markdown。全程使用 chrome-devtools MCP 操作用户已登录的浏览器，数据只经过用户本机。

## 适用场景

- **首次全量迁移**：所有历史会话 → vault 新文件夹
- **增量同步**：vault 里已有 `DeepSeek/` 文件夹，只补充新会话。开工前读 `DeepSeek/.ds-sync.json`（上轮指针，见第 9 步）定位旧 raw 目录；无此文件当首次处理。与全量迁移的差异只有三处：
  1. 会话列表仍须全量拉（游标按 `updated_at` 排序，无法只取新增）
  2. 消息只拉增量：待拉集合 = 新增 id ∪ `updated_at` 有变化的旧 id（旧会话续聊过就重拉重写；新 chunk 编号接旧 raw 目录最大值续写，避免同名）
  3. 转换必须用**全量 raw 目录**（旧+新 chunk 一起）重跑——只喂新 chunk 会跨轮同名覆盖旧文件；脚本按会话 id 去重取最新，续聊重拉不会产生「(2)」重复文件
  服务端已删除的会话本地保留，收尾时告知用户（若其笔记重生成为「未命名会话」，是旧 chunk 缺 meta 所致，可删可留）；主题总结照常全量重建

## 前置条件检查

1. chrome-devtools MCP 工具可用（`list_pages` 能通）。不可用则让用户在 ZCode 里启用该 MCP 后重试。
2. 系统有 `python3`（≥3.9 即可，脚本不使用 3.10+ 语法）。
3. 用户安装了 Obsidian 且至少有一个 vault。

## 流程

### 1. 定位 Obsidian vault

读 `~/Library/Application Support/obsidian/obsidian.json`，取 `"open": true` 的 vault 路径；有多个且不确定时问用户。在 vault 下建目标文件夹（默认 `DeepSeek/`，用户另有要求则从其要求）。

### 2. 打开 DeepSeek 并等登录

`navigate_page` 到 `https://chat.deepseek.com/` 并带到前台，让用户登录（验证码/密码/扫码均可），`wait_for` 等文本 `开启新对话` 出现（给足 5 分钟）。

### 3. 先核实接口，再动手（重要）

DeepSeek 的内部接口可能随版本漂移。**先看页面真实流量**：`list_network_requests`（filter xhr/fetch）找到会话列表接口和鉴权头，再 `get_network_request` 看请求头和响应结构。已知 2026-11 可用版本（含 JS 模板与坑位）在 [references/deepseek-api.md](references/deepseek-api.md)，动手前必读；现场与文档不一致时以现场为准。

### 4. 拉取会话列表

先建 raw 目录 `raw/deepseek-<YYYYMMDD>/` 放本轮全部原始 JSON。在页面上下文里 `evaluate_script`：从 `localStorage.userToken` 取 Bearer token，用游标分页拉全量会话（`lte_cursor.pinned=false` 和 `=true` 各拉一遍），以 blob 下载为 `ds_sessions.json`，落盘后立刻 `mv` 进 raw 目录。**不要**用 evaluate_script 的 `filePath` 参数（白名单基本必拒）。

### 5. 处理 Chrome 多文件下载授权（需要用户点一次）

同一站点第 2 次起的自动下载会被「下载多个文件」授权条拦住。告诉用户**在 Chrome 地址栏旁点「允许」**，会连带放行排队的下载；期间后台 Bash 轮询 `~/Downloads/ds_*.json` 检测。之后一路畅通。

### 6. 分块拉取消息（避开 30s 工具超时）

- **先报规模再动手**：拉完列表后告诉用户「共 N 个会话，待拉消息 M 条（新增 X + 有更新 Y），预计 ≈ M/8 × 13s」，确认后再开始分块拉取。
- 每个会话的消息走 `GET history_messages`，在页面上下文 fetch 后整块 JSON.stringify 一次性 blob 下载。
- **每块 ≤8 个会话**：MCP 工具 30 秒必超时，8 条 × (~1s 请求 + 0.3s 间隔) 约 12s，留足余量。超时的那块重跑即可（Chrome 对重名自动加 ` (1)` 后缀，按 `ds_chunk_*.json` 与 `ds_chunk_* (n).json` 两个 pattern 收割）。
- 每块下载后立刻用 Bash 把文件 `mv` 到工作区原始数据目录（别在用户 Downloads 里堆积），并用 python 校验条数与 error 数。
- 拉完核对：chunks 记录数 == 列表数，ids 集合一致，errors == 0。有缺失单独补拉。

### 7. 转换写入 Obsidian

增量场景（`DeepSeek/` 下已有文件）先确认再执行：重跑会**覆盖同名笔记**、`主题总结/` 会**整体重建**，手动改动都会被吞，需要保留的先备份；确认后第 7、8 步连跑，不再分别询问。全量首跑直接执行。

用本 skill 自带脚本（**必须加 `-I`** 运行，这是本环境的安全要求；`<skill_dir>` = 本 skill 安装目录）：

```bash
python3 -I <skill_dir>/scripts/convert_to_md.py <raw_dir> <vault>/DeepSeek
```

输出：`YYYY-MM-DD 标题.md`（按首条提问时间命名、同名自动加序号）+ `DeepSeek会话索引.md`。格式细节见脚本头部 docstring。

### 8. 生成主题总结（去重合并，不动原文件）

转换写入后，对 `<vault>/DeepSeek/` 下全部会话笔记做主题聚类：相似/重复的提问归并为一个主题，在 `DeepSeek/主题总结/` 文件夹内**按主题输出理解报告**：

- **不改任何原会话文件**，幂等迁移不被破坏
- 文件夹全量重建：每次同步后逐文件覆盖，并删掉上轮已无会话对应的旧主题文件
- **报告体而非要点摘抄**：通读该主题全部会话后按自己的理解重新输出——引言（动机与问题演进）→ 论述小节（按逻辑重排、重复提问合并为一处叙述）→ 常见问题澄清 → 来源会话 `../` 相对链接；公式/命令/代码原样保留；frontmatter `tags: [DeepSeek, MOC]`；入口 `总览.md`（统计/主题清单/派生警告）；归类有歧义的会话归 `其他.md`
- 聚类靠 agent 语义判断，不要用正则/脚本聚类。初筛用 Bash 一次抽全部首问（标题在文件名里）：`awk '/^## 🧑/{f=1} f&&/^## 🤖/{f=0;nextfile} f&&NF{print}' 2*.md`；入围会话通读后重写，单文件 >500 行只读前 200 行
- 该文件夹是派生物，重建覆盖的提醒已并入第 7 步确认门

### 9. 校验收尾

- 抽查 1-2 个 md 的 frontmatter、提问/回答分节、`<details>` 思考块。
- 抽查 `主题总结/`：主题划分合理、`../` 相对链接可达、无上轮残留的旧主题文件。
- `open "obsidian://open?vault=<vault名>&file=<url编码的索引路径>"` 在 Obsidian 里打开索引给用户看。
- 清理 Downloads 遗留的 `ds_*`；原始 JSON 保留在 raw 目录并告知路径（可改格式重转）。
- 写回状态指针 `DeepSeek/.ds-sync.json`（`raw_dir`/`last_sync`/`sessions` 三字段，点开头 Obsidian 不显示）——下轮增量靠它找回 raw 目录。

## 输出格式约定

- Frontmatter：`title` / `source`（原会话 URL，可点击跳回）/ `created` / `model` / `tags: [DeepSeek]`
- 正文：`# 标题`，然后逐条 `## 🧑 提问 · 时间` 与 `## 🤖 DeepSeek · 时间`
- 思考过程（THINK fragments）放 `<details><summary>💭 深度思考（N 秒）</summary>` 折叠块
- 联网搜索/打开网页（TOOL_SEARCH/TOOL_OPEN）渲染为引用块一行说明
- LaTeX 的 `\(...\)` / `\[...\]` 转成 `$...$` / `$$...$$`（Obsidian 不渲染反斜杠括号），代码块内不动

## 常见故障

| 现象 | 原因与处理 |
|---|---|
| `code: 40003 INVALID_TOKEN` | 只带了 cookie 没带 Bearer；token 在 `localStorage.userToken` 的 `.value` |
| history 接口 405 | 用错成了 POST；必须 GET + query 参数 |
| 下载文件不出现 | 被多文件下载授权条拦住，见第 5 步 |
| evaluate_script 超时 | 块太大，减到 ≤8 条/块 |
| 下载落盘找不到 | 可能落在 `~/Downloads`，Chrome 改过下载目录时用 `find ~ -name "ds_chunk_*" -maxdepth 3` 定位 |
