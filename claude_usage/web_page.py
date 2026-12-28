"""The dashboard page: turns shapes.PageData into one complete HTML document.

Pure: no I/O, no network, nothing external in the page. It works with JavaScript off; the only
script reloads the page, never while a control is in use or a file is chosen. The server sends a strict Content-Security-Policy, so there are no
style attributes or inline handlers: bars are SVG, colours are classes, and the <style> and
<script> elements carry NONCE, which the server replaces.
"""
import datetime as dt
import html
import math
from urllib.parse import urlencode

from . import shapes

NONCE = "{{NONCE}}"
WEEK_CHOICES = (4, 8, 12)
FAMILIES = ("Opus", "Fable", "Sonnet", "Haiku", "Mythos", "Other")  # stack order; each has its own colour
METHOD_NAMES = {"pace": "Recent pace", "routine": "Weekly routine", "odds": "Odds from past windows"}
ALERT_BASIS = {"pace": "Estimated from your recent pace.", "routine": "Estimated from your weekly routine.",
               "odds": "Estimated from your past windows.", "all": "At least two methods agree."}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
CSV_FILES = ("weekly.csv", "daily.csv", "replies.csv")
WARN_PCT, CRIT_PCT = 70, 90
TOP_PROJECTS = 6
TOP_MACHINES = 8
STALE_DAYS = 7  # an import older than this gets a warning
FILTERS = ("model", "project", "machine")  # query parameters and Report fields

CSS = """
:root{color-scheme:light;
--page:#f6f6f4;--surface:#ffffff;--surface-2:#fafaf9;--ink:#191919;--ink-2:#666666;--ink-3:#8a8a8a;
--grid:#e7e7e7;--axis:#c2c2c2;--border:rgba(11,11,11,.10);
--opus:#257de0;--fable:#f47230;--sonnet:#00b894;--haiku:#6a4ce2;--mythos:#ee7fac;--other:#727272;--proj:#9a9a9a;
--good:#0aac23;--warn:#fbb315;--crit:#dc3c3d;
--warn-bg:#fff6e0;--warn-bd:#f2c45a;--warn-ink:#5c4000;
--h0:#f0f1f3;--h1:#cce3fd;--h2:#9dc8f7;--h3:#519ced;--h4:#2370cd;--h5:#0f4a96;
--accent-bg:#eef4fd;--accent-ink:#1b64be;}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;
--page:#0b0b0b;--surface:#191919;--surface-2:#202020;--ink:#efefef;--ink-2:#9c9c9c;--ink-3:#7a7a7a;
--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);
--opus:#338ced;--fable:#e76624;--sonnet:#00a888;--haiku:#9887ef;--mythos:#e24d8b;--other:#b5b5b5;--proj:#7a7a7a;
--warn-bg:#2a2210;--warn-bd:#6b5317;--warn-ink:#f5d27a;
--h0:#242424;--h1:#0e3d7e;--h2:#1757ac;--h3:#2370cd;--h4:#519ced;--h5:#9dc8f7;
--accent-bg:#16263b;--accent-ink:#84b9f3;}}
*{box-sizing:border-box}
html,body{margin:0}
body{background:var(--page);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.wrap{max-width:1200px;margin:0 auto;padding:20px 24px 28px;overflow-wrap:anywhere}
.num{font-variant-numeric:tabular-nums}
a:focus-visible,select:focus-visible,button:focus-visible,input:focus-visible,[tabindex]:focus-visible{outline:2px solid var(--accent-ink);outline-offset:2px}
header{display:flex;align-items:center;justify-content:space-between;gap:8px 12px;flex-wrap:wrap;padding:4px 0 16px}
.brand{display:flex;align-items:center;gap:10px}
.brand h1{font-size:20px;line-height:1.2;margin:0;font-weight:650;letter-spacing:-.01em}
.plan{font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px;background:var(--accent-bg);color:var(--accent-ink)}
.upd{color:var(--ink-2);font-size:13px;display:flex;align-items:center;gap:8px}
.upd b{color:var(--ink);font-weight:600}
.dot{flex:none;width:8px;height:8px;border-radius:50%;background:var(--ink-3);display:inline-block}
.dot.ok{background:var(--good)}.dot.crit{background:var(--crit);border-radius:1px}
.alert{display:flex;gap:12px;align-items:flex-start;background:var(--warn-bg);border:1px solid var(--warn-bd);
 border-left:4px solid var(--warn);border-radius:10px;padding:12px 16px;color:var(--warn-ink);margin-bottom:16px}
.alert .ic{flex:none;width:22px;height:22px;border-radius:50%;background:var(--warn);color:#0b0b0b;
 display:grid;place-items:center;font-weight:800;font-size:13px;margin-top:1px}
.alert strong{color:var(--ink);font-weight:600}
.alert p{margin:0}
.alert .sub{font-size:12.5px;margin-top:2px}
.alert.err{background:var(--surface);border-color:var(--border);border-left-color:var(--crit);color:var(--ink-2)}
.alert.err .ic{background:var(--crit);color:#fff}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px 18px;min-width:0}
.empty{color:var(--ink-2);margin:0;padding:6px 0}
.block{margin-bottom:16px}
.meters{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));gap:16px;margin-bottom:16px}
.m-head{display:flex;justify-content:space-between;align-items:center;gap:8px}
.m-name{font-weight:600;font-size:13.5px}
.chip{flex:none;display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:600;padding:2px 8px 2px 4px;border-radius:999px;border:1px solid var(--border);color:var(--ink)}
.chip b{display:grid;place-items:center;width:16px;height:16px;border-radius:50%;font-size:9.5px;line-height:1}
.chip.warn b{background:var(--warn);color:#0b0b0b}.chip.ok b{background:var(--good);color:#fff}.chip.crit b{background:var(--crit);color:#fff}
.m-val{font-size:34px;font-weight:650;letter-spacing:-.02em;line-height:1.1;margin:6px 0 8px}
.m-val span{font-size:18px;color:var(--ink-2);font-weight:500;margin-left:1px}
svg.m-bar{display:block;width:100%;height:34px}
.track{fill:var(--grid)}
.f-ok{fill:var(--good)}.f-warn{fill:var(--warn)}.f-crit{fill:var(--crit)}.f-plain{fill:var(--ink-3)}
.tk{stroke:var(--ink-3);stroke-width:2}.tk-ring{stroke:var(--surface);stroke-width:4}
.m-foot{font-size:12.5px;color:var(--ink-2);margin-top:2px}.m-foot b{color:var(--ink);font-weight:600}
h2{font-size:14px;margin:0;font-weight:600}
.card-h{display:flex;justify-content:space-between;align-items:baseline;gap:6px 12px;flex-wrap:wrap;margin-bottom:10px}
.hint{font-size:12px;color:var(--ink-2)}
code{font:12px ui-monospace,Menlo,monospace}
.est-card{margin-bottom:22px}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--grid);white-space:nowrap}
thead th{font-size:12px;font-weight:600;color:var(--ink-2);border-bottom:1px solid var(--axis)}
tbody tr:last-child th,tbody tr:last-child td{border-bottom:0}
td.num,th.num{text-align:right}
.est-t th[scope=row]{font-weight:500}
.est-t td,.est-t thead th+th{width:24%}
.est-t tr.on th[scope=row]{font-weight:600}
.est-t tr.on th,.est-t tr.on td{background:var(--surface-2)}
.tag{font-size:11px;font-weight:600;padding:1px 7px;border-radius:999px;background:var(--accent-bg);color:var(--accent-ink);margin-left:6px}
.est{display:inline-flex;align-items:center;gap:6px}
.est b{flex:none;display:grid;place-items:center;width:16px;height:16px;border-radius:4px;font-size:9px;line-height:1}
.est.likely{font-weight:600}.est.likely b{background:var(--warn);color:#0b0b0b}
.est.no{color:var(--ink-2)}.est.no b{border:1px solid var(--axis);font-size:11px}
.why{display:inline-block;color:var(--ink-2);font-size:12.5px;white-space:normal;min-width:130px;max-width:240px;overflow-wrap:break-word}
.odds{display:inline-flex;align-items:center;gap:8px}
.odds .pct{min-width:2.6em;font-weight:600}
svg.ob{width:56px;height:6px;flex:none}
.filters{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 0 14px}
.filters form{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0;min-width:0;max-width:100%}
.seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;background:var(--surface)}
.seg a{padding:6px 12px;font-size:13px;color:var(--ink-2);text-decoration:none;border-right:1px solid var(--border);white-space:nowrap}
.seg a:last-child{border-right:0}
.seg a:hover{color:var(--ink)}
.seg a:focus-visible{outline-offset:-3px}
.seg a.on{background:var(--ink);color:var(--surface);font-weight:600}
.sel{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--ink-2);min-width:0;max-width:100%}
.sel select{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:6px 8px;min-width:0;max-width:220px;text-overflow:ellipsis}
.range{margin-left:auto;font-size:13px;color:var(--ink-2)}
.range b{color:var(--ink);font-weight:600}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-bottom:16px}
.k-l{font-size:12.5px;color:var(--ink-2)}
.k-v{font-size:26px;font-weight:650;letter-spacing:-.02em;line-height:1.2;margin-top:2px}
.k-d{font-size:12px;color:var(--ink-2);margin-top:4px}
.k-d b{color:var(--ink);font-weight:600}
.legend{display:flex;gap:6px 16px;flex-wrap:wrap;font-size:12.5px;color:var(--ink-2)}
.legend span,.fam{display:inline-flex;align-items:center;gap:6px}
svg.sw{width:10px;height:10px;flex:none}
.c-opus{fill:var(--opus)}.c-fable{fill:var(--fable)}.c-sonnet{fill:var(--sonnet)}
.c-haiku{fill:var(--haiku)}.c-mythos{fill:var(--mythos)}.c-other{fill:var(--other)}.c-proj{fill:var(--proj)}
svg.chart{display:block;width:100%;min-width:880px;height:auto}
svg text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
.gl{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.tick{fill:var(--ink-2);font-size:11px;font-variant-numeric:tabular-nums}
.total{fill:var(--ink);font-size:12px;font-weight:600;font-variant-numeric:tabular-nums}
.xl{fill:var(--ink);font-size:12px;font-weight:500}.xs{fill:var(--ink-2);font-size:11px}
.dl{fill:var(--ink-2);font-size:12px}
.total,.dl{paint-order:stroke;stroke:var(--surface);stroke-width:4px;stroke-linejoin:round}
.mark:hover{opacity:.8}
.row3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-bottom:16px}
svg.heat{display:block;width:100%;max-width:420px;height:auto}
.h0{fill:var(--h0)}.h1{fill:var(--h1)}.h2{fill:var(--h2)}.h3{fill:var(--h3)}.h4{fill:var(--h4)}.h5{fill:var(--h5)}
.hm-leg{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--ink-2);margin-top:10px;flex-wrap:wrap}
.hm-leg svg{width:87px;height:12px}
.hb{margin:0 0 13px}
.hb-top{display:flex;justify-content:space-between;gap:8px;font-size:13px;margin-bottom:5px}
.hb-name{min-width:0;unicode-bidi:isolate}.hb-val{color:var(--ink-2);white-space:nowrap}
svg.hb-bar{display:block;width:100%;height:8px}
.mach,.res{list-style:none;margin:0;padding:0}
.mach li{display:grid;grid-template-columns:minmax(0,200px) minmax(0,1fr) 104px 236px;gap:4px 16px;align-items:center;
 font-size:13px;padding:7px 10px;margin:0 -10px;border-radius:8px}
.mach li.on{background:var(--surface-2);box-shadow:inset 3px 0 0 var(--accent-ink)}
.mach li.on .mc-name{font-weight:600}
.mc-name{min-width:0;unicode-bidi:isolate}
.mc-val{text-align:right;color:var(--ink-2);white-space:nowrap}.mc-val b{color:var(--ink);font-weight:600}
.mc-age{display:flex;align-items:center;gap:4px 8px;flex-wrap:wrap;color:var(--ink-2);font-size:12.5px}
.import{display:flex;align-items:center;gap:8px 12px;flex-wrap:wrap;margin:14px 0 0;padding-top:14px;border-top:1px solid var(--grid)}
.import label{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;font-size:13px;font-weight:600;min-width:0;max-width:100%}
.import input{font:inherit;font-weight:400;color:var(--ink-2);min-width:0;max-width:100%}
.import input::file-selector-button{font:inherit;font-size:12.5px;font-weight:500;color:var(--ink);background:var(--surface-2);
 border:1px solid var(--border);border-radius:7px;padding:5px 10px;margin-right:10px;cursor:pointer}
.import .hint{flex-basis:100%}
.card p.hint{margin:0}
.res{margin-top:12px;font-size:13px}
.res li{display:flex;align-items:flex-start;gap:8px;margin-top:6px}
.res li>span{min-width:0}
.res b{flex:none;display:grid;place-items:center;width:16px;height:16px;border-radius:50%;font-size:9.5px;line-height:1;margin-top:1px;background:var(--good);color:#fff}
.res .err b{background:var(--crit)}
.res bdi{font-weight:600}
.note{font-size:12px;color:var(--ink-2);margin:14px 0 0}
.note b{color:var(--ink);font-weight:600}
.btns{display:flex;gap:8px;flex-wrap:wrap}
.btn{font:inherit;cursor:pointer;display:inline-flex;align-items:center;gap:6px;font-size:12.5px;font-weight:500;color:var(--ink);text-decoration:none;
 padding:5px 10px;border:1px solid var(--border);border-radius:7px;background:var(--surface-2)}
.btn:hover{border-color:var(--axis)}
.wk th[scope=row]{font-weight:600}
footer{display:flex;justify-content:space-between;gap:8px 24px;flex-wrap:wrap;font-size:12px;color:var(--ink-2);padding:18px 2px 0}
@media (max-width:1100px){.row3{grid-template-columns:repeat(2,minmax(0,1fr))}.row3 .wide{grid-column:1/-1}}
@media (max-width:900px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.range{margin-left:0;width:100%}}
@media (max-width:760px){.mach li{grid-template-columns:minmax(0,1fr) auto}.mach .hb-bar,.mc-age{grid-column:1/-1}
 .mach .hb-bar{order:1}.mc-age{order:2}}
@media (max-width:640px){.row3{grid-template-columns:minmax(0,1fr)}}
@media (max-width:480px){.wrap{padding:14px 12px 20px}.card{padding:14px}.m-val{font-size:30px}.k-v{font-size:22px}
 .alert{padding:10px 12px}.kpis,.meters,.row3{gap:12px}.seg a{padding:6px 10px}}
@media (forced-colors:active){svg{forced-color-adjust:none}svg text{fill:CanvasText;stroke:none}}
"""

# No reload while a control has the focus or a file is chosen. Safari does not focus a file input on a
# click, so that is done here, or the page could reload behind the open file dialog.
SCRIPT = """
document.addEventListener("click",function(e){if(e.target.type==="file")e.target.focus();});
setInterval(function(){
 var a=document.activeElement,f=document.querySelectorAll("input[type=file]");
 for(var i=0;i<f.length;i++)if(f[i].files.length)return;
 if(!a||!/^(SELECT|INPUT|BUTTON|TEXTAREA)$/.test(a.tagName))location.reload();
},%d);
"""


# --- text and number helpers ----------------------------------------------------------------------

def esc(value) -> str:
    """HTML-escape any value. Braces too, so no text can form the nonce placeholder."""
    text = str(value).encode("utf-8", "replace").decode("utf-8")  # a lone surrogate can't be sent
    return html.escape(text, quote=True).replace("{", "&#123;").replace("}", "&#125;")


def fmt(n: float) -> str:
    """Compact count: 950, 340k, 11.8M, 240M, 1.36B."""
    if n >= 999.5e6:
        return f"{n / 1e9:.2f}B"
    if n >= 99.95e6:
        return f"{n / 1e6:.0f}M"
    if n >= 999.5e3:
        return f"{n / 1e6:.1f}M"
    if n >= 9950:
        return f"{n / 1e3:.0f}k"
    if n >= 1000:
        return f"{n / 1e3:.1f}k"
    return f"{n:.0f}"


def _tick(n: float) -> str:
    """Axis label: 0, 250k, 2M, 2.5M."""
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= size:
            return f"{n / size:g}{unit}"
    return f"{n:g}"


def _pct(part: float, whole: float) -> float:
    return 100.0 * part / whole if whole else 0.0


def _span(seconds: float) -> str:
    """Time left without seconds: 2d16h, 1h06m, 4m, under 1m."""
    if seconds >= 3600:
        h, m = divmod(int(seconds) // 60, 60)
        return f"{h // 24}d{h % 24}h" if h >= 24 else f"{h}h{m:02d}m"
    return f"{int(seconds // 60)}m" if seconds >= 60 else "under 1m"


def _clock(at: float, now: float) -> str:
    """Local time: 23:20 today or within 6 hours, Wed 10:30 within a week, else 12 Dec 10:30."""
    t = dt.datetime.fromtimestamp(at)
    if t.date() == dt.date.fromtimestamp(now) or abs(at - now) < 6 * shapes.HOUR:
        return f"{t:%H:%M}"
    return f"{t:%a %H:%M}" if abs(at - now) < shapes.WEEK else f"{t.day} {t:%b %H:%M}"


def _day(d: dt.date, year: bool = False) -> str:
    return f"{d.day} {d:%b %Y}" if year else f"{d.day} {d:%b}"


def _dates(w: shapes.Week) -> str:
    start = str(w.start.day) if w.start.month == w.end.month else _day(w.start)
    return f"{start}–{_day(w.end)}"


def _family(name: str) -> str:
    return name if name in FAMILIES else "Other"


def _by_family(items) -> dict[str, int]:
    """(name, tokens) pairs summed per family, zeros dropped, in stack order."""
    sums = dict.fromkeys(FAMILIES, 0)
    for name, tokens in items:
        sums[_family(name)] += tokens
    return {f: n for f, n in sums.items() if n > 0}


def _colour(family: str) -> str:
    return "c-" + _family(family).lower()


def _swatch(family: str) -> str:
    return (f'<svg class="sw" aria-hidden="true"><rect class="{_colour(family)}" width="10" height="10" rx="3"/></svg>')


def _bar(css: str, colour: str, pct: float, radius: int) -> str:
    """A decorative horizontal bar; the number always stands beside it as text."""
    width = min(100.0, max(0.0, pct))
    return (f'<svg class="{css}" aria-hidden="true"><rect class="track" width="100%" height="100%" rx="{radius}"/>'
            f'<rect class="{colour}" width="{width:.1f}%" height="100%" rx="{radius}"/></svg>')


def _active(report: shapes.Report | None) -> dict[str, str]:
    """The filters in use: parameter name -> value."""
    return {k: getattr(report, k) for k in FILTERS if getattr(report, k, None)}


def _query(weeks: int, active: dict[str, str]) -> str:
    """The filters as an escaped query string for an href."""
    params = [("weeks", weeks), *active.items()]
    return esc(urlencode(params, errors="replace"))


# --- top: header, banners, meters, estimates --------------------------------------------------------

def _header(data: shapes.PageData) -> str:
    plan = f'<span class="plan">{esc(data.plan)}</span>' if data.plan else ""
    clock = "" if data.last_ok is None else f'<b class="num">{_clock(data.last_ok, data.now)}</b>'
    if data.error:
        dot, text = "crit", "Update failed · " + (f"showing {clock}" if clock else "nothing to show yet")
    else:
        dot, text = ("ok", f"Updated {clock}") if clock else ("", "Waiting for the first update")
    if data.next_at > data.now:
        text += f' · next in <span class="num">{_span(data.next_at - data.now)}</span>'
    return (f'<header><div class="brand"><h1>Claude usage</h1>{plan}</div>'
            f'<div class="upd"><i class="dot {dot}" aria-hidden="true"></i><span>{text}</span></div></header>')


def _label(data: shapes.PageData, key: str) -> str:
    return ((data.summary or {}).get(key) or {}).get("label") or key


def _reset_at(data: shapes.PageData, key: str) -> float | None:
    """A window's reset as Unix seconds; None when it is missing or unreadable."""
    text = ((data.summary or {}).get(key) or {}).get("resets_at")
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError, OverflowError, OSError):
        return None


def _alert(data: shapes.PageData) -> str:
    if not data.alerts:
        return ""
    parts = []
    for key, at in data.alerts:
        when = f"~{_clock(at, data.now)}" if at > data.now else "now"
        reset = _reset_at(data, key)
        early = f" ({_span(reset - at)} early)" if reset is not None and reset > at else ""
        parts.append(f"<strong>{esc(_label(data, key))} limit likely {when}</strong>{early}")
    named = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    basis = ALERT_BASIS.get(data.method, "")
    return (f'<div class="alert" role="alert"><div class="ic" aria-hidden="true">!</div><div><p>{named}</p>'
            f'<p class="sub">{basis} See Estimates below.</p></div></div>')


def _error(title: str, detail: str) -> str:
    return (f'<div class="alert err" role="status"><div class="ic" aria-hidden="true">×</div>'
            f'<div><p><strong>{title}</strong></p><p class="sub">{esc(detail)}</p></div></div>')


def _reset_text(data: shapes.PageData, key: str, resets_at) -> str:
    if not resets_at:
        return "Not started · begins with your next message" if key == "five_hour" else "No reset time yet"
    at = _reset_at(data, key)
    if at is None:
        return "Reset time unknown"
    clock = f'<b class="num">{_clock(at, data.now)}</b>'
    if at <= data.now:
        return f"Reset was due {clock}"
    return f'Resets {clock} · in <span class="num">{_span(at - data.now)}</span>'


def _meter(data: shapes.PageData, key: str, w: dict) -> str:
    used = float(w.get("used") or 0)
    level, icon, word = (("crit", "!", "Limit reached" if used >= 100 else "Very high") if used >= CRIT_PCT
                         else ("warn", "▲", "High") if used >= WARN_PCT else ("ok", "✓", "OK"))
    shown = math.floor(used + 1e-9)  # rounded down, so 89.6 never reads "90" next to a yellow bar
    label = esc(w.get("label") or key)
    fill = min(100.0, max(0.0, used))
    ticks = "".join(f'<line class="{css}" x1="{p}%" x2="{p}%" y1="0" y2="16"/>'
                    for p in (WARN_PCT, CRIT_PCT) for css in ("tk-ring", "tk"))
    return (
        f'<div class="card meter"><div class="m-head"><span class="m-name">{label}</span>'
        f'<span class="chip {level}"><b aria-hidden="true">{icon}</b>{word}</span></div>'
        f'<div class="m-val">{shown}<span>%</span></div>'
        f'<div role="meter" aria-valuenow="{fill:.0f}" aria-valuemin="0" aria-valuemax="100" '
        f'aria-valuetext="{shown}% used, {word}" aria-label="{label} usage">'
        f'<svg class="m-bar" aria-hidden="true"><rect class="track" y="3" width="100%" height="10" rx="5"/>'
        f'<rect class="f-{level}" y="3" width="{fill:.1f}%" height="10" rx="5"/>{ticks}'
        f'<text class="tick" x="0" y="30">0</text>'
        f'<text class="tick" x="{WARN_PCT}%" y="30" text-anchor="middle">{WARN_PCT}</text>'
        f'<text class="tick" x="{CRIT_PCT}%" y="30" text-anchor="middle">{CRIT_PCT}</text></svg></div>'
        f'<div class="m-foot">{_reset_text(data, key, w.get("resets_at"))}</div></div>')


def _meters(data: shapes.PageData) -> str:
    if data.summary is None:
        body = '<div class="card"><p class="empty">Waiting for the first update.</p></div>'
    elif not data.summary:
        body = '<div class="card"><p class="empty">No limits reported.</p></div>'
    else:
        body = "".join(_meter(data, key, w) for key, w in data.summary.items())
    return f'<section class="meters" aria-label="Live limits">{body}</section>'


def _estimate(e: shapes.Estimate | None, now: float) -> str:
    if e is None:
        return '<span class="why">no estimate</span>'
    if e.reason:
        return f'<span class="why">{esc(e.reason)}</span>'
    if e.likely:
        when = "" if e.at is None else f' ~{_clock(e.at, now)}' if e.at > now else " now"
        text = f'<span class="est likely"><b aria-hidden="true">▲</b><span class="num">likely{when}</span></span>'
    else:
        text = '<span class="est no"><b aria-hidden="true">–</b>not likely</span>'
    if e.odds is None:
        return text
    odds = min(1.0, max(0.0, e.odds))
    return (f'<span class="odds"><span class="pct num">{odds:.0%}</span>{_bar("ob", "f-plain", 100 * odds, 3)}'
            f'{text if e.likely else ""}</span>')


def _estimates(data: shapes.PageData) -> str:
    every = data.method == "all"
    hint = ("All three methods are on: an alert needs two to agree." if every else "The marked method drives alerts.")
    head = (f'<div class="card-h"><h2 id="est-h">Estimates</h2><span class="hint">Will each limit be hit before it '
            f'resets? {hint} Set it with <code>--method</code>.</span></div>')
    methods = [m for m in shapes.METHODS if m in data.estimates]
    windows = list(data.summary or {})
    if not methods or not windows:
        body = '<p class="empty">No estimates yet.</p>'
    else:
        cols = "".join(f'<th scope="col">{esc(_label(data, k))}</th>' for k in windows)
        rows = []
        for m in methods:
            on = every or m == data.method
            cells = "".join(f"<td>{_estimate(data.estimates[m].get(k), data.now)}</td>" for k in windows)
            start, tag = ('<tr class="on">', '<span class="tag">✓ active</span>') if on else ("<tr>", "")
            rows.append(f'{start}<th scope="row">{METHOD_NAMES[m]}{tag}</th>{cells}</tr>')
        body = _scroll("Estimates table", f'<table class="est-t"><thead><tr><th scope="col">Method</th>{cols}</tr></thead>'
                                          f'<tbody>{"".join(rows)}</tbody></table>')
    return f'<section class="card est-card" aria-labelledby="est-h">{head}{body}</section>'


def _scroll(label: str, content: str) -> str:
    """Wide content scrolls inside its card, also from the keyboard."""
    return f'<div class="scroll" role="region" aria-label="{label}" tabindex="0">{content}</div>'


# --- report: filters, tiles, charts, table ----------------------------------------------------------

def _select(name: str, label: str, choices: list[str], active: str | None) -> str:
    names = list(dict.fromkeys(c for c in choices if c))
    if active and active not in names:
        names.insert(0, active)  # keep a filter that matches nothing visible, so it can be cleared
    options = '<option value="">All</option>' + "".join(
        f'<option value="{esc(n)}"{" selected" if n == active else ""}>{esc(n)}</option>' for n in names)
    return f'<label class="sel">{label} <select name="{name}">{options}</select></label>'


def _filters(report: shapes.Report | None, weeks: int) -> str:
    active = _active(report)
    links = "".join(
        f'<a href="/?{_query(n, active)}"'
        + (f' class="on" aria-current="true">✓ {n} weeks</a>' if n == weeks else f">{n} weeks</a>")
        for n in WEEK_CHOICES)
    out = f'<div class="seg" role="group" aria-label="Weeks shown">{links}</div>'
    if report:
        kept = {k: v for k, v in active.items() if k == "machine"}  # Clear resets the other filters
        clear = f'<a class="btn" href="/?{_query(weeks, kept)}">Clear</a>' if active != kept else ""
        machines = (_select("machine", "Machine", [m.name for m in report.machines], report.machine)
                    if len(report.machines) > 1 or report.machine else "")
        out += (f'<form method="get" action="/"><input type="hidden" name="weeks" value="{weeks}">'
                f'{_select("model", "Model", report.all_models, report.model)}'
                f'{_select("project", "Project", report.all_projects, report.project)}{machines}'
                f'<button class="btn" type="submit">Apply</button>{clear}</form>')
        if report.weeks:
            first, last = report.weeks[0].start, report.weeks[-1].end
            out += (f'<span class="range">Range <b>{_day(first, first.year != last.year)} – '
                    f'{_day(last, True)}</b></span>')
    return f'<nav class="filters" aria-label="Report filters">{out}</nav>'


def _change(weeks: list[shapes.Week]) -> str:
    if len(weeks) < 2 or not weeks[-2].output:
        return "nothing earlier to compare with"
    change = round(_pct(weeks[-1].output - weeks[-2].output, weeks[-2].output))
    text = f"▲ +{change}%" if change > 0 else f"▼ −{-change}%" if change < 0 else "no change"
    return f"<b>{text}</b> last week vs the week before"


def _kpis(report: shapes.Report) -> str:
    weeks = report.weeks
    span = f"{len(weeks)} weeks"
    tiles = [("Output tokens", fmt(sum(w.output for w in weeks)), _change(weeks)),
             ("Input tokens", fmt(sum(w.input for w in weeks)), f"uncached, {span}"),
             ("Cache read", fmt(sum(w.cache_read for w in weeks)), f"tokens, {span}"),
             ("Sessions", f"{report.sessions:,}", span)]
    return '<section class="kpis" aria-label="Totals for the range">' + "".join(
        f'<div class="card"><div class="k-l">{label}</div><div class="k-v">{value}</div><div class="k-d">{note}</div></div>'
        for label, value, note in tiles) + "</section>"


def _freshness(m: shapes.Machine, now: float) -> str:
    """How current a machine's data is: live, or the time of its newest reply."""
    if m.live:
        return '<i class="dot ok" aria-hidden="true"></i>live'
    if m.last is None:
        return "no replies"
    t = dt.datetime.fromtimestamp(m.last)
    text = f'<span class="num">to {_day(t, t.year != dt.date.fromtimestamp(now).year)} {t:%H:%M}</span>'
    if not _stale(m, now):
        return text
    days = int((now - m.last) // shapes.DAY)
    return f'{text}<span class="chip warn"><b aria-hidden="true">!</b>{days} days old</span>'


def _stale(m: shapes.Machine, now: float) -> bool:
    return not m.live and m.last is not None and now - m.last > STALE_DAYS * shapes.DAY


def _machine_rows(report: shapes.Report, now: float) -> str:
    machines = report.machines
    total = sum(m.output for m in machines)
    shown = machines[:TOP_MACHINES]
    picked = [m for m in machines[TOP_MACHINES:] if m.name == report.machine]
    if picked:  # the filtered machine always has a row
        shown = shown[:-1] + picked[:1]
    rows = []
    for m in shown:
        share = _pct(m.output, total)
        start, tag = (('<li class="on" aria-current="true">', '<span class="tag">✓ shown</span>')
                      if m.name == report.machine else ("<li>", ""))
        rows.append(f'{start}<span class="mc-name">{esc(m.name or "(no name)")}{tag}</span>'
                    f'{_bar("hb-bar", "c-proj", share, 4)}'
                    f'<span class="mc-val num"><b>{fmt(m.output)}</b> · {share:.0f}%</span>'
                    f'<span class="mc-age">{_freshness(m, now)}</span></li>')
    rest = [m for m in machines if m not in shown]
    more = ""
    if rest:
        old = sum(_stale(m, now) for m in rest)
        warn = f" · ! {old} over {STALE_DAYS} days old" if old else ""
        more = f'<p class="note">{len(rest)} more: <b class="num">{fmt(sum(m.output for m in rest))}</b>{warn}</p>'
    return f'<ul class="mach">{"".join(rows)}</ul>{more}'


def _import_form(data: shapes.PageData, weeks: int) -> str:
    if not data.import_token:
        return ""
    active = _active(data.report)
    fields = [("token", data.import_token), ("weeks", weeks), *((k, active.get(k, "")) for k in FILTERS)]
    hidden = "".join(f'<input type="hidden" name="{k}" value="{esc(v)}">' for k, v in fields)
    # autocomplete off: Firefox would put an old token back after a reload
    return (f'<form class="import" method="post" action="/import" enctype="multipart/form-data" autocomplete="off">{hidden}'
            f'<label>Import files <input type="file" name="file" multiple accept=".csv,text/csv" required></label>'
            f'<button class="btn" type="submit">Import</button>'
            f'<span class="hint">Only <code>replies.csv</code> or an <code>export</code> file, up to 50 MB, '
            f'from machines with the same Claude account.</span></form>')


def _import_results(imports: list[shapes.ImportResult]) -> str:
    rows = []
    for r in imports:
        if r.error:
            rows.append(f'<li class="err"><b aria-hidden="true">×</b>'
                        f'<span><bdi>{esc(r.name)}</bdi> not imported: {esc(r.error)}</span></li>')
            continue
        bad = f" · {r.unreadable:,} unreadable" if r.unreadable else ""
        rows.append(f'<li><b aria-hidden="true">✓</b><span class="num"><bdi>{esc(r.name)}</bdi>: {r.rows:,} '
                    f'{"row" if r.rows == 1 else "rows"} · {r.new:,} new · {r.known:,} already counted{bad}</span></li>')
    return f'<div role="status"><ul class="res">{"".join(rows)}</ul></div>' if rows else ""


def _machines(data: shapes.PageData, weeks: int) -> str:
    """The Machines card: who is in the report, how fresh each one is, and the import form."""
    report = data.report
    form = _import_form(data, weeks) + _import_results(data.imports)
    if report is None and not form:
        return ""
    machines = report.machines if report else []
    if len(machines) > 1 or any(not m.live for m in machines):
        hint = f'<span class="hint">output tokens, {len(report.weeks)} weeks</span>'
        body = _machine_rows(report, data.now)
    else:
        hint = ""
        body = ('<p class="hint">To add another machine, run <code>python -m claude_usage export</code> there, '
                'then import the file here.</p>')
    return (f'<section class="card block" aria-labelledby="mach-h"><div class="card-h"><h2 id="mach-h">Machines</h2>'
            f'{hint}</div>{body}{form}</section>')


def _axis(top: float) -> list[float]:
    """Round tick values from 0 to at least top, in two to four steps."""
    if top <= 0:
        return [0.0]
    size = 10.0 ** math.floor(math.log10(top))
    step = next(s * size for s in (0.25, 0.5, 1, 2, 2.5) if top <= s * size * 4 * (1 + 1e-9))
    step = max(1.0, step)  # whole tokens only
    return [i * step for i in range(math.ceil(top / step - 1e-9) + 1)]


def _stack(week: shapes.Week, parts: dict[str, int], x: float, width: float, base: float, scale: float):
    """One week's stacked column: (svg marks, y of its top, {family: middle y})."""
    marks, middles, below = [], {}, 0
    last = list(parts)[-1] if parts else None
    y = base
    for family, tokens in parts.items():
        gap = 2 if below else 0  # surface gap between segments
        bottom = min(base - below * scale, y) - gap  # above the last segment as drawn, slivers included
        below += tokens
        y = min(base - below * scale, bottom - 1)  # at least a sliver, so no use is hidden
        tip = f"<title>{week.name} (from {_day(week.start)}) · {family} {fmt(tokens)}</title>"
        cls = f"mark {_colour(family)}"
        if family == last:
            r = min(4.0, bottom - y)
            marks.append(f'<path class="{cls}" d="M{x:.1f},{bottom:.1f} V{y + r:.1f} q0,{-r:.1f} {r:.1f},{-r:.1f} '
                         f'h{width - 2 * r:.1f} q{r:.1f},0 {r:.1f},{r:.1f} V{bottom:.1f} z">{tip}</path>')
        else:
            marks.append(f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" '
                         f'height="{bottom - y:.1f}">{tip}</rect>')
        middles[family] = (y + bottom) / 2
    return "".join(marks), y, middles


def _weekly_chart(report: shapes.Report) -> str:
    stacks = [_by_family(w.by_model.items()) for w in report.weeks]
    top = max((sum(s.values()) for s in stacks), default=0)
    seen = {f for s in stacks for f in s}
    families = [f for f in FAMILIES if f in seen]
    legend = "".join(f"<span>{_swatch(f)}{f}</span>" for f in families)
    head = (f'<div class="card-h"><h2 id="mc-h">Output tokens per week, by model</h2>'
            f'<div class="legend">{legend}<span>weeks start Monday</span></div></div>')
    if not top:
        return (f'<section class="card block" aria-labelledby="mc-h">{head}'
                f'<p class="empty">No Claude Code use in these weeks.</p></section>')
    left, right, roof, base = 44.0, 1030.0, 30.0, 252.0
    ticks = _axis(top)
    scale = (base - roof) / ticks[-1]
    slot = (right - left) / len(stacks)
    width = min(52.0, slot * 0.56)
    svg = []
    for t in ticks:
        y = base - t * scale
        svg.append(f'<line class="{"gl" if t else "axis"}" x1="{left:g}" x2="{right:g}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text class="tick" x="36" y="{y + 4:.1f}" text-anchor="end">{_tick(t)}</text>')
    said, labels = [], []
    for i, (week, parts) in enumerate(zip(report.weeks, stacks)):
        mid = left + slot * (i + 0.5)
        marks, y, middles = _stack(week, parts, mid - width / 2, width, base, scale)
        total = fmt(sum(parts.values()))
        svg.append(f'<g>{marks}<text class="total" x="{mid:.1f}" y="{y - 8:.1f}" text-anchor="middle">{total}</text>'
                   f'<text class="xl" x="{mid:.1f}" y="272" text-anchor="middle">{week.name}</text>'
                   f'<text class="xs" x="{mid:.1f}" y="288" text-anchor="middle">{_day(week.start)}</text></g>')
        detail = ", ".join(f"{f} {fmt(n)}" for f, n in parts.items())
        said.append(f"{week.name} {total}" + (f" ({detail})" if len(parts) > 1 else ""))
        labels = [(f, my, mid + width / 2 + 8) for f, my in middles.items()]  # only the last week's are used
    used_y = None
    for family, y, x in labels if len(families) > 1 else []:
        if used_y is None or used_y - y >= 14:  # skip a label that would touch the one below; the legend has it
            svg.append(f'<text class="dl" x="{x:.1f}" y="{y + 4:.1f}">{family}</text>')
            used_y = y
    chart = (f'<svg class="chart" viewBox="0 0 1100 300" role="img" aria-labelledby="mc-t mc-d">'
             f'<title id="mc-t">Output tokens per week, stacked by model</title>'
             f'<desc id="mc-d">{"; ".join(said)}.</desc>{"".join(svg)}</svg>')
    return f'<section class="card block" aria-labelledby="mc-h">{head}{_scroll("Weekly chart", chart)}</section>'


def _hours(h: int) -> str:
    return f"{h:02d}:00–{h + 1:02d}:00"


def _heatmap(report: shapes.Report) -> str:
    head = (f'<div class="card wide"><div class="card-h"><h2>Activity by hour and weekday</h2>'
            f'<span class="hint">{len(report.weeks)} weeks</span></div>')
    peak, day, hour = max(((n, -d, -h) for d, row in enumerate(report.heat) for h, n in enumerate(row)),
                          default=(0, 0, 0))
    if peak <= 0:
        return head + '<p class="empty">No replies in these weeks.</p></div>'
    day, hour = -day, -hour
    svg = []
    for d, row in enumerate(report.heat):
        y = 6 + 19 * d
        svg.append(f'<text class="tick" x="26" y="{y + 12.5}" text-anchor="end">{WEEKDAYS[d][:3]}</text>')
        for h, n in enumerate(row):
            level = math.ceil(5 * n / peak) if n > 0 else 0
            svg.append(f'<rect class="mark h{level}" x="{32 + 14 * h}" y="{y}" width="12" height="17" rx="2">'
                       f'<title>{WEEKDAYS[d]} {_hours(h)} · {n:,} {"reply" if n == 1 else "replies"}</title></rect>')
    for h in (0, 6, 12, 18, 23):
        svg.append(f'<text class="tick" x="{38 + 14 * h}" y="155" text-anchor="middle">{h:02d}</text>')
    busiest = f"{WEEKDAYS[day]} {_hours(hour)}"
    key = "".join(f'<rect class="h{i}" x="{15 * i}" width="12" height="12" rx="2"/>' for i in range(6))
    return (f'{head}<svg class="heat" viewBox="0 0 372 160" role="img" aria-label="Replies by weekday and hour, '
            f'local time. Busiest: {busiest} with {peak:,}.">{"".join(svg)}</svg>'
            f'<div class="hm-leg"><span>0</span><svg aria-hidden="true">{key}</svg><span>{peak:,} replies</span></div>'
            f'<p class="note">Busiest <b>{busiest}</b> · local time</p></div>')


def _bar_row(name: str, value: str, colour: str, pct: float) -> str:
    return (f'<div class="hb"><div class="hb-top">{name}<span class="hb-val num">{value}</span></div>'
            f'{_bar("hb-bar", colour, pct, 4)}</div>')


def _models(report: shapes.Report) -> str:
    items = sorted(_by_family(report.models).items(), key=lambda kv: -kv[1])
    total = sum(n for _, n in items)
    rows = "".join(_bar_row(f'<span class="hb-name fam">{_swatch(f)}{f}</span>', f"{fmt(n)} · {_pct(n, total):.0f}%",
                            _colour(f), _pct(n, total)) for f, n in items)
    body = (f'{rows}<p class="note">Total <b class="num">{fmt(total)}</b> · shares rounded</p>' if items
            else '<p class="empty">No model use in these weeks.</p>')
    return f'<div class="card"><div class="card-h"><h2>Models</h2><span class="hint">output tokens</span></div>{body}</div>'


def _projects(report: shapes.Report) -> str:
    items = [(p, n) for p, n in report.projects if n > 0]
    total = sum(n for _, n in items)
    rows = "".join(_bar_row(f'<span class="hb-name">{esc(p or "(no name)")}</span>', fmt(n), "c-proj", _pct(n, total))
                   for p, n in items[:TOP_PROJECTS])
    rest = items[TOP_PROJECTS:]
    more = f'{len(rest)} more: <b class="num">{fmt(sum(n for _, n in rest))}</b> · ' if rest else ""
    body = (f'{rows}<p class="note">{more}Project = folder name only</p>' if items
            else '<p class="empty">No project use in these weeks.</p>')
    return f'<div class="card"><div class="card-h"><h2>Top projects</h2><span class="hint">output tokens</span></div>{body}</div>'


def _table(report: shapes.Report, weeks: int) -> str:
    query = _query(weeks, _active(report))
    links = "".join(f'<a class="btn" href="/{name}?{query}" download><span aria-hidden="true">↓</span>{name}</a>'
                    for name in CSV_FILES)
    rows = []
    for w in reversed(report.weeks):
        parts = _by_family(w.by_model.items())
        best = max(parts, key=parts.get) if parts else None
        model = f'<span class="fam">{_swatch(best)}{best}</span>' if best else "–"
        rows.append(f'<tr><th scope="row">{w.name}</th><td>{_dates(w)}</td><td class="num">{w.sessions:,}</td>'
                    f'<td class="num">{fmt(w.input)}</td><td class="num">{fmt(w.output)}</td>'
                    f'<td class="num">{fmt(w.cache_read)}</td><td>{model}</td></tr>')
    table = ('<table class="wk"><thead><tr><th scope="col">Week</th><th scope="col">Dates</th>'
             '<th scope="col" class="num">Sessions</th><th scope="col" class="num">Input</th>'
             '<th scope="col" class="num">Output</th><th scope="col" class="num">Cache read</th>'
             f'<th scope="col">Top model</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
    return (f'<section class="card" aria-labelledby="wk-h"><div class="card-h"><h2 id="wk-h">Weekly table</h2>'
            f'<div class="btns">{links}</div></div>{_scroll("Weekly table", table)}</section>')


def _report(data: shapes.PageData, weeks: int) -> str:
    report = data.report
    out = _error("No report from the Claude Code logs", data.report_error) if data.report_error else ""
    if report is None:
        wait = "" if data.report_error else '<div class="card block"><p class="empty">Reading Claude Code logs…</p></div>'
        return _filters(None, weeks) + out + wait + _machines(data, weeks)
    return (_filters(report, weeks) + out + _kpis(report) + _machines(data, weeks) + _weekly_chart(report)
            + f'<section class="row3" aria-label="Activity, models and projects">'
              f'{_heatmap(report)}{_models(report)}{_projects(report)}</section>'
            + _table(report, weeks))


def render(data: shapes.PageData, weeks: int = 8, refresh_s: int = 60) -> str:
    """The complete page. The server must replace NONCE with the nonce in its policy header."""
    failed = _error("Last update failed", data.error) if data.error else ""
    body = _header(data) + _alert(data) + failed + _meters(data) + _estimates(data) + _report(data, weeks)
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n<title>Claude usage</title>\n'
        f'<style nonce="{NONCE}">{CSS}</style></head>\n<body><div class="wrap">\n{body}\n'
        "<footer><span>Local only: served by this computer, for this computer.</span>"
        "<span>Past weeks show tokens, not limit %, because past % isn't recorded.</span></footer>\n</div>\n"
        f'<script nonce="{NONCE}">{SCRIPT % (max(1, int(refresh_s)) * 1000)}</script>\n</body></html>\n')
