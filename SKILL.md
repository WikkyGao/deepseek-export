---
name: deepseek-export
slug: deepseek-export
displayName: DeepSeek 会话导出与知识库分发
version: 2.1.0
description: 把 DeepSeek 网页版（chat.deepseek.com）的全部历史会话批量导出为 Markdown，并分发到一个或多个知识库落点：Obsidian、本地目录、Git 仓库、飞书文档、腾讯 ima、腾讯文档，支持多选。也支持之后增量同步新会话。当用户提到导出/迁移/备份 DeepSeek 聊天记录、把 DeepSeek 会话变成笔记、存到本地/Obsidian/git/飞书/ima/腾讯文档/知识库时使用——即使用户没有明确说"批量"。
---

# DeepSeek 会话导出与知识库分发

把 chat.deepseek.com 的历史会话通过其内部 API 拉取为结构化 JSON，转换成 Markdown 后分发到用户选定的一个或多个落点。全程使用 chrome-devtools MCP 操作用户已登录的浏览器，数据只经过本机。

## 适用场景

- **首次全量导出**：所有历史会话 → 选中的落点
- **增量同步**：读 `.ds-sync.json`（上轮指针，含 `raw_dir` 与上次落点选择）定位旧 raw 目录并沿用落点；无此文件当首次处理。与全量的差异只有三处：
  1. 会话列表仍须全量拉（游标按 `updated_at` 排序，无法只取新增）
  2. 消息只拉增量：待拉集合 = 新增 id ∪ `updated_at` 有变化的旧 id（**续聊即重拉重写，新消息自动并入本地笔记与主题报告**；新 chunk 编号接旧 raw 最大值续写避免同名）
  3. 转换必须用**全量 raw 目录**重跑——只喂新 chunk 会跨轮同名覆盖；脚本按会话 id 去重取最新，续聊重拉不会产生「(2)」重复文件
  服务端已删的会话**本地保留并打标**：拉完列表后 diff 新旧 `ds_sessions.json` 得已删 id 集合，写入 `raw/ds_deleted.json`，脚本自动在文件名/索引加「（已删除）」、frontmatter 加 `deleted: true`（首次跳过；「未命名会话」为旧 chunk 缺 meta，可删可留）；主题报告照常全量重建，引用已删会话时同样标注

## 前置条件检查

1. chrome-devtools MCP 可用（`list_pages` 能通），不可用则让用户启用后重试。
2. `python3`（≥3.9 即可，脚本不使用 3.10+ 语法）。
3. 落点相关（仅选中对应落点时检查）：Obsidian 已装且有一个 vault；feishu 需 lark-cli 已登录（未配置自动降级）。细则见 [references/destinations.md](references/destinations.md)。

## 流程

### 1. 选择落点（多选）

用 `AskUserQuestion` multiSelect 让用户勾选落点：Obsidian / 本地目录 / Git 仓库 / 飞书文档 / 腾讯 ima / 腾讯文档。文件型落点逐个收集参数：Obsidian = vault + 目标文件夹（默认 `DeepSeek/`）；本地 = 目录路径；git = 形态（远端 URL + 分支 / 本地路径）+ 仓库内子目录（默认 `DeepSeek/`）。ima/腾讯文档无公开上传 API，选中即明示降级为「导入包+人工指引」。各落点细则见 [references/destinations.md](references/destinations.md)。

### 2. 打开 DeepSeek 并等登录

`navigate_page` 到 `https://chat.deepseek.com/` 并带到前台，让用户登录（验证码/密码/扫码均可），`wait_for` 等文本 `开启新对话` 出现（给足 5 分钟）。

### 3. 先核实接口，再动手（重要）

DeepSeek 内部接口可能随版本漂移。**先看页面真实流量**：`list_network_requests`（filter xhr/fetch）找到会话列表接口和鉴权头，再 `get_network_request` 看请求头和响应结构。已知 2026-11 可用版本（含 JS 模板与坑位）在 [references/deepseek-api.md](references/deepseek-api.md)，动手前必读；不一致时以现场为准。

### 4. 拉取会话列表

先建 raw 目录 `raw/deepseek-<YYYYMMDD>/` 放本轮全部原始 JSON。在页面上下文里 `evaluate_script`：从 `localStorage.userToken` 取 Bearer token，用游标分页拉全量会话（`lte_cursor.pinned=false` 和 `=true` 各拉一遍），以 blob 下载为 `ds_sessions.json`，落盘后立刻 `mv` 进 raw 目录。**不要**用 evaluate_script 的 `filePath` 参数（白名单基本必拒）。

### 5. 处理 Chrome 多文件下载授权（需要用户点一次）

同一站点第 2 次起的自动下载会被「下载多个文件」授权条拦住。告诉用户**在 Chrome 地址栏旁点「允许」**，会连带放行排队的下载；期间后台 Bash 轮询 `~/Downloads/ds_*.json` 检测。之后一路畅通。

### 6. 分块拉取消息（避开 30s 工具超时）

- **先报规模再动手**：拉完列表后告诉用户「共 N 个会话，待拉消息 M 条（新增 X + 有更新 Y），预计 ≈ M/8 × 13s」，确认后再开始分块拉取。
- 每个会话的消息走 `GET history_messages`，在页面上下文 fetch 后整块 JSON.stringify 一次性 blob 下载。
- **每块 ≤8 个会话**：8 条 × ~1.3s ≈ 12s，给 30s 上限留足余量。超时的那块重跑即可（Chrome 对重名自动加 ` (1)` 后缀，按 `ds_chunk_*.json` 与 `ds_chunk_* (n).json` 两个 pattern 收割）。
- 每块落盘立刻 `mv` 进 raw 目录（别堆在 Downloads），python 校验条数与 error 数。
- 拉完核对：chunks 记录数 == 列表数，ids 集合一致，errors == 0。有缺失单独补拉。

### 7. 转换到 canonical out 目录

增量场景先确认再执行：转换重跑会**覆盖同名笔记**，落点里手动改过的内容会被吞，需要保留的先备份；确认后第 7-9 步连跑，不再分别询问。全量首跑直接执行。

用自带脚本（**必须 `-I`** 运行，安全要求；`<skill_dir>` = 本 skill 安装目录）：

```bash
python3 -I <skill_dir>/scripts/convert_to_md.py <raw_dir> out/
```

输出 `out/YYYY-MM-DD 标题.md`（按首条提问时间命名、同名自动加序号）+ `out/DeepSeek会话索引.md`。格式细节见脚本头部 docstring。

### 8. 生成主题报告（去重合并，不动原文件）

对 `out/` 下全部会话笔记做主题聚类，在 `out/主题总结/` 按主题输出**理解报告**：

- **不改任何原会话文件**；文件夹全量重建：逐文件覆盖，并删掉上轮已无会话对应的旧主题文件
- **报告体而非要点摘抄**：通读该主题全部会话后按自己的理解重新输出——引言（动机与问题演进）→ 论述小节（按逻辑重排、重复提问合并为一处叙述）→ 常见问题澄清 → 来源会话 `../` 相对链接；公式/命令/代码原样保留；frontmatter `tags: [DeepSeek, MOC]`；入口 `总览.md`（统计/主题清单/派生警告）；归类有歧义的会话归 `其他.md`
- 聚类靠 agent 语义判断，不要用正则/脚本聚类。初筛用 Bash 一次抽全部首问（标题在文件名里）：`awk '/^## 🧑/{f=1} f&&/^## 🤖/{f=0;nextfile} f&&NF{print}' 2*.md`；入围会话通读后重写，单文件 >500 行只读前 200 行
- 该文件夹是派生物，重建覆盖的提醒已并入第 7 步确认门

### 9. 分发到落点

按第 1 步的选择逐个执行（细则见 [references/destinations.md](references/destinations.md)）：文件型落点（Obsidian/本地/git）把 `out/` 整包同步；飞书每会话一篇文档+每主题一篇报告；ima/腾讯文档生成 `out/<落点>-import-<日期>/` 导入包并给人工指引。**任一落点失败不阻断其他落点**，收尾汇总成功/失败清单。

### 10. 校验收尾

- 抽查 md（frontmatter/问答分节/思考块）与 `主题总结/`（划分合理、`../` 链接可达、无上轮残留）。
- 落点验证：Obsidian `open "obsidian://open?…"` 打开索引；git 汇报 push 结果；飞书列出文档链接。
- 清理 Downloads 遗留 `ds_*`；raw 与 out 留在工作区并告知路径（可改格式重转）。
- 写指针 `.ds-sync.json`（`raw_dir`/`last_sync`/`sessions`/`destinations` 四字段）到第一个文件型落点与 `out/` 双写容灾——下轮增量找回 raw 并沿用落点。

## 输出格式约定

见脚本头部 docstring（frontmatter/问答分节/思考折叠块/联网引用块/LaTeX `$` 转换）。

## 常见故障

接口/下载类故障速查表已并入 [references/deepseek-api.md](references/deepseek-api.md)；分发类故障与降级见 [references/destinations.md](references/destinations.md)。
