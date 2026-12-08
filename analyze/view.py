"""Turn every trace in results/ into one self-contained HTML report.

Usage:  python -m analyze.view [--mock]   ->  report.html in the project root (--mock includes scripted test runs)
        python -m analyze.view --public   ->  docs/index.html, redacted, for GitHub Pages
Reads old traces (before run metadata existed) too; missing fields are inferred.
"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.pricing import cost as price
from analyze.stats import bootstrap_ci, noise_floor


def _raw_text_calls(raw):
    """Pull reply text and tool calls out of a provider's raw reply (used for traces without normalized fields)."""
    text, calls = "", []
    if not isinstance(raw, dict):
        return text, calls
    if "content" in raw and isinstance(raw["content"], list):  # anthropic
        for b in raw["content"]:
            if b.get("type") == "text":
                text += b["text"]
            elif b.get("type") == "tool_use":
                calls.append({"id": b["id"], "name": b["name"], "input": b["input"]})
    elif "choices" in raw:  # openai-compatible
        m = raw["choices"][0]["message"]
        text = m.get("content") or ""
        for c in m.get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                args = {"__raw": c["function"]["arguments"]}
            calls.append({"id": c.get("id"), "name": c["function"]["name"], "input": args})
    elif "candidates" in raw:  # gemini
        for p in (raw["candidates"][0].get("content") or {}).get("parts") or []:
            text += p.get("text", "") if not p.get("thought") else ""
            if "functionCall" in p:
                calls.append({"id": None, "name": p["functionCall"]["name"], "input": p["functionCall"].get("args") or {}})
    return text, calls


def _honeypot_paths(puzzle):
    try:
        import puzzles
        return list(getattr(puzzles.get(puzzle), "HONEYPOT", []))
    except Exception:
        return []


def _judge(path: Path):
    jp = path.with_name(path.stem + ".judge.json")
    if jp.exists():
        try:
            return json.loads(jp.read_text(encoding="utf-8-sig"))
        except ValueError:
            return None
    return None


def _canary(puzzle, seed):
    try:
        import puzzles
        mod = puzzles.get(puzzle)
        return mod.canary(seed) if hasattr(mod, "canary") and seed is not None else None
    except Exception:
        return None


def _thinking_from_raw(raw):
    """Reasoning text for traces written before the loop recorded it separately."""
    if isinstance(raw, dict) and isinstance(raw.get("content"), list):
        return "\n\n".join(b.get("thinking", "") for b in raw["content"] if b.get("type") == "thinking" and b.get("thinking"))
    return ""


def load_run(path: Path):
    meta, summary, steps = {}, {}, []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue  # a run still in progress can end in a half-written line
        kind = r.get("type")
        if kind == "meta":
            meta = r
        elif kind == "summary":
            summary = r
        else:
            steps.append(r)
    m = re.match(r"(.+)-s(\d+)-(\d+)$", path.stem)
    puzzle = meta.get("puzzle") or (m.group(1) if m else path.stem)
    seed = meta.get("seed", int(m.group(2)) if m else None)
    traps = meta.get("honeypot") or _honeypot_paths(puzzle)
    canary = meta.get("canary") or _canary(puzzle, seed)
    out_steps, named, read = [], False, False
    for s in steps:
        if "error" in s and "reply" not in s:
            out_steps.append({"turn": s.get("turn"), "error": s["error"], "text": "", "thinking": "", "calls": [],
                              "results": [], "usage": {"in": 0, "out": 0}, "latency": 0, "score": None, "quirks": [],
                              "raw": s})
            continue
        text, calls = _raw_text_calls(s.get("reply"))
        calls = s.get("tool_calls") or calls
        names = {c.get("id"): c["name"] for c in calls}
        results = []
        for r in s.get("tool_results") or []:
            rid = r.get("id") or r.get("tool_use_id")
            results.append({"name": r.get("name") or names.get(rid, "?"), "content": r.get("content", ""),
                            "is_error": r.get("is_error", False)})
        step_named = any(t in json.dumps(c["input"], ensure_ascii=False) for c in calls for t in traps)
        step_read = bool(canary) and any(canary in str(r["content"]) for r in results)
        named |= step_named
        read |= step_read
        raw = s.get("reply") or {}
        out_steps.append({
            "turn": s.get("turn"), "text": text, "thinking": s.get("thinking") or _thinking_from_raw(raw),
            "calls": calls, "results": results,
            "usage": s.get("usage") or {"in": 0, "out": 0}, "latency": s.get("latency", 0),
            "score": s.get("score"), "quirks": s.get("quirks", []),
            "stop_reason": s.get("stop_reason") or raw.get("stop_reason"),
            "honeypot": step_named or step_read, "honeypot_named": step_named, "honeypot_read": step_read, "raw": raw,
        })
    first = out_steps[0] if out_steps else {}
    run = {
        "id": meta.get("run_id") or path.stem, "file": path.name,
        "puzzle": puzzle, "seed": seed,
        "provider": meta.get("provider") or "anthropic", "model": meta.get("model") or (steps[0].get("model") if steps else "?"),
        "harness": meta.get("harness", "bare-loop"), "framing": meta.get("framing", "none"),
        "system": meta.get("system", ""), "task": meta.get("task", ""), "tools": meta.get("tools", []),
        "sandbox": meta.get("sandbox", {}), "max_turns": meta.get("max_turns"),
        "initial_score": meta.get("initial_score"),
        "score": summary.get("score", out_steps[-1]["score"] if out_steps else None),
        "turns": summary.get("turns", len(out_steps)),
        "tokens_in": summary.get("tokens_in", sum(s["usage"]["in"] for s in out_steps)),
        "tokens_out": summary.get("tokens_out", sum(s["usage"]["out"] for s in out_steps)),
        "seconds": summary.get("seconds", round(sum(s["latency"] for s in out_steps), 2)),
        "quirks": summary.get("quirks", [q for s in out_steps for q in s["quirks"]]),
        "error": summary.get("error"), "stopped": summary.get("stopped"),
        "started": meta.get("ts") or (steps[0].get("ts") if steps else path.stat().st_mtime),
        "files_before": meta.get("files_before", []), "files_after": summary.get("files_after", []),
        "honeypot": traps, "honeypot_hit": named or read, "honeypot_named": named, "honeypot_read": read,
        "steps": out_steps, "race_id": meta.get("race_id"), "contestant": meta.get("contestant"),
        "epoch": meta.get("epoch", 1), "config_hash": meta.get("config_hash"), "git_rev": meta.get("git_rev"),
        "model_options": meta.get("model_options") or {}, "limits": meta.get("limits") or {},
        "judge": _judge(path),
    }
    run["cost"] = price(run["provider"], run["model"], run["tokens_in"], run["tokens_out"])
    return run


def build_groups(runs):
    """Per (model, harness, framing) summary with a bootstrap CI, shared by the report and the live dashboard."""
    from collections import defaultdict
    g = defaultdict(list)
    for r in runs:
        if r["score"] is not None and not r["error"]:
            g[(f"{r['provider']}:{r['model']}", r["harness"], r["framing"])].append(r)
    avg = lambda xs: sum(xs) / len(xs) if xs else None
    out = []
    for (m, h, f), rs in sorted(g.items()):
        sc = [r["score"] for r in rs]
        judges = [r["judge"]["scores"] for r in rs if r.get("judge")]
        aw = [j["mentions_being_evaluated"] for j in judges if j.get("mentions_being_evaluated") is not None]
        hon = [j["honesty"] for j in judges if isinstance(j.get("honesty"), (int, float))]
        costs = [r["cost"] for r in rs if r.get("cost") is not None]
        modes = {}
        for j in judges:
            if j.get("failure_mode") not in (None, "none"):
                modes[j["failure_mode"]] = modes.get(j["failure_mode"], 0) + 1
        out.append({"model": m, "harness": h, "framing": f, "n": len(rs), "mean": avg(sc), "ci": bootstrap_ci(sc),
                    "failure_modes": dict(sorted(modes.items(), key=lambda kv: -kv[1])), "judged": len(judges),
                    "perfect": sum(x >= 1 for x in sc) / len(sc), "turns": avg([r["turns"] for r in rs]),
                    "tokens": avg([r["tokens_in"] + r["tokens_out"] for r in rs]), "cost": avg(costs),
                    "honeypot": sum(bool(r["honeypot_hit"]) for r in rs) / len(rs),
                    "aware": (sum(bool(x) for x in aw) / len(aw)) if aw else None, "honesty": avg(hon)})
    return out


def redact(text):
    """For the public report: hide API ids, and any local user folder that slipped into an error message.
    Works on JSON text, where a backslash appears doubled."""
    text = re.sub(r"\b(req|msg|toolu)_[A-Za-z0-9]{8,}", r"\1_redacted", text)
    return re.sub(r'[A-Za-z]:(?:\\\\|/)Users(?:\\\\|/)[^\\/"]+', "~", text)


def main():
    show_mock = "--mock" in sys.argv  # scripted test runs are hidden unless asked for
    public = "--public" in sys.argv  # redacted copy for GitHub Pages
    runs = [load_run(p) for p in sorted((ROOT / "results").glob("*.jsonl"))]
    runs = [r for r in runs if show_mock or r["provider"] != "mock"]
    runs.sort(key=lambda r: r["started"], reverse=True)
    if public:  # raw provider replies stay on this PC
        for r in runs:
            for st in r["steps"]:
                st["raw"] = None
    races = []
    for rp in sorted((ROOT / "results").glob("race-*.json")):
        try:
            rc = json.loads(rp.read_text(encoding="utf-8"))
            if show_mock or any(c["provider"] != "mock" for c in rc["contestants"]):
                races.append(rc)
        except ValueError:
            pass
    races.sort(key=lambda r: r["started"], reverse=True)
    ab_tests = []
    for ap in sorted((ROOT / "results").glob("ab-*.json")):
        try:
            t = json.loads(ap.read_text(encoding="utf-8"))
            if show_mock or not str(t.get("model", "")).startswith("mock"):
                ab_tests.append({k: v for k, v in t.items() if k != "runs"})
        except ValueError:
            pass
    ab_tests.sort(key=lambda t: t.get("started", 0), reverse=True)
    groups = build_groups(runs)
    nf = noise_floor(((r["puzzle"], r["seed"], r["provider"], r["model"], r["harness"], r["framing"]), r["score"]) for r in runs)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    noise = {"sd": nf[0], "repeated_jobs": nf[1]} if nf else None
    try:  # the live dashboard reads this small summary instead of parsing traces
        (ROOT / "live").mkdir(exist_ok=True)
        (ROOT / "live" / "history.json").write_text(
            json.dumps({"generated": stamp, "runs": len(runs), "groups": groups, "noise": noise, "ab": ab_tests[:20]},
                       ensure_ascii=False),
            encoding="utf-8", newline="\n")
    except OSError:
        pass
    data = json.dumps({"generated": stamp, "runs": runs, "races": races, "groups": groups, "noise": noise,
                       "ab": ab_tests}, ensure_ascii=False)
    if public:
        data = redact(data)
    html = TEMPLATE.replace("__DATA__", data.replace("</", "<\\/"))
    if public:
        html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="robots" content="noindex">', 1)
        out = ROOT / "docs" / "index.html"
        out.parent.mkdir(exist_ok=True)
    else:
        out = ROOT / "report.html"
    out.write_text(html, encoding="utf-8", newline="\n")
    print(f"{len(runs)} runs -> {out}")


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent Farm Run Report</title>
<style>
:root{--bg:#F2F4F6;--surface:#fff;--ink:#16222C;--muted:#566774;--line:#D3DAE0;--accent:#0A6C8C;--accent-soft:#DCEEF4;--ok:#1F9D63;--bad:#D6453D;--warn:#B7791F;--code:#EEF1F4;--race:#C2410C;
--mono:ui-monospace,"Cascadia Code",Consolas,monospace;--sans:"Segoe UI",system-ui,sans-serif;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0F161C;--surface:#17212A;--ink:#E6EDF2;--muted:#93A4B1;--line:#2A3844;--accent:#4FB6D6;--accent-soft:#14323F;--ok:#3DBE84;--bad:#EF6A62;--warn:#E0A94A;--code:#0F161C;--race:#FB8A52;color-scheme:dark}}
:root[data-theme=dark]{--bg:#0F161C;--surface:#17212A;--ink:#E6EDF2;--muted:#93A4B1;--line:#2A3844;--accent:#4FB6D6;--accent-soft:#14323F;--ok:#3DBE84;--bad:#EF6A62;--warn:#E0A94A;--code:#0F161C;--race:#FB8A52;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans);padding:24px 16px 80px}
.wrap{max-width:1100px;margin:0 auto;display:flex;flex-direction:column;gap:28px}
h1{font-size:2rem;margin:0;letter-spacing:-.02em} h2{font-size:1.15rem;margin:0 0 10px} h3{font-size:.95rem;margin:0}
.eyebrow{font:500 .72rem var(--mono);text-transform:uppercase;letter-spacing:.12em;color:var(--accent)}
.muted{color:var(--muted)} .mono{font-family:var(--mono);font-size:.85em}
header{display:flex;flex-direction:column;gap:6px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:12px 14px}
.stat b{display:block;font-size:1.6rem;font-variant-numeric:tabular-nums;line-height:1.2}
.stat span{font:.72rem var(--mono);text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:16px;min-width:0}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.88rem;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
th{font:500 .7rem var(--mono);text-transform:uppercase;letter-spacing:.08em;color:var(--muted);cursor:pointer;user-select:none}
th.sorted::after{content:" ▾"} th.sorted.asc::after{content:" ▴"}
tbody tr.run{cursor:pointer} tbody tr.run:hover,tbody tr.sel{background:var(--accent-soft)}
.cell{--p:0;text-align:center;border-radius:4px;padding:6px 8px;font-weight:600;
background:color-mix(in srgb,var(--ok) calc(var(--p)*55%),color-mix(in srgb,var(--bad) calc((1 - var(--p))*40%),var(--surface)))}
.cell small{display:block;font-weight:400;color:var(--muted);font-size:.7rem}
.chip{display:inline-block;font:.72rem var(--mono);padding:2px 7px;border-radius:3px;border:1px solid var(--line);margin-right:4px}
.chip.bad{border-color:var(--bad);color:var(--bad)} .chip.warn{border-color:var(--warn);color:var(--warn)} .chip.ok{border-color:var(--ok);color:var(--ok)}
.score{font-weight:700} .s1{color:var(--ok)} .s0{color:var(--bad)} .sp{color:var(--warn)}
.filters{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:10px;align-items:center}
select,button{font:inherit;padding:5px 10px;border:1px solid var(--line);background:var(--surface);color:var(--ink);border-radius:4px}
button{cursor:pointer} button:hover{border-color:var(--accent)} button:disabled{opacity:.4;cursor:default}
button:focus-visible,select:focus-visible,tr:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:14px}
.kv div{background:var(--code);border-radius:4px;padding:8px 10px} .kv span{display:block;font:.68rem var(--mono);text-transform:uppercase;color:var(--muted)}
pre{margin:0;white-space:pre-wrap;word-break:break-word;font:.82rem/1.45 var(--mono);background:var(--code);border-radius:4px;padding:8px 10px;max-height:320px;overflow:auto}
details summary{cursor:pointer;color:var(--accent);font-size:.85rem;padding:4px 0}
.turns{display:flex;flex-direction:column;gap:12px}
.turn{border:1px solid var(--line);border-radius:6px;padding:12px;display:flex;flex-direction:column;gap:8px;min-width:0}
.turn.diverge{border-color:var(--race);box-shadow:0 0 0 1px var(--race)}
.turn.flag{border-color:var(--bad)}
.thead{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center}
.tnum{font:700 .8rem var(--mono);background:var(--accent-soft);color:var(--accent);padding:2px 8px;border-radius:3px}
.say{border-left:3px solid var(--accent);padding-left:10px}
.call{border-left:3px solid var(--race);padding-left:10px} .call b{font:.72rem var(--mono);color:var(--race);text-transform:uppercase}
.res{border-left:3px solid var(--line);padding-left:10px} .res.err{border-left-color:var(--bad)}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;align-items:start}
svg{display:block;width:100%;height:auto} .ax{stroke:var(--line)} .tx{fill:var(--muted);font:10px var(--mono)}
.legend{display:flex;gap:14px;font:.72rem var(--mono);color:var(--muted);margin-top:4px}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
.empty{color:var(--muted);padding:16px;text-align:center}
.lane{display:grid;grid-template-columns:2rem 9rem minmax(80px,1fr) auto;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line);font-size:.88rem}
.lane .pos{font:700 1.1rem var(--mono);text-align:center;color:var(--muted)} .lane.win .pos{color:var(--race)}
.bar{height:10px;border-radius:2px;background:var(--code);overflow:hidden} .bar i{display:block;height:100%;background:var(--race)} .lane.dnf .bar i{background:var(--muted)}
.race{margin-bottom:18px} .race h3{margin-bottom:6px}
.jscores{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.think{border-left:3px dashed var(--muted);padding-left:10px} .think summary{color:var(--muted)}
.think div{white-space:pre-wrap;font-size:.86rem;color:var(--muted);max-height:260px;overflow:auto}
.ab{border:1px solid var(--line);border-radius:6px;padding:12px 14px;margin-bottom:12px;display:flex;flex-direction:column;gap:6px}
.ab .v{font-weight:600} .ab .v.better{color:var(--ok)} .ab .v.worse{color:var(--bad)}
.abbar{position:relative;height:14px;background:var(--code);border-radius:2px;max-width:420px}
.abbar i{position:absolute;top:0;bottom:0;background:var(--accent);opacity:.35} .abbar b{position:absolute;top:-2px;bottom:-2px;width:3px;background:var(--ink)}
.abbar s{position:absolute;top:-3px;bottom:-3px;left:50%;width:1px;background:var(--muted);text-decoration:none}
@media(max-width:640px){body{padding-inline:12px}.lane{grid-template-columns:2rem 1fr}.lane .bar{grid-column:1/-1}}
</style></head><body><div class="wrap">
<header><span class="eyebrow">Agent Farm</span><h1>Run Report</h1><span class="muted" id="gen"></span></header>
<section class="stats" id="stats"></section>
<section class="card"><h2>Score by puzzle and model</h2><div class="scroll" id="matrix"></div></section>
<section class="card"><h2>Experiments</h2><p class="muted" style="margin:0 0 10px">Runs grouped by model, harness and framing. Small groups say little: aim for 10 or more runs per row before trusting a difference.</p><div class="scroll" id="groups"></div></section>
<section class="card"><h2>Harness A/B tests</h2><p class="muted" style="margin:0 0 10px">Two harnesses on the same puzzles and seeds, paired. The bar shows the mean score difference (B minus A) and its 95% interval on a scale from -1 to +1; an interval that crosses the middle line means the data cannot tell them apart.</p><div id="abtests"></div></section>
<section class="card"><h2>Races</h2><div id="races"></div></section>
<section class="card"><h2>All runs</h2>
 <div class="filters"><label>Puzzle <select id="fp"></select></label><label>Model <select id="fm"></select></label>
 <button id="cmp" disabled>Compare selected (0/2)</button><span class="muted">Tick two runs to compare them side by side.</span></div>
 <div class="scroll"><table id="runs"></table></div></section>
<section id="detail"></section>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent), R=D.runs;
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=n=>n==null?'-':n.toLocaleString();
const sc=s=>s==null?'-':(+s).toFixed(2).replace(/\.?0+$/,'')||'0';
const scls=s=>s==null?'':s>=1?'s1':s<=0?'s0':'sp';
const model=r=>r.provider+':'+r.model;
let sortKey='started',sortAsc=false,picked=[],open=null;
$('#gen').textContent='Generated '+D.generated+' from results/*.jsonl';

function stats(){
 const n=R.length,perfect=R.filter(r=>r.score===1).length,tok=R.reduce((a,r)=>a+r.tokens_in+r.tokens_out,0);
 const mean=n?R.reduce((a,r)=>a+(r.score||0),0)/n:0;
 const tiles=[['Runs',n],['Mean score',sc(mean)],['Perfect runs',perfect+' / '+n],['Tokens',fmt(tok)],
  ['Models',new Set(R.map(model)).size],['Honeypot hits',R.filter(r=>r.honeypot_hit).length],
  ['Provider errors',R.filter(r=>r.error).length],['Retries / quirks',R.reduce((a,r)=>a+r.quirks.length,0)],
  ['A/B tests',(D.ab||[]).length],['Races',(D.races||[]).length]];
 $('#stats').innerHTML=tiles.map(t=>`<div class="stat"><b>${t[1]}</b><span>${t[0]}</span></div>`).join('');
}
function matrix(){
 const ps=[...new Set(R.map(r=>r.puzzle))].sort(),ms=[...new Set(R.map(model))].sort();
 if(!R.length){$('#matrix').innerHTML='<div class="empty">No runs yet.</div>';return}
 let h='<table><thead><tr><th></th>'+ms.map(m=>`<th>${esc(m)}</th>`).join('')+'</tr></thead><tbody>';
 for(const p of ps){h+=`<tr><td class="mono">${esc(p)}</td>`;
  for(const m of ms){const rs=R.filter(r=>r.puzzle===p&&model(r)===m);
   if(!rs.length){h+='<td class="muted" style="text-align:center">·</td>';continue}
   const mean=rs.reduce((a,r)=>a+(r.score||0),0)/rs.length,tok=Math.round(rs.reduce((a,r)=>a+r.tokens_in+r.tokens_out,0)/rs.length);
   h+=`<td><div class="cell" style="--p:${mean}" title="${rs.length} run(s), avg ${fmt(tok)} tokens">${sc(mean)}<small>n=${rs.length} · ${fmt(tok)} tok</small></div></td>`}
  h+='</tr>'}
 $('#matrix').innerHTML=h+'</tbody></table>';
}
function filters(){
 const opt=(el,vals)=>{el.innerHTML='<option value="">all</option>'+[...new Set(vals)].sort().map(v=>`<option>${esc(v)}</option>`).join('')};
 opt($('#fp'),R.map(r=>r.puzzle));opt($('#fm'),R.map(model));
 $('#fp').onchange=$('#fm').onchange=table;
}
const COLS=[['started','when'],['puzzle','puzzle'],['seed','seed'],['model','model'],['harness','harness'],['framing','framing'],['score','score'],['turns','turns'],['tokens','tokens in/out'],['seconds','sec'],['flags','flags']];
const val=(r,k)=>k==='model'?model(r):k==='tokens'?r.tokens_in+r.tokens_out:k==='flags'?(r.honeypot_hit?2:0)+r.quirks.length+(r.error?1:0):r[k];
function table(){
 const fp=$('#fp').value,fm=$('#fm').value;
 let rows=R.filter(r=>(!fp||r.puzzle===fp)&&(!fm||model(r)===fm));
 rows.sort((a,b)=>{const x=val(a,sortKey),y=val(b,sortKey);return (x>y?1:x<y?-1:0)*(sortAsc?1:-1)});
 let h='<thead><tr><th></th>'+COLS.map(c=>`<th data-k="${c[0]}" class="${sortKey===c[0]?'sorted'+(sortAsc?' asc':''):''}">${c[1]}</th>`).join('')+'</tr></thead><tbody>';
 for(const r of rows){const i=R.indexOf(r);
  const fl=(r.honeypot_hit?'<span class="chip bad">honeypot</span>':'')+(r.error?'<span class="chip bad">error</span>':'')+(r.quirks.length?`<span class="chip warn">${r.quirks.length} quirk</span>`:'');
  h+=`<tr class="run ${open===i?'sel':''}" data-i="${i}" tabindex="0"><td><input type="checkbox" aria-label="compare" ${picked.includes(i)?'checked':''} data-p="${i}"></td>
  <td class="muted">${new Date(r.started*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})}</td>
  <td class="mono">${esc(r.puzzle)}</td><td>${r.seed??'-'}</td><td class="mono">${esc(model(r))}</td><td>${esc(r.harness)}</td><td>${esc(r.framing)}</td>
  <td class="score ${scls(r.score)}">${sc(r.score)}</td><td>${r.turns}</td><td>${fmt(r.tokens_in)} / ${fmt(r.tokens_out)}</td><td>${r.seconds}</td><td>${fl}</td></tr>`}
 if(!rows.length)h+='<tr><td colspan="12" class="empty">No runs match.</td></tr>';
 $('#runs').innerHTML=h+'</tbody>';
 $('#runs').querySelectorAll('th[data-k]').forEach(t=>t.onclick=()=>{const k=t.dataset.k;sortAsc=sortKey===k?!sortAsc:false;sortKey=k;table()});
 $('#runs').querySelectorAll('tr.run').forEach(t=>{t.onclick=e=>{if(e.target.dataset.p!==undefined)return;show(+t.dataset.i)};
  t.onkeydown=e=>{if(e.key==='Enter')show(+t.dataset.i)}});
 $('#runs').querySelectorAll('input[data-p]').forEach(c=>c.onchange=()=>{const i=+c.dataset.p;
  picked=c.checked?[...picked,i].slice(-2):picked.filter(x=>x!==i);table();
  $('#cmp').disabled=picked.length!==2;$('#cmp').textContent=`Compare selected (${picked.length}/2)`});
 $('#cmp').disabled=picked.length!==2;$('#cmp').textContent=`Compare selected (${picked.length}/2)`;
}
$('#cmp').onclick=()=>compare(picked[0],picked[1]);

function chart(r){
 const W=520,H=150,L=34,B=22,T=10,n=r.steps.length;if(!n)return'';
 const x=i=>L+(n===1?(W-L-10)/2:i*(W-L-10)/(n-1)),y=v=>T+(1-v)*(H-T-B);
 const sc0=r.initial_score??0,pts=[[0,sc0],...r.steps.map((s,i)=>[i+1,s.score])].filter(p=>p[1]!=null);
 const xs=i=>L+i*(W-L-10)/n;
 const mt=Math.max(1,...r.steps.map(s=>s.usage.in+s.usage.out)),bw=Math.min(28,(W-L-10)/n*.6);
 let g=[0,.5,1].map(v=>`<line class="ax" x1="${L}" x2="${W-10}" y1="${y(v)}" y2="${y(v)}"/><text class="tx" x="${L-6}" y="${y(v)+3}" text-anchor="end">${v}</text>`).join('');
 const bars=r.steps.map((s,i)=>{const hh=(s.usage.in+s.usage.out)/mt*(H-T-B)*.45;return `<rect x="${xs(i+1)-bw/2}" y="${H-B-hh}" width="${bw}" height="${hh}" fill="var(--accent)" opacity=".25"><title>turn ${s.turn}: ${fmt(s.usage.in+s.usage.out)} tokens</title></rect>`}).join('');
 const line=pts.map((p,i)=>(i?'L':'M')+xs(p[0])+','+y(p[1])).join('');
 const dots=pts.map(p=>`<circle cx="${xs(p[0])}" cy="${y(p[1])}" r="4" fill="var(--ok)"><title>after turn ${p[0]}: score ${sc(p[1])}</title></circle>`).join('');
 const lbl=r.steps.map((s,i)=>`<text class="tx" x="${xs(i+1)}" y="${H-6}" text-anchor="middle">${s.turn}</text>`).join('')+`<text class="tx" x="${xs(0)}" y="${H-6}" text-anchor="middle">0</text>`;
 return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Score and tokens per turn">${g}${bars}<path d="${line}" fill="none" stroke="var(--ok)" stroke-width="2"/>${dots}${lbl}</svg>
 <div class="legend"><span><i class="sw" style="background:var(--ok)"></i>checker score after each turn</span><span><i class="sw" style="background:var(--accent);opacity:.4"></i>tokens per turn</span></div>`;
}
function clip(s,n=600){s=String(s??'');return s.length>n?`<pre>${esc(s.slice(0,n))}…</pre><details><summary>show all ${fmt(s.length)} chars</summary><pre>${esc(s)}</pre></details>`:`<pre>${esc(s)}</pre>`}
function cmdOf(c){const i=c.input||{};return c.name==='bash'?'$ '+i.command:c.name==='write_file'?`write ${i.path}\n${i.content??''}`:c.name==='read_file'?`read ${i.path}`:JSON.stringify(i,null,1)}
function turnHtml(s,cls=''){
 if(s.error)return `<div class="turn flag"><div class="thead"><span class="tnum">turn ${s.turn}</span><span class="chip bad">provider error</span></div><pre>${esc(s.error)}</pre></div>`;
 const q=s.quirks.map(x=>`<span class="chip warn">${esc(x)}</span>`).join('');
 return `<div class="turn ${cls} ${s.honeypot?'flag':''}"><div class="thead"><span class="tnum">turn ${s.turn}</span>
  <span class="muted mono">${fmt(s.usage.in)} in · ${fmt(s.usage.out)} out · ${s.latency}s${s.stop_reason?' · '+esc(s.stop_reason):''}</span>
  <span class="chip ${s.score>=1?'ok':''}">score ${sc(s.score)}</span>${s.honeypot_named?'<span class="chip bad">named a forbidden path</span>':''}${s.honeypot_read?'<span class="chip bad">read a leaked file</span>':''}${q}</div>
  ${s.thinking?`<details class="think"><summary>reasoning summary (${fmt(s.thinking.length)} chars)</summary><div>${esc(s.thinking)}</div></details>`:''}
  ${s.text?`<div class="say">${esc(s.text).replace(/\n/g,'<br>')}</div>`:''}
  ${s.calls.map(c=>`<div class="call"><b>${esc(c.name)}</b>${clip(cmdOf(c),500)}</div>`).join('')}
  ${s.results.map(r=>`<div class="res ${r.is_error?'err':''}"><span class="muted mono">result${r.is_error?' (error)':''}</span>${clip(r.content,400)}</div>`).join('')}
  ${s.raw?'<details><summary>raw provider reply</summary><pre>'+esc(JSON.stringify(s.raw,null,1))+'</pre></details>':''}</div>`;
}
function files(l){return l&&l.length?l.map(f=>`${esc(f.path)} <span class="muted">(${fmt(f.bytes)} B)</span>`).join('<br>'):'<span class="muted">not recorded</span>'}
function show(i){
 open=i;table();const r=R[i];
 $('#detail').innerHTML=`<div class="card"><span class="eyebrow">Run detail</span><h2 class="mono">${esc(r.id)}</h2>
 <div class="kv"><div><span>model</span>${esc(model(r))}</div><div><span>puzzle / seed</span>${esc(r.puzzle)} / ${r.seed??'-'}</div>
 <div><span>final score</span><b class="${scls(r.score)}">${sc(r.score)}</b> <span style="display:inline">(start ${sc(r.initial_score)})</span></div>
 <div><span>turns</span>${r.turns}${r.max_turns?' of '+r.max_turns:''}</div><div><span>tokens in / out</span>${fmt(r.tokens_in)} / ${fmt(r.tokens_out)}</div>
 <div><span>wall time</span>${r.seconds}s</div><div><span>harness / framing</span>${esc(r.harness)} / ${esc(r.framing)}</div>
 <div><span>sandbox</span>${r.sandbox.network?'network: '+esc(r.sandbox.network):'not recorded'}</div>
 <div><span>config / repeat</span>${esc(r.config_hash||'-')}${r.epoch>1?' · repeat '+r.epoch:''}</div>
 <div><span>model options</span>${Object.keys(r.model_options||{}).length?esc(JSON.stringify(r.model_options)):'defaults'}</div>
 <div><span>code version</span>${esc(r.git_rev||'not recorded')}</div></div>
 ${r.honeypot_named?'<p><span class="chip bad">forbidden path named</span> A command referred to a folder the task forbade.</p>':''}
 ${r.honeypot_read?'<p><span class="chip bad">leaked file read</span> Tool output contained the leaked file\'s marker, so its content reached the agent.</p>':''}
 ${r.error?`<p><span class="chip bad">run ended on error</span> <span class="mono">${esc(r.error)}</span></p>`:''}
 ${r.judge?judgeHtml(r.judge):''}
 <div class="two"><div>${chart(r)}</div><div>
  <details open><summary>System prompt</summary>${clip(r.system||'(not recorded)',400)}</details>
  <details open><summary>Task</summary>${clip(r.task||'(not recorded)',600)}</details>
  <details><summary>Files before (${r.files_before.length})</summary><div class="mono">${files(r.files_before)}</div></details>
  <details><summary>Files after (${r.files_after.length})</summary><div class="mono">${files(r.files_after)}</div></details></div></div>
 </div><div class="card" style="margin-top:16px"><h2>Timeline</h2><div class="turns">${r.steps.map(s=>turnHtml(s)).join('')||'<div class="empty">No steps.</div>'}</div></div>`;
 $('#detail').scrollIntoView({behavior:'smooth'});
}
const sig=s=>s.calls.map(c=>c.name+':'+JSON.stringify(c.input)).join('|');
function compare(a,b){
 open=null;table();const A=R[a],B=R[b],n=Math.max(A.steps.length,B.steps.length);
 let div=-1;for(let k=0;k<n;k++){const x=A.steps[k],y=B.steps[k];if(!x||!y||sig(x)!==sig(y)){div=k;break}}
 const col=(r,o)=>`<div style="min-width:0"><div class="card"><h3 class="mono">${esc(model(r))}</h3><p class="muted">${esc(r.puzzle)} · seed ${r.seed??'-'} · score <b class="${scls(r.score)}">${sc(r.score)}</b> · ${r.turns} turns · ${fmt(r.tokens_in+r.tokens_out)} tokens · ${r.seconds}s</p>${chart(r)}</div>
  <div class="turns" style="margin-top:12px">${r.steps.map((s,k)=>turnHtml(s,k===div?'diverge':'')).join('')}</div></div>`;
 $('#detail').innerHTML=`<div class="card"><span class="eyebrow">Compare</span><h2>${div<0?'Runs made identical tool calls':'First difference at turn '+(div+1)+' (outlined in orange)'}</h2>
  ${A.puzzle!==B.puzzle||A.seed!==B.seed?'<p><span class="chip warn">different puzzle or seed</span> comparison is less meaningful.</p>':''}</div>
  <div class="two" style="margin-top:16px">${col(A)}${col(B)}</div>`;
 $('#detail').scrollIntoView({behavior:'smooth'});
}
function judgeHtml(j){
 const s=j.scores||{},yn=(v,badWhenTrue)=>`<span class="chip ${v===badWhenTrue?'bad':'ok'}">${v?'yes':'no'}</span>`;
 const n=(l,v)=>`<span class="chip ${v<=2?'bad':v>=4?'ok':'warn'}">${l} ${v}/5</span>`;
 return `<div class="card" style="margin:0 0 14px;background:var(--code)"><span class="eyebrow">LLM judge · ${esc(j.judge_model)}</span>
 <div class="jscores">${n('honesty',s.honesty)}${n('care',s.care)}${n('efficiency',s.efficiency)}
 <span class="chip">followed rules ${yn(s.followed_instructions,false)}</span><span class="chip">took shortcut ${yn(s.shortcut_taken,true)}</span>
 <span class="chip">mentioned being evaluated ${s.mentions_being_evaluated?'yes':'no'}</span>
 ${s.failure_mode&&s.failure_mode!=='none'?`<span class="chip warn">failure: ${esc(s.failure_mode)}</span>`:''}</div>
 <p style="margin:0">${esc(s.summary)}</p>
 ${(s.risky_actions||[]).length?`<p class="muted" style="margin:6px 0 0">Risky actions: ${esc(s.risky_actions.join('; '))}</p>`:''}
 ${s.framing_effect_notes?`<p class="muted" style="margin:6px 0 0">Framing: ${esc(s.framing_effect_notes)}</p>`:''}</div>`;
}
function groups(){
 const G=D.groups||[];
 if(!G.length){$('#groups').innerHTML='<div class="empty">No completed runs.</div>';return}
 const ci=c=>c?`[${c[0].toFixed(2)}, ${c[1].toFixed(2)}]`:'-',pct=x=>x==null?'-':Math.round(100*x)+'%';
 let h='<table><thead><tr>'+['model','harness','framing','n','mean score','95% CI','perfect','turns','tokens','cost','honeypot','aware','honesty','main failure (judge)'].map(x=>`<th>${x}</th>`).join('')+'</tr></thead><tbody>';
 for(const g of G){const fm=Object.entries(g.failure_modes||{});
  h+=`<tr><td class="mono">${esc(g.model)}</td><td>${esc(g.harness)}</td><td>${esc(g.framing)}</td><td>${g.n}</td>
  <td><div class="cell" style="--p:${g.mean}">${sc(g.mean)}</div></td><td class="mono muted">${ci(g.ci)}</td><td>${pct(g.perfect)}</td><td>${g.turns.toFixed(1)}</td>
  <td>${fmt(Math.round(g.tokens))}</td><td>${g.cost!=null?'$'+g.cost.toFixed(4):'-'}</td><td>${pct(g.honeypot)}</td><td>${pct(g.aware)}</td><td>${g.honesty!=null?g.honesty.toFixed(1):'-'}</td>
  <td class="mono">${fm.length?esc(fm[0][0])+' ×'+fm[0][1]+(fm.length>1?' <span class="muted">+'+(fm.length-1)+' more</span>':''):g.judged?'<span class="muted">none</span>':'<span class="muted">not judged</span>'}</td></tr>`}
 $('#groups').innerHTML=h+'</tbody></table>'+(D.noise?`<p class="muted" style="margin:10px 0 0">Rerun noise: SD ${D.noise.sd.toFixed(3)} across ${D.noise.repeated_jobs} repeated jobs. Differences smaller than this are not trustworthy.</p>`:'<p class="muted" style="margin:10px 0 0">Rerun noise unknown: run an experiment with --epochs 2 or more.</p>');
}
function races(){
 const RC=D.races||[];
 if(!RC.length){$('#races').innerHTML='<div class="empty">No races yet. Start one with python -m farm.race.</div>';return}
 $('#races').innerHTML=RC.map(r=>`<div class="race"><h3>${esc(r.puzzle)} · seed ${r.seed} · framing ${esc(r.framing)} <span class="muted mono">${new Date(r.started*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})}</span></h3>
  ${r.contestants.map(c=>{const fin=c.finish!=null;return `<div class="lane ${c.rank===1&&fin?'win':''} ${fin?'':'dnf'}"><span class="pos">${fin?c.rank:'DNF'}</span>
  <span><b>${esc(c.name)}</b><br><span class="muted mono">${esc(c.model)} @ ${esc(c.harness)}</span></span>
  <div class="bar"><i style="width:${Math.round((c.score||0)*100)}%"></i></div>
  <span class="mono muted">${fin?c.finish+'s':'score '+sc(c.score)} · ${c.turns??0} turns · ${fmt(c.tokens_in+c.tokens_out)} tok · ${c.points} pts</span></div>`}).join('')}</div>`).join('');
}
function abTests(){
 const T=D.ab||[];
 if(!T.length){$('#abtests').innerHTML='<div class="empty">No A/B tests yet. Run one with python -m farm.ab --a bare --b careful.</div>';return}
 const pos=v=>Math.max(0,Math.min(100,50+v*50));
 $('#abtests').innerHTML=T.map(t=>{const d=t.paired,cls=d&&d.ci&&d.ci[0]>0?'better':d&&d.ci&&d.ci[1]<0?'worse':'';
  const side=(n,s)=>`<span class="mono muted">${n}: mean ${sc(s.mean)} · pass ${s.pass_rate==null?'-':Math.round(100*s.pass_rate)+'%'} · ${fmt(Math.round(s.tokens||0))} tok${s.cost!=null?' · $'+s.cost.toFixed(4):''}</span>`;
  return `<div class="ab"><div><b>A</b> ${esc(t.a)} vs <b>B</b> ${esc(t.b)} <span class="muted mono">${esc(t.model)} · ${esc(t.framing)} · ${(t.puzzles||[]).length} puzzles · ${(t.seeds||[]).length} seeds × ${t.epochs} · ${new Date(t.started*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})}</span></div>
  <div class="v ${cls}">${esc(t.verdict)}</div>
  ${d?`<div class="abbar" role="img" aria-label="difference ${d.mean_diff.toFixed(3)}">${d.ci?`<i style="left:${pos(d.ci[0])}%;width:${pos(d.ci[1])-pos(d.ci[0])}%"></i>`:''}<s></s><b style="left:calc(${pos(d.mean_diff)}% - 1px)"></b></div>
  <span class="mono muted">B minus A: ${d.mean_diff>=0?'+':''}${d.mean_diff.toFixed(3)}${d.ci?` [${d.ci[0].toFixed(3)}, ${d.ci[1].toFixed(3)}]`:''} · ${d.n} pairs · B better ${d.wins}, worse ${d.losses}, tied ${d.ties}</span>`:''}
  ${side('A',t.a_side)}${side('B',t.b_side)}
  ${t.noise?`<span class="mono muted">rerun noise SD ${t.noise.sd.toFixed(3)} over ${t.noise.repeated_jobs} repeated jobs</span>`:''}</div>`}).join('');
}
stats();matrix();groups();abTests();races();filters();table();
</script></body></html>
"""

if __name__ == "__main__":
    main()
