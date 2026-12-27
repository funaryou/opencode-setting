#!/usr/bin/env python3
"""opencode の無料モデルを収集し、スナップショットと差分レポートを出す。

取得は `opencode api get` 経由（直接 HTTP は認証エラーになるため）。
model.list には settings.apiKey が含まれるため、出力はホワイトリスト方式で
フィールドを絞る。元のレスポンスは保存しない。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]


def api_get(path: str):
    out = subprocess.run(
        ["opencode", "api", "get", path],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if out.returncode != 0:
        raise RuntimeError(f"opencode api get {path} failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout)
    return data.get("data", data) if isinstance(data, dict) else data


def is_free(cost) -> bool:
    """価格データが空でなく、全ティアの input/output/cache が 0 のときだけ無料。"""
    if not cost:
        return False
    for tier in cost:
        cache = tier.get("cache") or {}
        if tier.get("input", 0) != 0 or tier.get("output", 0) != 0:
            return False
        if cache.get("read", 0) != 0 or cache.get("write", 0) != 0:
            return False
    return True


def normalize(m: dict) -> dict:
    """ホワイトリスト方式で必要なフィールドだけ残す（settings 等は持ち越さない）。"""
    provider = m.get("providerID", "")
    model_id = m.get("modelID") or m.get("id", "")
    limit = m.get("limit") or {}
    return {
        "id": f"{provider}/{model_id}" if provider else model_id,
        "providerID": provider,
        "modelID": model_id,
        "name": m.get("name", ""),
        "status": m.get("status", ""),
        "enabled": m.get("enabled"),
        "cost": [
            {
                "input": t.get("input", 0),
                "output": t.get("output", 0),
                "cache": {
                    "read": (t.get("cache") or {}).get("read", 0),
                    "write": (t.get("cache") or {}).get("write", 0),
                },
            }
            for t in (m.get("cost") or [])
        ],
        "limit": {"context": limit.get("context"), "output": limit.get("output")},
        "variants": [v.get("id") for v in (m.get("variants") or []) if isinstance(v, dict)],
        "released": (m.get("time") or {}).get("released"),
    }


def config_aliases(config_path: Path) -> list[dict]:
    """opencode-setting/opencode.json のカスタム定義モデルを列挙する（秘密情報は含めない）。"""
    if not config_path.is_file():
        return []
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []
    rows = []
    for provider_id, prov in (cfg.get("provider") or {}).items():
        for model_id, spec in ((prov.get("models") or {}).items()):
            rows.append({
                "providerID": provider_id,
                "modelID": model_id,
                "name": (spec or {}).get("name", "") if isinstance(spec, dict) else "",
            })
    return sorted(rows, key=lambda r: (r["providerID"], r["modelID"]))


def load_benchmarks(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return (json.loads(path.read_text(encoding="utf-8")) or {}).get("mappings") or {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


def diff(prev: list[dict], curr: list[dict]) -> dict:
    p = {m["id"]: m for m in prev}
    c = {m["id"]: m for m in curr}
    changed = []
    for mid in sorted(set(p) & set(c)):
        fields = [k for k in ("status", "cost", "limit") if p[mid].get(k) != c[mid].get(k)]
        if fields:
            changed.append({"id": mid, "fields": fields, "before": p[mid], "after": c[mid]})
    return {
        "added": sorted(set(c) - set(p)),
        "removed": sorted(set(p) - set(c)),
        "changed": changed,
    }


def fmt(n) -> str:
    return f"{n:,}" if isinstance(n, (int, float)) else "不明"


def render_report(snap: dict, d: dict) -> str:
    models = snap["freeModels"]
    lines = [
        "# opencode 無料モデル収集レポート",
        "",
        f"- 取得日時: {snap['collectedAt']}",
        f"- 対象プロバイダー: `{snap['providerFilter']}`",
        f"- 無料モデル: {len(models)} 件",
        f"- アカウント単位の上限: {'取得不可（experimental.usage.limits が null）' if snap['accountLimits'] is None else '取得済み'}",
        "",
        "## 無料モデル一覧",
        "",
        "| モデル | context | output | status | ベンチマーク |",
        "|---|---:|---:|---|---|",
    ]
    for m in models:
        bench = m.get("benchmarks") or []
        bench_s = "<br>".join(
            f"{b.get('metric', '')}={b.get('score', '')}（{b.get('source', '')}、{b.get('date', '')}、確信度:{b.get('confidence', '')}）"
            for b in bench
        ) or "未取得"
        lines.append(
            f"| `{m['id']}`（{m['name']}） | {fmt(m['limit']['context'])} | {fmt(m['limit']['output'])} | {m['status']} | {bench_s} |"
        )
    lines += ["", "## 前回スナップショットとの差分", ""]
    if not (d["added"] or d["removed"] or d["changed"]):
        lines.append("- 変化はありません。")
    for mid in d["added"]:
        lines.append(f"- 追加: `{mid}`")
    for mid in d["removed"]:
        lines.append(f"- 削除: `{mid}`")
    for ch in d["changed"]:
        lines.append(f"- 変更: `{ch['id']}`（{', '.join(ch['fields'])}）")
    lines += ["", "## 設定ファイルのカスタムモデル（対象外・参考）", ""]
    if snap["configAliases"]:
        lines += [f"- `{a['providerID']}/{a['modelID']}`（{a['name']}）" for a in snap["configAliases"]]
    else:
        lines.append("- なし")
    lines += [
        "",
        "## 未確定事項",
        "",
        "- ベンチマークの未取得モデルは、対応表（benchmarks.json）に手動登録が必要です。",
        "- アカウント単位の上限は、`experimental.usage.limits` が null の場合は取得できません。",
        "- ベンチマーク値は無料エンドポイントの実測値ではなく、出典側の対象モデルの値です。",
        "",
    ]
    return "\n".join(lines)


def collect(provider_filter: str, input_path: Path | None, config_path: Path) -> dict:
    if input_path:
        raw = json.loads(input_path.read_text(encoding="utf-8"))
        models = raw.get("data", raw) if isinstance(raw, dict) else raw
        limits = None
    else:
        models = api_get("/api/model")
        try:
            limits = api_get("/api/experimental/usage/limits")
        except RuntimeError:
            limits = None
    benchmarks = load_benchmarks(HERE / "benchmarks.json")
    free = [
        normalize(m) for m in models
        if m.get("providerID") == provider_filter and is_free(m.get("cost"))
    ]
    free.sort(key=lambda m: m["id"])
    for m in free:
        m["benchmarks"] = (benchmarks.get(m["id"]) or {}).get("entries") or []
    return {
        "collectedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "providerFilter": provider_filter,
        "source": "opencode api get /api/model",
        "accountLimits": limits,
        "configAliases": config_aliases(config_path),
        "freeModels": free,
    }


def self_test() -> None:
    assert is_free([{"input": 0, "output": 0, "cache": {"read": 0, "write": 0}}])
    assert not is_free([])
    assert not is_free(None)
    assert not is_free([{"input": 0.1, "output": 0}])
    sample = {
        "id": "x-free", "modelID": "x-free", "providerID": "opencode", "name": "X",
        "settings": {"apiKey": "SECRET"}, "cost": [{"input": 0, "output": 0}],
        "limit": {"context": 100, "output": 10}, "status": "active",
    }
    n = normalize(sample)
    assert "SECRET" not in json.dumps(n) and "settings" not in n
    assert n["id"] == "opencode/x-free" and n["limit"] == {"context": 100, "output": 10}
    d = diff([{"id": "a", "status": "active"}], [{"id": "b", "status": "active"}])
    assert d["added"] == ["b"] and d["removed"] == ["a"]
    print("self-test OK")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="opencode 無料モデル収集")
    ap.add_argument("--provider", default="opencode")
    ap.add_argument("--input", type=Path, help="model.list の JSON ファイル（オフライン実行用）")
    ap.add_argument("--config", type=Path, default=REPO_ROOT / "opencode.json")
    ap.add_argument("--out-dir", type=Path, default=HERE / "out")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        self_test()
        return 0

    snap = collect(args.provider, args.input, args.config)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    latest = args.out_dir / "latest.json"
    prev_models = []
    if latest.is_file() and not args.input:
        try:
            prev_models = (json.loads(latest.read_text(encoding="utf-8")) or {}).get("freeModels") or []
        except (json.JSONDecodeError, UnicodeDecodeError):
            prev_models = []
    d = diff(prev_models, snap["freeModels"])
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (args.out_dir / f"snapshot-{stamp}.json").write_text(
        json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    latest.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.out_dir / "report.md").write_text(render_report(snap, d), encoding="utf-8")
    print(f"free models: {len(snap['freeModels'])} / added {len(d['added'])} / "
          f"removed {len(d['removed'])} / changed {len(d['changed'])}")
    print(f"report: {args.out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
