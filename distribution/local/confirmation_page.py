"""In-memory, read-only view for the trusted host. Keep decisions in native UI."""
from html import escape


def render(view):
    """Render only views passed directly to consent.perform's confirm callback.

    No credentials or approval control in the document. A host that cannot
    isolate the document or present the input in full must decline.
    """
    def text(field):
        return escape(str(view[field]))

    def rows(pairs):
        return "".join(f"<dt>{label}</dt><dd><bdi>{text(key)}</bdi></dd>"
                       for label, key in pairs)

    details = rows([
        ("対象版", "edition"), ("実行者", "actor"), ("仕事", "job"), ("試行", "trial"),
        ("操作", "action"), ("保存領域", "database"), ("コミット", "commit"),
        ("内容一覧 SHA-256", "hash"), ("承認 ID", "approval"), ("保存先の識別値", "workspace"),
        ("入力 SHA-256", "input"), ("許可要求 SHA-256", "ticket_sha256"),
        ("発行時刻（Unix 秒）", "issued"), ("期限（Unix 秒）", "expires"),
    ])
    options = []
    if view["watch"]:
        options.append(("保存名", "watch"))
    if view["action"] == "demo":
        options.append(("記録する回数", "through"))
    elif view["action"] in ("fit", "changes"):
        options.append(("期間", "period"))
        if view["end"]:
            options.append(("最終日（日本時間）", "end"))
        if view["next_only"]:
            options.append(("次回の確認事項のみ", "next_only"))
    options.extend([("起動上限", "starts"), ("再試行", "retries"), ("費用", "cost")])
    sends = text("sends") if view["sends"] else "なし"
    data = ""
    if view["payload"]:
        data = f'<h2>入力の全文</h2><p>以下は確認対象のデータです。</p><pre>{text("payload")}</pre>'
    return f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="format-detection" content="telephone=no,email=no,address=no,date=no">
<title>操作の確認</title>
<style>
*{{box-sizing:border-box}}body{{margin:0 auto;padding:20px;max-width:40rem;background:#f4f7f6;
color:#142e35;font:16px/1.55 system-ui,sans-serif;overflow-wrap:anywhere}}
h1{{margin:4px 0;font-size:1.5rem}}h2,summary{{font-size:1rem;font-weight:bold}}
small{{color:#056952;font-weight:bold}}p{{margin:6px 0 14px}}
dl,pre{{background:white;border:1px solid #ccd8d4;border-radius:12px;padding:14px}}
dl{{display:grid;grid-template-columns:38% 1fr;gap:10px;margin:12px 0}}
dt{{color:#3a555d}}dd{{margin:0;font-weight:600;white-space:pre-wrap}}
summary{{padding:12px 0;cursor:pointer}}pre{{font-size:.9rem;white-space:pre-wrap}}
details dl{{display:block}}details dt{{font-size:.85rem}}details dd{{margin-bottom:10px}}
</style><main><small>RTS Signal Feeds　／　操作の確認</small>
<h1>{text("action_label")}</h1>
<p>{text("database_label")} · {text("change")} · v{text("edition")}</p>
<dl><dt>実行者</dt><dd>{text("actor")}</dd>{rows(options)}
<dt>外部送信</dt><dd>{sends}</dd><dt>日本時間の期限</dt><dd>{text("expires_jst")}</dd></dl>
<details><summary>対象版と許可の詳細</summary><dl>{details}</dl></details>
{data}<p>内容を確認し、端末側で許可または中止を選んでください。</p></main></html>"""
