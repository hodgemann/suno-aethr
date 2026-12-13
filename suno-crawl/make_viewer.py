#!/usr/bin/env python3
"""Make one self-contained HTML page for browsing a suno_crawl.py harvest.

The page shows the creator, a searchable grid of songs, and a page per song
with its cover (and cover video), style, caption, full lyrics, and every
comment with its replies. With --matches, songs that have a matching audio
file can be played from the page.

Usage:
    make_viewer.py HARVEST.json [--out PAGE.html]
                   [--matches MATCHES.tsv] [--wav-dir DIR]

--matches takes lines of  <audio path or filename><TAB><Suno song id or URL>
(# starts a comment). A bare
filename is joined to --wav-dir. Audio files are never opened, listed or
checked here: their paths are written into the page, and every player loads
nothing until play is pressed. Links are relative to the page, so they keep
working when the page is opened through another path.

The page is written next to the harvest as <harvest>.html unless --out is
given. Running it again rebuilds that page in place, so a new match shows up
in the page already in use. Only a page this program made is replaced; any
other file at that path is left alone and the page gets _2, _3, ...
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
import urllib.parse

__version__ = "0.8.1"
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "suno_crawl", os.path.join(HERE, "suno_crawl.py"))
crawl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(crawl)

ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def read_matches(path, wav_dir):
    """{song id: [wav path, ...]} in file order. Paths are not touched."""
    matches = {}
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if "\t" not in line:
                sys.exit(f"error: {path}:{n}: expected <audio><TAB><song id>")
            wav, ref = line.split("\t", 1)
            found = ID_RE.search(ref)
            if not found:
                sys.exit(f"error: {path}:{n}: no Suno song id in {ref!r}")
            wav = wav.strip()
            if not os.path.isabs(wav):
                if not wav_dir:
                    sys.exit(f"error: {path}:{n}: {wav!r} is a bare filename; "
                             "pass --wav-dir")
                wav = os.path.join(wav_dir, wav)
            matches.setdefault(found.group(0).lower(), []).append(wav)
    return matches


def audio_link(wav, page_dir):
    """A URL for wav relative to the page. Pure string work, no file access."""
    rel = os.path.relpath(os.path.abspath(wav), os.path.abspath(page_dir))
    return urllib.parse.quote(rel.replace(os.sep, "/"), safe="/")


def build(data, matches, page_dir):
    songs = data.get("songs") or []
    known = {(s.get("id") or "").lower() for s in songs}
    for song in songs:
        wavs = matches.get((song.get("id") or "").lower(), [])
        song["audio"] = [{"name": os.path.basename(w),
                          "src": audio_link(w, page_dir)} for w in wavs]
    unknown = sorted(set(matches) - known)
    payload = json.dumps(data, ensure_ascii=False)
    # Keep the JSON inert inside <script>: no "<" at all. In JSON, "<" can
    # only occur inside strings, where \u003c reads back as "<".
    payload = payload.replace("<", "\\u003c")
    title = f"@{(data.get('creator') or {}).get('handle', '')} · song archive"
    # One pass, so text from the harvest is never searched for markers.
    fill = {"__TITLE__": html_escape(title), "__DATA__": payload}
    page = re.sub(r"__TITLE__|__DATA__", lambda m: fill[m.group(0)],
                  TEMPLATE)
    return page, unknown


def html_escape(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))


# Every page carries this line, so a rebuild knows the page is its own.
GENERATOR = '<meta name="generator" content="suno-aethr make_viewer">'
# Pages made before GENERATOR existed carry this instead.
OLD_PAGE_SIGN = '<script type="application/json" id="data">'


def made_here(path):
    """True when path is a page this program wrote."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(64 * 1024)
    except OSError:
        return False
    return GENERATOR in head or (OLD_PAGE_SIGN in head
                                 and "song archive</title>" in head)


def write_page(out, page):
    """Write page to out and return the path used. A page this program made
    is replaced in one step (a reader never sees half a page); a path held
    by any other file is kept, and the page goes to the next free name."""
    if os.path.exists(out) and made_here(out):
        parent = os.path.dirname(os.path.abspath(out))
        fd, tmp = tempfile.mkstemp(dir=parent, suffix=".html.tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(page)
            os.replace(tmp, out)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return out
    fh, out = crawl.create_new(out, encoding="utf-8")
    with fh:
        fh.write(page)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version",
                    version=f"%(prog)s {__version__}")
    ap.add_argument("harvest")
    ap.add_argument("--out", help="page path (default: <harvest>.html)")
    ap.add_argument("--matches", help="TSV of <audio><TAB><song id>")
    ap.add_argument("--wav-dir", help="folder for bare audio filenames")
    args = ap.parse_args()
    with open(args.harvest, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("format") != crawl.FORMAT:
        sys.exit(f"error: {args.harvest} is format {data.get('format')!r}; "
                 f"re-run suno_crawl.py (format {crawl.FORMAT})")
    matches = (read_matches(args.matches, args.wav_dir)
               if args.matches else {})
    out = args.out or os.path.splitext(args.harvest)[0] + ".html"
    parent = os.path.dirname(os.path.abspath(out))
    os.makedirs(parent, exist_ok=True)
    page, unknown = build(data, matches, parent)
    out = write_page(out, page)
    playable = sum(1 for s in data["songs"] if s["audio"])
    print(f"{len(data['songs'])} songs, {playable} playable -> {out}")
    for sid in unknown:
        print(f"match for {sid} has no song in this harvest", file=sys.stderr)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="generator" content="suno-aethr make_viewer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0c0c0f;--panel:#15151a;--panel2:#1d1d24;--line:#2a2a33;--text:#ececf1;
--dim:#9a9aa8;--faint:#6c6c7a;--accent:#8b7cff;--accent2:#35d0ba;--radius:12px}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans","Noto Sans JP",sans-serif}
a{color:var(--accent2)}
button,select,input{font:inherit;color:inherit}
.hero{position:relative;min-height:220px;background:#111 center/cover no-repeat;display:flex;align-items:flex-end}
.hero::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,#0000 20%,var(--bg) 96%)}
.who{position:relative;z-index:1;display:flex;gap:18px;align-items:flex-end;padding:24px 28px 8px}
.who img{width:104px;height:104px;border-radius:50%;object-fit:cover;border:3px solid var(--bg);background:var(--panel2)}
.who h1{margin:0;font-size:28px}
.who .meta{color:var(--dim)}
.warn{color:#ffb35c}
.bar{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:10px;align-items:center;
padding:12px 28px;background:#0c0c0fe6;backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.bar input[type=search]{flex:1 1 260px;min-width:200px;padding:9px 14px;border-radius:999px;border:1px solid var(--line);background:var(--panel)}
.bar select{padding:8px 10px;border-radius:999px;border:1px solid var(--line);background:var(--panel)}
.chip{padding:7px 13px;border-radius:999px;border:1px solid var(--line);background:var(--panel);cursor:pointer;color:var(--dim)}
.chip[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
.count{color:var(--faint);margin-left:auto}
main{padding:20px 28px 120px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:20px}
.card{background:none;border:0;padding:0;text-align:left;cursor:pointer;color:inherit}
.art{position:relative;aspect-ratio:1;border-radius:var(--radius);overflow:hidden;background:var(--panel2)}
.art img{width:100%;height:100%;object-fit:cover;display:block;transition:transform .25s}
.card:hover .art img{transform:scale(1.04)}
.art .dur{position:absolute;right:8px;bottom:8px;background:#000b;padding:1px 7px;border-radius:6px;font-size:12px}
.art .play{position:absolute;left:8px;bottom:8px;width:36px;height:36px;border-radius:50%;border:0;
background:var(--accent);color:#fff;cursor:pointer;display:grid;place-items:center;font-size:14px;box-shadow:0 4px 14px #0008}
.card h3{margin:9px 0 2px;font-size:15px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card .tags{color:var(--dim);font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card .stats{color:var(--faint);font-size:12px;margin-top:3px;display:flex;gap:10px}
.empty{color:var(--dim);padding:40px 0;text-align:center}
#song{position:fixed;inset:0;z-index:20;background:var(--bg);overflow:auto;display:none}
#song.open{display:block}
.song-top{display:grid;grid-template-columns:minmax(220px,340px) 1fr;gap:32px;padding:28px;max-width:1200px;margin:0 auto}
@media (max-width:760px){.song-top{grid-template-columns:1fr}}
.song-top .cover{aspect-ratio:1;border-radius:16px;overflow:hidden;background:var(--panel2)}
.song-top .cover img,.song-top .cover video{width:100%;height:100%;object-fit:cover;display:block}
.back{position:sticky;top:0;z-index:2;display:flex;gap:12px;align-items:center;padding:12px 28px;background:#0c0c0fe6;border-bottom:1px solid var(--line)}
.back button{border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:7px 14px;cursor:pointer}
.song-top h2{margin:0 0 4px;font-size:30px;line-height:1.15}
.by{color:var(--dim);margin-bottom:14px}
.pills{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}
.pill{background:var(--panel2);border:1px solid var(--line);border-radius:999px;padding:3px 10px;font-size:12.5px;color:var(--dim)}
.kv{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;color:var(--dim);margin:12px 0}
.kv b{color:var(--faint);font-weight:500}
.caption{background:var(--panel);border-left:3px solid var(--accent);padding:10px 14px;border-radius:8px;margin:14px 0;white-space:pre-wrap}
.tracks{margin:14px 0}
.tracks .t{display:flex;align-items:center;gap:10px;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin-bottom:6px}
.tracks .t button{width:34px;height:34px;border-radius:50%;border:0;background:var(--accent);color:#fff;cursor:pointer}
.tracks .t span{color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:32px;padding:0 28px 140px;max-width:1200px;margin:0 auto}
@media (max-width:900px){.cols{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:18px 20px}
.box h4{margin:0 0 12px;font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:var(--faint)}
.lyrics{white-space:pre-wrap;line-height:1.7;margin:0;font:inherit}
.lyrics .sec{color:var(--accent);font-weight:600}
.style{white-space:pre-wrap;color:var(--dim)}
.more{border:0;background:none;color:var(--text);font-weight:600;cursor:pointer;padding:0}
.cm{display:flex;gap:10px;margin:0 0 16px}
.cm .av{flex:none;width:34px;height:34px;border-radius:50%;display:grid;place-items:center;font-weight:700;color:#fff}
.cm .body{min-width:0;flex:1}
.cm .hd{display:flex;flex-wrap:wrap;gap:6px;align-items:baseline}
.cm .name{font-weight:600}
.cm .handle,.cm .when{color:var(--faint);font-size:12.5px}
.cm .ts{font-size:12px;background:var(--panel2);border-radius:6px;padding:0 6px;color:var(--accent2)}
.cm .txt{white-space:pre-wrap;overflow-wrap:anywhere;margin:3px 0}
.cm .likes{color:var(--faint);font-size:12px}
.replies{margin:10px 0 0;padding-left:14px;border-left:2px solid var(--line)}
.player{position:fixed;left:0;right:0;bottom:0;z-index:30;display:none;grid-template-columns:auto 1fr auto auto;gap:14px;align-items:center;
padding:10px 20px;background:#141419f2;border-top:1px solid var(--line);backdrop-filter:blur(8px)}
.player.on{display:grid}
.player img{width:48px;height:48px;border-radius:8px;object-fit:cover;background:var(--panel2)}
.player .np{min-width:0}
.player .np b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.player .np span{color:var(--faint);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:block}
.player .ctl{display:flex;gap:8px;align-items:center}
.player .ctl button{width:38px;height:38px;border-radius:50%;border:1px solid var(--line);background:var(--panel);cursor:pointer}
.player .ctl button.main{background:var(--accent);border-color:var(--accent);color:#fff}
.player .vol{display:flex;gap:6px;align-items:center;color:var(--faint);font-size:12px}
.player .vol button{width:32px;height:32px;border-radius:50%;border:1px solid var(--line);background:var(--panel);cursor:pointer}
.player .vol input[type=range]{width:110px;flex:none}
.player .vol span{min-width:3.2em;text-align:right}
@media (max-width:600px){.player .vol input[type=range]{width:70px}}
.player .seek{grid-column:1/-1;display:flex;gap:10px;align-items:center;color:var(--faint);font-size:12px}
.player input[type=range]{flex:1;accent-color:var(--accent)}
.err{color:#ff7b7b;font-size:12px}
</style>
</head>
<body>
<script type="application/json" id="data">__DATA__</script>
<header class="hero" id="hero"><div class="who"><img id="avatar" alt=""><div>
<h1 id="handle"></h1><div class="meta" id="meta"></div></div></div></header>
<div class="bar">
<input type="search" id="q" placeholder="Search titles, lyrics, styles, captions, comments">
<select id="sort" aria-label="Sort">
<option value="new">Newest</option><option value="old">Oldest</option>
<option value="plays">Most played</option><option value="likes">Most liked</option>
<option value="comments">Most comments</option><option value="title">Title A–Z</option>
</select>
<button class="chip" data-f="lyrics" aria-pressed="false">Has lyrics</button>
<button class="chip" data-f="comments" aria-pressed="false">Has comments</button>
<button class="chip" data-f="audio" aria-pressed="false" id="fAudio">Playable</button>
<span class="count" id="count"></span>
</div>
<main><div class="grid" id="grid"></div><div class="empty" id="none" hidden>No songs match.</div></main>
<section id="song" aria-modal="true" role="dialog"></section>
<div class="player" id="player">
<img id="pCover" alt=""><div class="np"><b id="pTitle"></b><span id="pFile"></span></div>
<div class="ctl"><button id="pPrev" title="Previous">⏮</button><button id="pPlay" class="main" title="Play">▶</button><button id="pNext" title="Next">⏭</button></div>
<div class="vol"><button id="pMute" title="Mute">🔊</button><input type="range" id="pVol" min="0" max="100" step="1" value="40" aria-label="Volume"><span id="pVolN">40%</span></div>
<div class="seek"><span id="pCur">0:00</span><input type="range" id="pSeek" min="0" max="1000" value="0"><span id="pDur">0:00</span><span class="err" id="pErr"></span></div>
</div>
<audio id="audio" preload="none"></audio>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const songs = D.songs || [];
const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag);
  if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const safeUrl = u => (typeof u === "string" && /^https?:\/\//i.test(u)) ? u : "";
const dur = s => { s = Math.round(+s || 0); return `${Math.floor(s/60)}:${String(s%60).padStart(2,"0")}`; };
const when = iso => { if (!iso) return ""; const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"}); };
const day = iso => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleDateString(undefined, {dateStyle:"medium"}); };
const num = n => (n || 0).toLocaleString();
const hue = s => { let h = 0; for (const c of String(s)) h = (h * 31 + c.codePointAt(0)) % 360; return h; };
const cover = s => safeUrl((s.art||{}).cover_image_url) || safeUrl((s.art||{}).cover_image_large_url);
const coverLarge = s => safeUrl((s.art||{}).cover_image_large_url) || safeUrl((s.art||{}).cover_image_url);
const comments = s => s.comments || [];
const commentTotal = s => comments(s).reduce((n, c) => n + 1 + (c.replies||[]).length, 0);

// Header
const C = D.creator || {}, R = D.crawl || {};
if (safeUrl(C.banner_url)) $("hero").style.backgroundImage =
  `url("${safeUrl(C.banner_url).replace(/["\\\n\r\f]/g, encodeURIComponent)}")`;
if (safeUrl(C.avatar_url)) $("avatar").src = safeUrl(C.avatar_url); else $("avatar").hidden = true;
$("handle").textContent = "@" + (C.handle || "");
const meta = $("meta");
meta.textContent = `${num(songs.length)} songs · ${num(songs.reduce((n,s)=>n+commentTotal(s),0))} comments · scraped ${when(R.crawled_at)}`;
if (R.complete === false) meta.append(" · ", el("span", "warn", `incomplete: ${R.stopped_reason || ""}`));
if (R.comment_failures) meta.append(" · ", el("span", "warn", `comments missing on ${R.comment_failures} songs`));
if (!songs.some(s => (s.audio||[]).length)) $("fAudio").hidden = true;

// Search text per song
const hay = new Map(songs.map(s => [s, [s.title, s.lyrics, s.caption, s.display_tags,
  (s.generation||{}).style, ...comments(s).flatMap(c => [c.text, c.author_name, c.author_handle,
  ...(c.replies||[]).flatMap(r => [r.text, r.author_name, r.author_handle])])]
  .filter(Boolean).join("\n").toLowerCase()]));

const filters = new Set();
document.querySelectorAll(".chip").forEach(b => b.onclick = () => {
  const f = b.dataset.f; filters.has(f) ? filters.delete(f) : filters.add(f);
  b.setAttribute("aria-pressed", filters.has(f)); render(); });
$("q").oninput = render; $("sort").onchange = render;

const sorters = {
  new: (a,b) => String(b.created_at).localeCompare(String(a.created_at)),
  old: (a,b) => String(a.created_at).localeCompare(String(b.created_at)),
  plays: (a,b) => ((b.stats||{}).play_count||0) - ((a.stats||{}).play_count||0),
  likes: (a,b) => ((b.stats||{}).upvote_count||0) - ((a.stats||{}).upvote_count||0),
  comments: (a,b) => commentTotal(b) - commentTotal(a),
  title: (a,b) => String(a.title||"").localeCompare(String(b.title||""), undefined, {sensitivity:"base"}),
};
let shown = [];
function render() {
  const q = $("q").value.trim().toLowerCase();
  shown = songs.filter(s => (!q || hay.get(s).includes(q))
    && (!filters.has("lyrics") || (s.lyrics||"").trim())
    && (!filters.has("comments") || comments(s).length)
    && (!filters.has("audio") || (s.audio||[]).length)).sort(sorters[$("sort").value]);
  const grid = $("grid"); grid.replaceChildren();
  for (const s of shown) grid.append(card(s));
  $("none").hidden = shown.length > 0;
  $("count").textContent = `${shown.length} of ${songs.length}`;
}
function card(s) {
  const b = el("div", "card"); b.tabIndex = 0; b.setAttribute("role", "button");
  const art = el("div", "art"); const img = el("img"); img.loading = "lazy"; img.alt = "";
  if (cover(s)) img.src = cover(s); art.append(img, el("span", "dur", dur(s.duration_seconds)));
  if ((s.audio||[]).length) { const p = el("button", "play", "▶"); p.title = "Play";
    p.onclick = e => { e.stopPropagation(); playSong(s, 0); }; art.append(p); }
  const st = s.stats || {};
  const stats = el("div", "stats"); stats.append(el("span", "", `▶ ${num(st.play_count)}`),
    el("span", "", `♥ ${num(st.upvote_count)}`), el("span", "", `💬 ${num(commentTotal(s))}`));
  b.append(art, el("h3", "", s.title || "(untitled)"),
    el("div", "tags", s.display_tags || (s.generation||{}).style || ""), stats);
  b.onclick = () => { location.hash = "song=" + encodeURIComponent(s.id); };
  b.onkeydown = e => { if (e.key === "Enter") b.onclick(); };
  return b;
}

// Song page
const byId = new Map(songs.map(s => [s.id, s]));
const NIL = "00000000-0000-0000-0000-000000000000";  // Suno's "no source"
function lyricsNode(text) {
  const pre = el("pre", "lyrics");
  for (const line of String(text).split("\n")) {
    if (/^\s*\[[^\]]+\]\s*$/.test(line)) pre.append(el("span", "sec", line));
    else pre.append(line);
    pre.append("\n");
  }
  return pre;
}
function commentNode(c) {
  const box = el("div", "cm");
  const av = el("div", "av", (c.author_name || c.author_handle || "?").trim().charAt(0).toUpperCase());
  av.style.background = `hsl(${hue(c.author_handle || c.author_name)} 45% 38%)`;
  const body = el("div", "body"), hd = el("div", "hd");
  hd.append(el("span", "name", c.author_name || c.author_handle || "unknown"));
  if (c.author_handle) hd.append(el("span", "handle", "@" + c.author_handle));
  hd.append(el("span", "when", when(c.created_at)));
  if (c.track_timestamp != null) hd.append(el("span", "ts", "at " + dur(c.track_timestamp)));
  body.append(hd, el("div", "txt", c.text || ""));
  if (c.likes) body.append(el("div", "likes", `♥ ${num(c.likes)}`));
  if ((c.replies||[]).length) { const r = el("div", "replies");
    for (const x of c.replies) r.append(commentNode(x)); body.append(r); }
  box.append(av, body); return box;
}
// Styles as Suno shows them: the short display_tags, and on "More" the full
// style prompt followed by each excluded style marked with "‑".
function stylesBox(s) {
  const g = s.generation || {}, sb = el("div", "box"); sb.style.marginTop = "20px";
  sb.append(el("h4", "", "Styles"));
  const excluded = String(g.excluded_styles || "").split(",").map(x => x.trim())
    .filter(Boolean).map(x => "\u2011" + x).join(", ");
  const full = [g.style, excluded].filter(x => (x || "").trim()).join(", ");
  const short = (s.display_tags || "").trim();
  const text = el("div", "style");
  if (!full && !short) { text.textContent = "No styles."; sb.append(text); return sb; }
  if (!short || short === full) { text.textContent = full || short; sb.append(text); return sb; }
  const more = el("button", "more", "\u2026 More"); let open = false;
  const show = () => { text.textContent = open ? full : short + " "; text.append(more);
    more.textContent = open ? " Less" : "\u2026 More"; };
  more.onclick = () => { open = !open; show(); };
  show(); sb.append(text); return sb;
}
function openSong(s) {
  const g = s.generation || {}, st = s.stats || {}, pane = $("song");
  pane.replaceChildren();
  const back = el("div", "back"), bb = el("button", "", "← All songs");
  bb.onclick = () => { history.length > 1 ? history.back() : (location.hash = ""); };
  back.append(bb); const link = el("a", "", "Open on Suno ↗");
  if (safeUrl(s.url)) { link.href = safeUrl(s.url); link.target = "_blank"; link.rel = "noopener"; back.append(link); }
  const top = el("div", "song-top"), cov = el("div", "cover");
  if (safeUrl((s.art||{}).cover_video_url)) {
    const v = el("video"); v.src = safeUrl(s.art.cover_video_url); v.poster = coverLarge(s);
    v.muted = true; v.loop = true; v.autoplay = true; v.playsInline = true; cov.append(v);
  } else { const i = el("img"); i.alt = ""; if (coverLarge(s)) i.src = coverLarge(s); cov.append(i); }
  const info = el("div");
  info.append(el("h2", "", s.title || "(untitled)"),
    el("div", "by", `@${s.handle || C.handle || ""} · ${day(s.created_at)} · ${dur(s.duration_seconds)}`));
  const pills = el("div", "pills");
  for (const t of String(s.display_tags || "").split(",").map(x => x.trim()).filter(Boolean)) pills.append(el("span", "pill", t));
  info.append(pills);
  const kv = el("div", "kv");
  const row = (k, v) => { if (v == null || v === "") return; kv.append(el("b", "", k), el("span", "", String(v))); };
  row("Created", when(s.created_at)); row("Model", g.model_name); row("Type", g.type); row("Task", g.task);
  row("Plays", num(st.play_count)); row("Likes", num(st.upvote_count)); row("Comments", num(commentTotal(s)));
  if (g.cover_clip_id && byId.has(g.cover_clip_id)) row("Cover of", byId.get(g.cover_clip_id).title);
  if (g.cover_clip_id && g.cover_clip_id !== NIL && !byId.has(g.cover_clip_id)) row("Cover of", "a song not in this catalog");
  if (g.edited_clip_id && byId.has(g.edited_clip_id)) row("Edited from", byId.get(g.edited_clip_id).title);
  info.append(kv);
  if (s.caption) info.append(el("div", "caption", s.caption));
  if ((s.audio||[]).length) { const tr = el("div", "tracks");
    s.audio.forEach((a, i) => { const t = el("div", "t"), b = el("button", "", "▶"); b.title = "Play";
      b.onclick = () => playSong(s, i); t.append(b, el("span", "", a.name)); tr.append(t); });
    info.append(tr); }
  top.append(cov, info);
  const cols = el("div", "cols"), left = el("div"), right = el("div");
  const lb = el("div", "box"); lb.append(el("h4", "", "Lyrics"));
  // Suno shows "[Instrumental]" for an instrumental song with no lyrics.
  lb.append((s.lyrics||"").trim() ? lyricsNode(s.lyrics)
    : el("div", "style", g.make_instrumental ? "[Instrumental]" : "No lyrics."));
  left.append(lb);
  left.append(stylesBox(s));
  const cb = el("div", "box"); cb.append(el("h4", "", `Comments (${num(commentTotal(s))})`));
  if (s.comments == null) cb.append(el("div", "warn", "Comments could not be fetched: " + (s.comments_error || "")));
  else if (!comments(s).length) cb.append(el("div", "style", "No comments."));
  else for (const c of comments(s)) cb.append(commentNode(c));
  right.append(cb); cols.append(left, right);
  pane.append(back, top, cols); pane.classList.add("open"); pane.scrollTop = 0;
  document.title = `${s.title} · @${C.handle || ""}`;
}
function route() {
  const m = location.hash.match(/song=([^&]+)/), s = m && byId.get(decodeURIComponent(m[1]));
  if (s) openSong(s); else { $("song").classList.remove("open"); document.title = `@${C.handle || ""} · song archive`; }
}
window.addEventListener("hashchange", route);
document.addEventListener("keydown", e => { if (e.key === "Escape" && $("song").classList.contains("open")) location.hash = ""; });

// Player: one audio element; nothing loads until play is pressed.
const A = $("audio"); let cur = null, curIdx = 0;
function playSong(s, i) {
  cur = s; curIdx = i; const a = s.audio[i];
  $("pErr").textContent = ""; A.src = a.src; A.play().catch(() => {});
  $("pTitle").textContent = s.title || ""; $("pFile").textContent = a.name;
  $("pCover").src = cover(s) || ""; $("player").classList.add("on");
}
function step(d) {
  const list = (shown.length ? shown : songs).filter(s => (s.audio||[]).length);
  if (!list.length) return; let i = list.indexOf(cur);
  i = i < 0 ? 0 : (i + d + list.length) % list.length; playSong(list[i], 0);
}
$("pPlay").onclick = () => { if (!cur) return step(1); A.paused ? A.play().catch(() => {}) : A.pause(); };
$("pNext").onclick = () => step(1); $("pPrev").onclick = () => step(-1);
A.onplay = () => $("pPlay").textContent = "⏸"; A.onpause = () => $("pPlay").textContent = "▶";
A.onended = () => step(1);
A.ontimeupdate = () => { $("pCur").textContent = dur(A.currentTime);
  if (A.duration) { $("pDur").textContent = dur(A.duration); $("pSeek").value = A.currentTime / A.duration * 1000; } };
$("pSeek").oninput = e => { if (A.duration) A.currentTime = e.target.value / 1000 * A.duration; };
// Volume: starts at 40% each time the page opens.
const VOL_DEFAULT = 0.4;
A.volume = VOL_DEFAULT;
function showVol() { const v = A.muted ? 0 : A.volume;
  $("pVol").value = Math.round(v * 100); $("pVolN").textContent = `${Math.round(v * 100)}%`;
  $("pMute").textContent = v === 0 ? "🔇" : v < 0.5 ? "🔉" : "🔊";
  $("pMute").title = A.muted ? "Unmute" : "Mute"; }
$("pVol").oninput = e => { A.volume = e.target.value / 100; A.muted = false; showVol(); };
$("pMute").onclick = () => { if (A.muted || A.volume === 0) { A.muted = false; if (A.volume === 0) A.volume = VOL_DEFAULT; }
  else A.muted = true; showVol(); };
A.onvolumechange = showVol; showVol();
A.onerror = () => { $("pErr").textContent = "This audio file could not be opened from here."; };

render(); route();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
