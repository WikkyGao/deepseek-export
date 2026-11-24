# DeepSeek 网页版内部 API 备忘（2026-11 实测版）

> 接口可能随 DeepSeek 前端版本漂移。每次执行任务先用 MCP 的 `list_network_requests` + `get_network_request` 对照本文件的端点、参数、响应结构；不一致时以现场为准。

## 鉴权

- Bearer token 存在 `localStorage.userToken`，结构 `{"value":"<token>","__version":"0"}`，取 `.value`。
- 只带 cookie 不带 Bearer 会返回 `{"code":40003,"msg":"INVALID_TOKEN"}`。
- 不要尝试自己调 `/api/v0/users/oauth/get_token`——它需要 OAuth 流程的一次性 nonce，拿不到。
- 请求头模板（必要字段）：

```js
const token = JSON.parse(localStorage.getItem("userToken")).value;
const H = {
  "Authorization": "Bearer " + token,
  "x-client-platform": "web",
  "x-client-version": "2.8.0",
  "x-client-locale": "zh_CN",
  "x-client-bundle-id": "com.deepseek.chat",
  "x-client-timezone-offset": "28800",
};
// 所有 fetch 都要带 credentials: "include"
```

## 会话列表（游标分页）

```
GET https://chat.deepseek.com/api/v0/chat_session/fetch_page
    ?lte_cursor.pinned=false        # false=未置顶列表, true=置顶列表，两边都要拉
    &lte_cursor.updated_at=<cursor> # 首页用 9999999999，之后传上一页最后一条的 updated_at
```

响应：`data.biz_data.chat_sessions[]`，元素 `{id, title, title_type, model_type, pinned, updated_at}`（`updated_at` 为 unix 秒浮点）。

要点：
- 游标是 `<=` 语义，边界元素会在下一页重复出现 → 用 `updated_at < cursor` 过滤 + 按 id 去重。
- 终止条件：返回空数组，或 fresh 数为 0。
- 翻页间隔 sleep 200ms。

JS 模板：

```js
async () => {
  const token = JSON.parse(localStorage.getItem("userToken")).value;
  const H = { /* 见上文鉴权 */ };
  const fetchPage = async (pinned, cursor) => {
    const url = "https://chat.deepseek.com/api/v0/chat_session/fetch_page?lte_cursor.pinned=" + pinned + "&lte_cursor.updated_at=" + cursor;
    const r = await fetch(url, {headers: H, credentials: "include"});
    const j = await r.json();
    return j?.data?.biz_data?.chat_sessions || [];
  };
  const all = []; const seen = new Set();
  for (const pinned of [false, true]) {
    let cursor = 9999999999;
    for (let i = 0; i < 200; i++) {
      const ss = await fetchPage(pinned, cursor);
      if (!ss.length) break;
      const fresh = ss.filter(s => s.updated_at < cursor && !seen.has(s.id));
      fresh.forEach(s => { seen.add(s.id); all.push({id: s.id, title: s.title, model_type: s.model_type, pinned, updated_at: s.updated_at}); });
      if (!fresh.length) break;   // 整页都是边界重复 → 到底了（与要点"fresh 数为 0 终止"一致）
      cursor = fresh[fresh.length - 1].updated_at;   // 用最后一条 fresh 推进游标，保证单调递减
      await new Promise(r => setTimeout(r, 200));
    }
  }
  return JSON.stringify(all);
}
```

## 会话消息

```
GET https://chat.deepseek.com/api/v0/chat/history_messages?chat_session_id=<id>
```

- **必须 GET**；POST 返回 405。
- 响应：`data.biz_data.chat_messages[]`，每条消息取这些字段：`role`（`USER` / `ASSISTANT`）、`inserted_at`（unix 秒浮点）、`model`、`thinking_enabled`、`incomplete_message`、`fragments`。
- 正文都在 `fragments[]` 里，`type` 取值：
  - `REQUEST` — 用户提问，`content` 为文本
  - `THINK` — 思考过程，`content` + `elapsed_secs`（秒）
  - `RESPONSE` — 回答正文（markdown），含 `references`
  - `TOOL_SEARCH` / `TOOL_OPEN` — 联网搜索/打开网页
  - `TIP` — 提示条

## 分块拉取 + 下载落盘模板

每个 evaluate_script 调用拉一块（**≤8 个会话**，MCP 30s 超时），把整块 records JSON 作为 blob 触发下载，返回值只给简短摘要（大 JSON 会撑爆上下文）：

```js
async () => {
  const IDS = [/* 本块会话 id 数组，从 ds_sessions.json 读取后手工嵌入 */];
  const NAME = "ds_chunk_NN.json";
  const token = JSON.parse(localStorage.getItem("userToken")).value;
  const H = { /* 见上文鉴权 */ };
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const records = [];
  for (const id of IDS) {
    let msgs = null, err = null;
    for (let t = 0; t < 3; t++) {          // 失败重试 3 次
      try {
        const r = await fetch("https://chat.deepseek.com/api/v0/chat/history_messages?chat_session_id=" + id, {headers: H, credentials: "include"});
        if (r.ok) { const j = await r.json(); const m = j?.data?.biz_data?.chat_messages; if (Array.isArray(m)) { msgs = m; break; } }
        err = "status " + r.status;
      } catch (e) { err = String(e).slice(0, 100); }
      await sleep(1500);
    }
    records.push({session: {id: id},
                  messages: (msgs || []).map(m => ({role: m.role, inserted_at: m.inserted_at, model: m.model, thinking_enabled: m.thinking_enabled, incomplete_message: m.incomplete_message, fragments: m.fragments})),
                  error: msgs ? null : (err || "no messages")});
    await sleep(300);
  }
  const blob = new Blob([JSON.stringify(records)], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = NAME;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return NAME + " done, errors=" + records.filter(r => r.error).length;
}
```

下载文件落在 Chrome 默认下载目录（一般 `~/Downloads`）。每块下载完立刻 Bash `mv` 到工作区 raw 目录并校验。

## MCP 限制速查

| 限制 | 应对 |
|---|---|
| evaluate_script 30s 超时 | 每块 ≤8 会话 |
| evaluate_script `filePath` 白名单 | 基本必拒，不用；走 blob 下载 |
| 第 2 次起自动下载被拦 | 让用户在 Chrome 窗口点一次「允许下载多个文件」，永久放行且释放排队下载；期间用后台 Bash 轮询检测 |
| `navigate_page` 禁 chrome:// URL | 不能用设置页给站点加白名单，只能让用户点授权条 |
| 会话列表接口响应大 | 只取需要字段，别把原始响应整包返回（会撑爆上下文） |

## 迁移常见故障速查（自 SKILL.md 迁入）

| 现象 | 原因与处理 |
|---|---|
| `code: 40003 INVALID_TOKEN` | 只带了 cookie 没带 Bearer；token 在 `localStorage.userToken` 的 `.value` |
| history 接口 405 | 用错成了 POST；必须 GET + query 参数 |
| 下载文件不出现 | 被多文件下载授权条拦住，见 SKILL.md 第 5 步 |
| evaluate_script 超时 | 块太大，减到 ≤8 条/块 |
| 下载落盘找不到 | 可能落在 `~/Downloads`，Chrome 改过下载目录时用 `find ~ -name "ds_chunk_*" -maxdepth 3` 定位 |
