#!/usr/bin/env python3
"""Convert raw DeepSeek session JSON dumps to Obsidian-ready Markdown files.

Input (produced by the browser fetch stage of the deepseek-to-obsidian skill):
  <raw_dir>/ds_sessions.json   -- [{id, title, model_type, pinned, updated_at}, ...]
  <raw_dir>/ds_chunk_*.json    -- [{session: {id}, messages: [...], error}, ...]

Output (into <out_dir>):
  YYYY-MM-DD <title>.md        -- one file per session (same name => " (2)" suffix)
  DeepSeek会话索引.md           -- chronological index with links

Usage: python3 -I convert_to_md.py <raw_dir> <out_dir>

Requires Python >= 3.9. Idempotent: re-running regenerates identical filenames,
so incremental syncs simply add files for new sessions. Records are deduped by
session id keeping the copy with the latest message timestamp, so re-pulled
(updated) sessions in new chunks safely override their stale copies in old ones.

If <raw_dir>/ds_deleted.json exists (a JSON array of session ids deleted on the
server, produced by the incremental diff step), those sessions are kept but
renamed with a （已删除） suffix, get `deleted: true` in frontmatter, and are
marked in the index.
"""
import datetime
import json
import pathlib
import re
import sys
from typing import Optional, Tuple

RAW = pathlib.Path(sys.argv[1])
OUT = pathlib.Path(sys.argv[2])

# ---------- helpers ----------

def sanitize(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", name or "")
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    return name[:60] or "未命名"


def fmt_ts(ts) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def fmt_date(ts) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return "0000-00-00"


def convert_math(text: str) -> str:
    """Convert \\(...\\) and \\[...\\] LaTeX delimiters to $..$ / $$..$$
    outside fenced code blocks (Obsidian renders $, not \\()."""
    parts = re.split(r"(```.*?```)", text, flags=re.S)
    res = []
    for part in parts:
        if part.startswith("```"):
            res.append(part)
            continue
        s = re.sub(r"\\\[\s*\n(.*?)\n\s*\\\]", "$$\n\\1\n$$", part, flags=re.S)
        s = re.sub(r"\\\((.+?)\\\)", "$\\1$", s, flags=re.S)
        s = re.sub(r"\\\[(.+?)\\\]", "$$\\1$$", s, flags=re.S)
        res.append(s)
    return "".join(res)


def fragment_md(frag: dict) -> Tuple[str, Optional[float]]:
    """Return (markdown, think_seconds) for one fragment."""
    ftype = frag.get("type", "")
    content = frag.get("content") or ""
    if ftype == "REQUEST":
        return content.strip(), None
    if ftype == "THINK":
        secs = frag.get("elapsed_secs")
        return content.strip(), secs if isinstance(secs, (int, float)) else None
    if ftype == "RESPONSE":
        return content.strip(), None
    if ftype == "TOOL_SEARCH":
        q = frag.get("query") or content
        if q:
            return f"> 🔎 联网搜索：{q}", None
    if ftype == "TOOL_OPEN":
        u = frag.get("url") or content
        if u:
            return f"> 🔗 打开网页：{u}", None
    if ftype == "TIP":
        return f"> ℹ️ {content}", None
    return "", None


def render_message(msg: dict) -> str:
    role = msg.get("role", "")
    frags = msg.get("fragments") or []
    chunks = []
    think_secs = None
    for frag in frags:
        md, secs = fragment_md(frag)
        if md:
            chunks.append((frag.get("type", ""), md))
        if secs is not None:
            think_secs = secs
    lines = []
    has_think = False
    has_resp = False
    for ftype, md in chunks:
        if ftype == "REQUEST":
            lines.append(md)
        elif ftype == "THINK":
            has_think = True
        elif ftype == "RESPONSE":
            has_resp = True
    # THINK goes into a collapsible block before RESPONSE
    if has_think:
        think_body = "\n\n".join(md for ftype, md in chunks if ftype == "THINK")
        label = "💭 深度思考"
        if think_secs:
            label += f"（{think_secs:.0f} 秒）"
        lines.append(f"<details>\n<summary>{label}</summary>\n\n{think_body}\n\n</details>")
    for ftype, md in chunks:
        if ftype in ("TOOL_SEARCH", "TOOL_OPEN", "TIP"):
            lines.append(md)
    if has_resp:
        resp_body = "\n\n".join(md for ftype, md in chunks if ftype == "RESPONSE")
        lines.append(convert_math(resp_body))
    if msg.get("incomplete_message"):
        lines.append("> ⚠️ 该消息在原会话中未生成完整")
    return "\n\n".join(lines).strip()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # session meta from list file; messages from chunks
    meta = {}
    list_file = RAW / "ds_sessions.json"
    if list_file.exists():
        for s in json.loads(list_file.read_text()):
            meta[s["id"]] = s
    records = []
    for p in sorted(RAW.glob("ds_chunk_*.json")):
        records.extend(json.loads(p.read_text()))
    # dedupe by session id: incremental syncs re-pull updated sessions into
    # new chunks while old chunks still hold stale copies of the same id
    def last_ts(rec: dict) -> float:
        ts = [m.get("inserted_at") or 0 for m in (rec.get("messages") or [])]
        return max(ts) if ts else -1.0
    latest: dict = {}
    for rec in records:
        sid = (rec.get("session") or {}).get("id") or ""
        if sid not in latest or last_ts(rec) >= last_ts(latest[sid]):
            latest[sid] = rec
    records = list(latest.values())
    # sessions deleted on the server: keep locally but mark them
    deleted_ids = set()
    del_file = RAW / "ds_deleted.json"
    if del_file.exists():
        try:
            deleted_ids = {str(x) for x in json.loads(del_file.read_text())}
        except (ValueError, TypeError):
            pass
    if not records:
        print("ERROR: no chunk files found in", RAW)
        sys.exit(1)

    names: dict = {}
    written = 0
    index_rows = []
    errors = []
    for rec in records:
        s = rec.get("session") or {}
        sid = s.get("id") or ""
        s = meta.get(sid, s)  # merge list meta (title, updated_at, pinned...)
        title = s.get("title") or "未命名会话"
        msgs = rec.get("messages") or []
        first_user_ts = next(
            (m.get("inserted_at") for m in msgs if m.get("role") == "USER" and m.get("inserted_at")),
            s.get("updated_at"),
        )
        date_str = fmt_date(first_user_ts)
        base = f"{date_str} {sanitize(title)}"
        is_deleted = sid in deleted_ids
        if is_deleted:
            base += "（已删除）"
        n = names.get(base, 0)
        names[base] = n + 1
        fname = f"{base}.md" if n == 0 else f"{base} ({n + 1}).md"

        body = []
        err = rec.get("error")
        if err:
            errors.append(f"{title}: {err}")
            body.append(f"> ⚠️ 拉取失败：{err}")
        for m in msgs:
            rendered = render_message(m)
            if not rendered:
                continue
            role = m.get("role", "")
            who = "## 🧑 提问" if role == "USER" else "## 🤖 DeepSeek"
            ts = fmt_ts(m.get("inserted_at"))
            header = who + (f" · {ts}" if ts else "")
            body.append(f"{header}\n\n{rendered}")
        content = "\n\n---\n\n".join(body) or "（空会话）"

        fm = [
            "---",
            f"title: {title}",
            f"source: https://chat.deepseek.com/a/chat/s/{sid}",
            f"created: {fmt_ts(first_user_ts) or date_str}",
            f"model: {s.get('model_type', '')}",
        ]
        if is_deleted:
            fm.append("deleted: true")
        fm += ["tags:", "  - DeepSeek", "---"]
        md_text = "\n".join(fm) + f"\n\n# {title}\n\n" + content + "\n"
        (OUT / fname).write_text(md_text, encoding="utf-8")
        written += 1
        index_rows.append((first_user_ts or 0, fname, title, date_str, bool(err), is_deleted))

    index_rows.sort(key=lambda r: (r[0] or 0))
    idx = ["---", "title: DeepSeek 会话索引", "tags:", "  - DeepSeek", "---",
           "", f"共迁移 **{written}** 个会话，时间范围 {index_rows[0][3]} ~ {index_rows[-1][3]}。", ""]
    for _, fname, title, date_str, err, is_del in index_rows:
        mark = (" ⚠️" if err else "") + (" 🗑 已删除" if is_del else "")
        idx.append(f"- [{title}](./{fname})（{date_str}）{mark}")
    (OUT / "DeepSeek会话索引.md").write_text("\n".join(idx) + "\n", encoding="utf-8")

    print(f"written={written}, index=1, errors={len(errors)}, deleted_marked={len(deleted_ids & {r.get('session', {}).get('id', '') for r in records})}")
    for e in errors:
        print("  ERR:", e)


if __name__ == "__main__":
    main()
