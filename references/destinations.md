# 落点分发细则（deepseek-export v2）

> SKILL.md 第 1/9 步引用本文件。原则：**任一落点失败不阻断其他落点**；无公开 API 的落点固定走「本地导入包 + 人工指引」降级，不做浏览器自动化硬写。

### 已删除会话的落点清理（obsidian/local/git 通用）

`raw/ds_deleted.json` 里的会话会被脚本改名为「…（已删除）.md」，分发前先清理落点中**改名前的旧文件**（避免新旧并存）：对每个已删 sid，在目标目录内 `grep -rl "/s/<sid>" <目标目录> --include="*.md"` 找到旧文件删除（只限本 skill 生成的目标目录，不动其他文件）。

## obsidian（全自动）

- 读 `~/Library/Application Support/obsidian/obsidian.json`，取 `"open": true` 的 vault 路径；多个且不确定时问用户。
- 同步：`rsync -a out/ <vault>/<目标文件夹>/`（默认目标文件夹 `DeepSeek/`）。**不删除落点里的多余文件**——服务端已删会话本地保留。
- 验证：`open "obsidian://open?vault=<vault名>&file=<url编码的索引路径>"` 打开索引给用户看。

## local（全自动）

- 目录不存在则 `mkdir -p` 创建；`rsync -a out/ <目录>/`。
- 结尾告知用户目录绝对路径。

## git（全自动，双形态）

- **远端形态**：用户给仓库 URL + 分支（默认 main）。`git clone <url> <tmp目录>` → 把 `out/` 内容拷入 `<repo>/<子目录>/`（默认 `DeepSeek/`）→ `git add -A && git commit -m "sync: DeepSeek 会话 <YYYY-MM-DD>（N 篇）" && git push`。push 失败（无凭证/无权限/网络）→ 如实报错并提示配置 SSH key 或 PAT，**不阻断其他落点**。仓库不可达（404/私有）时同上。
- **本地形态**：用户给本地路径；已有 `.git` 直接用，否则 `git init`；commit 后**不 push**，告知用户自行推远端。
- 子目录默认 `DeepSeek/`；仓库根有 `.gitignore` 忽略 `.md` 时提示用户确认。

## feishu（lark-cli，半自动+降级）

- 前置：lark-cli 已安装且已登录（验证方式以 zcode 的 `lark-cli:cli` skill 指引为准，如 whoami 类命令）。
- 已配置：加载 `lark-cli:cli` skill 后按其指引创建文档——每篇会话笔记一篇文档（标题 = `YYYY-MM-DD 标题`，正文 = 笔记 Markdown 正文），主题报告每主题一篇 + 总览一篇。增量时先按标题检索，已存在则更新内容，否则创建。
- 未安装/未登录 → **降级**：生成 `out/feishu-import-<日期>/`（会话 md + 主题总结/），指引用户手动导入或粘贴，并提示配置 lark-cli 后下次可全自动。

## ima（腾讯，固定降级）

- 腾讯 ima 无公开上传 API，**固定降级模式**：生成 `out/ima-import-<日期>/`（全部会话 md + `主题总结/` + 一个 README 说明文件清单）。
- 指引用户在 ima 客户端知识库中「导入本地文件」批量选择该文件夹。

## tencent-docs（腾讯文档，固定降级）

- 腾讯文档 OpenAPI 需要企业自建应用审批，个人场景门槛高；**v2 固定降级**：生成 `out/tencentdocs-import-<日期>/` + 指引（网页端手动导入/粘贴）。
- OpenAPI 直连路线留作后续版本 TODO，需用户提供已审批的应用凭证后再实现。

## 失败汇总格式（第 9 步收尾用）

```
分发结果：obsidian ✓（93 篇）｜git ✓（push 成功，commit abc1234）｜feishu ⚠ 降级（lark-cli 未登录，导入包 out/feishu-import-20261124/）｜ima ✓（导入包就绪，待人工导入）
```
