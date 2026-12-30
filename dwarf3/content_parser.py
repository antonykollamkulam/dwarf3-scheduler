"""Content-based schedule parser (port of the Android v1.0.1 ContentScheduleParser).

Every value in a row is recognised by what it looks like, never by its column
position, so header-less, misaligned-header, reordered-column and free-text
pastes all parse the same way. Ambiguous times (e.g. ":35", a missing hour)
are never guessed: the row is flagged and marked push_blocked.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from dwarf3.astronomy import daylight_window_warnings, evaluate_target_window
from dwarf3.catalog import format_dec_dms, format_ra_hms
from dwarf3.tables import (
    TASK_GAP_MIN,
    estimate_duration_min,
    estimate_frames,
    normalize_filter,
    normalize_gain,
    normalize_shutter,
    recommend_settings,
)

I = re.I
MER = r"(?:[ap]\.?\s?m\.?)"
SEP = r"(?:\s*(?:-|to|till|until|thru|through)\s*|\s*~\s*)"
TOK = r"(?:[:.]\d{2}(?!\d)(?:\s?MERX)?|\d{1,2}[:.]\d{2}(?!\d)(?:\s?MERX)?|\d{1,2}\s?MERX|\d{1,2}(?![\d:.]|\s*/))"


def _rx(p: str) -> str:
    return p.replace("TOKX", TOK.replace("MERX", MER)).replace("SEPX", SEP).replace("MERX", MER)


range_re = re.compile(_rx(r"(?<![\w:.])(?:from\s+)?(TOKX)SEPX(TOKX)(?![\w:])"), I)
single_re = re.compile(_rx(r"(?<![\w:.])(?:(from|at|starting|start|till|until|to|by)\s+)?([:.]\d{2}(?!\d)(?:\s?MERX)?|\d{1,2}[:.]\d{2}(?!\d)(?:\s?MERX)?|\d{1,2}\s?MERX)"), I)
bare_word_re = re.compile(r"\b(from|at|starting|start|till|until|to|by)\s+(\d{1,2})(?![\d:.]|\s?[ap]\.?\s?m\b)", I)
compact_range_re = re.compile(r"(?<![\w:.])(\d{4})\s*(?:-|to)\s*(\d{4})(?![\w:])", I)

DURATION_RE = re.compile(r"\bfor\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", I)
DURATION2_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(hours?|hrs?)\b", I)
SHUTTER_RE = re.compile(r"(?<![\w./:])(\d+\s*/\s*\d+|\d+(?:\.\d+)?)\s*(?:seconds|second|secs|sec|s|\"|″|”)(?![a-z])", I)
MIN_TOKEN_RE = re.compile(r"(?<![\w./:])(\d+(?:\.\d+)?)\s*(?:minutes|minute|mins|min)\b", I)
GAIN_RE = re.compile(r"\b(?:gain|iso)\s*[:=]?\s*(\d+)\b|\bg\s?(\d{1,3})\b", I)
FRAMES_RE = re.compile(r"\b(\d+)\s*(?:frames?|shots?|subs?|exposures?|imgs?|images?|qty|count)\b|(?<![\w.])[x×]\s?(\d+)\b|\b(\d+)\s*[x×](?![\w\d])", I)
FILTER_HO_RE = re.compile(r"\bHO\b")
FILTER_CI_RE = re.compile(r"\b(?:duo[\s-]?band|dual[\s-]?band|narrow[\s-]?band|astro|uv\s*/?\s*ir[\s-]?cut|ir[\s-]?cut|vis(?:ible)?|clear)(?:\s+filter)?\b", I)
MOSAIC_RE = re.compile(r"\bmosaic\b\s*(?:(\d+(?:\.\d+)?)\s*%?\s*[x×]\s*(\d+(?:\.\d+)?)\s*%?)?", I)
MD_SEP_RE = re.compile(r"^[\s|:\\+-]+$")
HEADER_WORDS = {
    "time", "window", "slot", "start", "end", "target", "object", "dso", "name", "filter", "mode",
    "shutter", "exposure", "exp", "sub", "subs", "gain", "iso", "frames", "frame", "count", "qty", "shots", "mosaic", "ra", "dec", "duration",
}
INT_RE = re.compile(r"(?<![\w./:])\d+(?![\w/:])")
DESIG_BEFORE_RE = re.compile(
    r"\b(M|Messier|NGC|IC|C|Caldwell|SH2?|Sharpless|B|Barnard|Cr|Collinder|Mel|Melotte|Tr|Trumpler|Stock|LDN|LBN|UGC|PGC|ARP|Abell|Part|Session|Round)\s*-?$",
    I,
)
LABEL_LEFTOVER_RE = re.compile(r"\b(filter|shutter|exposure|exp|gain|iso|frames?|subs?|count|qty|time|target|start|end|from|at)\b\s*[:=]?", I)
AGAIN_WORDS = re.compile(r"\b(again|same|repeat|cont\.?|part\s*\d+|session\s*\d+|round\s*\d+)\b", I)
UNIT_WORDS = {
    "s", "sec", "secs", "second", "seconds", "min", "mins", "h", "hr", "hrs", "hour", "hours",
    "frames", "frame", "subs", "sub", "shots", "gain", "iso", "filter", "to", "from", "till", "until", "for", "pm", "am",
    "duo", "band", "duo-band", "duoband", "dual", "dual-band", "astro", "vis", "visible", "clear",
    "uv", "ir", "cut", "ho", "ha", "oiii", "x", "and", "then", "narrowband", "mosaic",
}
PAREN_CONT_RE = re.compile(r"^\s*\((?:M|NGC|IC|C|SH2?)\s*[-]?\s*\d+[A-Z]?\)", I)


class Clock:
    def __init__(self, raw: str, hour: int | None, minute: int, meridiem: str | None, invalid: str | None = None):
        self.raw = raw
        self.hour = hour
        self.minute = minute
        self.meridiem = meridiem
        self.invalid = invalid


class Row:
    def __init__(self) -> None:
        self.raw = ""
        self.start: Clock | None = None
        self.end: Clock | None = None
        self.duration_min: int | None = None
        self.target = ""
        self.filter: str | None = None
        self.shutter: str | None = None
        self.gain: str | None = None
        self.frames: str | None = None
        self.gain_from_bare = False
        self.frames_from_bare = False
        self.mosaic = False
        self.h_scale = 100
        self.v_scale = 100
        self.errors: list[str] = []
        self.blocked = False


def _norm_mer(s: str | None) -> str | None:
    if not s or not s.strip():
        return None
    c = s.lower().replace(".", "").replace(" ", "")
    return "pm" if c.startswith("p") else "am" if c.startswith("a") else None


def normalize_text(text: str) -> str:
    s = text
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009"):
        s = s.replace(ch, " ")
    s = s.replace("\u200b", "")
    for ch in ("–", "—", "−", "‑", "‒"):
        s = s.replace(ch, "-")
    s = re.sub(r"\b([apAP])\.\s?[mM]\.?", lambda m: m.group(1).lower() + "m", s)
    return s


def parse_clock(tok_in: str) -> Clock:
    t = tok_in.strip()
    mer_match = re.search(r"\s?(" + MER + r")$", t, I)
    mer = _norm_mer(mer_match.group(1)) if mer_match else None
    core = t[: mer_match.start()].strip() if mer_match else t
    if core.startswith(":") or core.startswith("."):
        try:
            mm = int(core[1:])
        except ValueError:
            mm = 0
        return Clock(t, None, mm, mer)
    if ":" in core or "." in core:
        parts = re.split(r"[:.]", core)
        h, m = int(parts[0]), int(parts[1])
        bad = None
        if h > 23:
            bad = "hour " + parts[0] + " is not a valid hour"
        elif m > 59:
            bad = "minute " + parts[1] + " is not valid"
        elif mer is not None and (h > 12 or h == 0):
            bad = f"hour {h} cannot be combined with {mer}"
        return Clock(t, h, m, mer, bad)
    if len(core) == 4 and core.isdigit():
        h, m = int(core[:2]), int(core[2:])
        bad = f"'{core}' is not a valid time" if h > 23 or m > 59 else None
        return Clock(t, h, m, None, bad)
    try:
        h = int(core)
    except ValueError:
        return Clock(t, None, 0, mer, f"'{t}' is not a valid time")
    bad = f"hour {h} is not a valid hour" if h > 23 or (mer is not None and (h > 12 or h == 0)) else None
    return Clock(t, h, 0, mer, bad)


def has_time(line: str) -> bool:
    return bool(range_re.search(line) or compact_range_re.search(line) or single_re.search(line) or bare_word_re.search(line))


def is_header(line: str) -> bool:
    l = line.lower()
    if has_time(l):
        return False
    words = [w for w in re.split(r"[^A-Za-z]+", l) if w]
    if not words:
        return False
    hits = sum(1 for w in words if w in HEADER_WORDS)
    return hits >= 2 and hits >= len(words) - 1


def strip_bullet(line: str) -> str:
    return re.sub(r"^\s*(?:[-*•●▪◦‣·]+\s+|\(?\d{1,2}[.)]\s+)", "", line).strip()


def is_continuation(line: str) -> bool:
    if has_time(line) or is_header(line):
        return False
    if PAREN_CONT_RE.match(line):
        return True
    words = [w for w in re.split(r"[^A-Za-z\-]+", line.lower()) if w]
    return all(w in UNIT_WORDS for w in words)


def split_sentences(line: str) -> list[str]:
    out: list[str] = []
    for tp in re.split(r"\s*(?:\bthen\b|\bafter that\b)\s*", line, flags=I):
        semis = [p.strip(" ,.") for p in tp.split(";")]
        semis = [p for p in semis if p]
        if len(semis) <= 1:
            t = tp.strip(" ,.")
            if t:
                out.append(t)
            continue
        if sum(1 for p in semis if has_time(p)) >= 2:
            out.extend(semis)
        else:
            out.append(" ".join(semis))
    return out


def split_rows(text: str) -> list[str]:
    out: list[str] = []
    for raw_line in normalize_text(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if MD_SEP_RE.match(line) and "-" in line:
            continue
        line = strip_bullet(line).replace("|", "\t")
        if not line.strip():
            continue
        if is_header(line.replace("\t", " ")):
            continue
        for p in split_sentences(line):
            if out and is_continuation(p):
                out[-1] = out[-1] + " " + p
            else:
                out.append(p)
    return out


def _cut(s: str, a: int, b: int) -> str:
    return s[:a] + " " * (b - a) + s[b:]


def extract_row(row_text: str) -> Row:
    row = Row()
    row.raw = row_text
    s = row_text.replace("\t", " ").replace("|", " ").replace(",", " ")
    m = MOSAIC_RE.search(s)
    if m:
        row.mosaic = True
        if m.group(1) and m.group(2):
            g1, g2 = float(m.group(1)), float(m.group(2))
            row.h_scale = max(100, min(180, int(round(g1 * 100 if g1 <= 3.0 else g1))))
            row.v_scale = max(100, min(180, int(round(g2 * 100 if g2 <= 3.0 else g2))))
        else:
            row.h_scale, row.v_scale = 130, 130
        s = _cut(s, *m.span())
    cr = compact_range_re.search(s)
    rm = range_re.search(s)
    if cr and (rm is None or cr.start() <= rm.start()):
        row.start = parse_clock(cr.group(1))
        row.end = parse_clock(cr.group(2))
        s = _cut(s, *cr.span())
    elif rm:
        row.start = parse_clock(rm.group(1))
        row.end = parse_clock(rm.group(2))
        s = _cut(s, *rm.span())
    else:
        sm = single_re.search(s) or bare_word_re.search(s)
        if sm:
            word = (sm.group(1) or "").lower()
            c = parse_clock(sm.group(2))
            if word in ("till", "until", "to", "by"):
                row.end = c
            else:
                row.start = c
            s = _cut(s, *sm.span())
            sm2 = single_re.search(s)
            if sm2 and row.end is None and row.start is not None:
                row.end = parse_clock(sm2.group(2))
                s = _cut(s, *sm2.span())

    m = DURATION_RE.search(s)
    if m:
        v = float(m.group(1))
        row.duration_min = int(v * 60) if m.group(2).lower().startswith("h") else int(v)
        s = _cut(s, *m.span())
    if row.duration_min is None:
        m = DURATION2_RE.search(s)
        if m:
            row.duration_min = int(float(m.group(1)) * 60)
            s = _cut(s, *m.span())

    m = FILTER_CI_RE.search(s) or FILTER_HO_RE.search(s)
    if m:
        row.filter = m.group(0)
        s = _cut(s, *m.span())
    m = SHUTTER_RE.search(s)
    if m:
        row.shutter = m.group(1).replace(" ", "")
        s = _cut(s, *m.span())
    # Minutes token: <= 2 min is a shutter (60s/90s/120s max on DWARF 3); >= 3 min is a session duration
    for mm in list(MIN_TOKEN_RE.finditer(s)):
        val_min = float(mm.group(1))
        if val_min <= 2.0 and row.shutter is None:
            v = val_min * 60
            row.shutter = str(int(v)) if v == int(v) else str(v)
            s = _cut(s, *mm.span())
        elif val_min >= 3.0 and row.duration_min is None:
            row.duration_min = int(round(val_min))
            s = _cut(s, *mm.span())
    m = GAIN_RE.search(s)
    if m:
        row.gain = m.group(1) or m.group(2)
        s = _cut(s, *m.span())
    m = FRAMES_RE.search(s)
    if m:
        row.frames = next(g for g in m.groups() if g)
        s = _cut(s, *m.span())

    ints = [mm for mm in INT_RE.finditer(s) if not DESIG_BEFORE_RE.search(s[: mm.start()].rstrip())]
    nums = [mm.group(0) for mm in ints]
    for mm in reversed(ints):
        s = _cut(s, *mm.span())
    if row.gain is None and row.frames is None:
        if len(nums) >= 2:
            row.gain = nums.pop(0)
            row.frames = nums.pop(0)
            row.gain_from_bare = True
            row.frames_from_bare = True
        elif len(nums) == 1:
            if int(nums[0]) > 240:
                row.frames = nums.pop(0)
                row.frames_from_bare = True
            else:
                row.gain = nums.pop(0)
                row.gain_from_bare = True
    elif row.gain is None and nums:
        row.gain = nums.pop(0)
        row.gain_from_bare = True
    elif row.frames is None and nums:
        row.frames = nums.pop(0)
        row.frames_from_bare = True

    s = LABEL_LEFTOVER_RE.sub(" ", s)
    t = re.sub(r"\s+", " ", s).strip(" -,.:;/×")
    t = re.sub(r"^(?:shoot|capture|image|please|the)\s+", "", t, flags=I).strip()
    row.target = t
    return row


def _cells(line: str) -> list[str]:
    if "\t" in line:
        parts = line.split("\t")
    elif line.count(",") >= 2:
        parts = line.split(",")
    elif line.count(";") >= 2:
        parts = line.split(";")
    else:
        parts = re.split(r"\s{2,}", line)
    return [p.strip() for p in parts if p.strip()]


def header_hints(text: str) -> list[str] | None:
    for raw_line in normalize_text(text).splitlines():
        line = raw_line.strip().replace("|", "\t")
        if not line or not is_header(line.replace("\t", " ")):
            continue
        cells = [c.lower() for c in _cells(line)]
        if len(cells) < 3:
            return None
        roles = []
        for c in cells:
            w = [x for x in re.split(r"[^A-Za-z]+", c) if x]
            if any(x in {"time", "window", "slot", "start"} for x in w):
                roles.append("time")
            elif any(x in {"target", "object", "dso", "name"} for x in w):
                roles.append("target")
            elif any(x in {"filter", "mode"} for x in w):
                roles.append("filter")
            elif any(x in {"shutter", "exposure", "exp"} for x in w):
                roles.append("shutter")
            elif any(x in {"gain", "iso"} for x in w):
                roles.append("gain")
            elif any(x in {"frames", "frame", "count", "subs", "qty", "shots"} for x in w):
                roles.append("frames")
            else:
                roles.append("other")
        return roles
    return None


def apply_header_hints(row: Row, row_text: str, hints: list[str] | None) -> None:
    if hints is None or "gain" not in hints or "frames" not in hints:
        return
    gi, fi = hints.index("gain"), hints.index("frames")
    if gi < fi:
        return
    # If both gain & frames came from bare integers and the header puts Frames before Gain, swap them!
    if row.gain_from_bare and row.frames_from_bare and row.gain is not None and row.frames is not None:
        row.gain, row.frames = row.frames, row.gain
        return
    line = row_text.replace("|", "\t")
    cells = _cells(line)
    if len(cells) != len(hints):
        return
    g, f = cells[gi], cells[fi]
    if re.fullmatch(r"\d+", g) and re.fullmatch(r"\d+", f):
        row.gain, row.frames = g, f


def _to24(h: int, m: int, mer: str | None) -> tuple[int, int]:
    hh = h
    if mer == "pm" and hh != 12:
        hh += 12
    if mer == "am" and hh == 12:
        hh = 0
    return hh, m


def _evening(h: int, m: int) -> tuple[int, int]:
    if h >= 13 or h == 0:
        return h, m
    if h == 12:
        return 0, m
    if 6 <= h <= 11:
        return h + 12, m
    return h, m


def resolve_pair(a: Clock, b: Clock | None) -> tuple[tuple[int, int], tuple[int, int] | None]:
    ah = a.hour
    assert ah is not None
    if b is None:
        return (_to24(ah, a.minute, a.meridiem) if a.meridiem else _evening(ah, a.minute)), None
    bh = b.hour
    assert bh is not None
    am, bm = a.meridiem, b.meridiem
    a_raw, b_raw = a.raw.strip(), b.raw.strip()
    a24 = am is None and (ah >= 13 or ah == 0 or (len(a_raw) == 4 and a_raw.isdigit()))
    b24 = bm is None and (bh >= 13 or bh == 0 or (len(b_raw) == 4 and b_raw.isdigit()))
    if am is None and bm is None:
        if a24 or b24:
            st = (ah, a.minute) if a24 else _evening(ah, a.minute)
            if b24:
                en = (bh, b.minute)
            elif bh == 12:
                en = (0, b.minute)
            else:
                e1 = (bh, b.minute)
                e2 = (bh + 12, b.minute)
                en = e2 if (6 <= bh <= 11 and e1[0] <= st[0]) else e1
            return st, en
        return _evening(ah, a.minute), _evening(bh, b.minute)
    if am is None and bm is not None:
        if a24:
            return (ah, a.minute), _to24(bh, b.minute, bm)
        if bm == "pm":
            am = "pm" if (ah <= bh or ah == 12) else "am"
        else:
            am = "pm" if 6 <= ah <= 11 else "am"
    elif am is not None and bm is None:
        if b24:
            return _to24(ah, a.minute, am), (bh, b.minute)
        if am == "pm":
            bm = "am" if (bh == 12 or bh < ah) else "pm"
        else:
            bm = "am" if (bh >= ah and bh != 12) else "pm"
    return _to24(ah, a.minute, am), _to24(bh, b.minute, bm)


def clock_problem(c: Clock, which: str) -> str | None:
    label = which.capitalize()
    if c.hour is None:
        return f"{label} time '{c.raw.strip()}' is missing its hour — please edit"
    if c.invalid is not None:
        return f"{label} time '{c.raw.strip()}': {c.invalid} — please edit"
    return None


class Slot:
    def __init__(self) -> None:
        self.start: datetime | None = None
        self.end: datetime | None = None
        self.end_derived: str | None = None


def parse_content_schedule(
    text: str,
    night_date_str: str,
    tz_name: str,
    lat_deg: float,
    lon_deg: float,
    min_alt_deg: float,
    weather: dict[str, Any] | None,
    mount_mode: str,
    catalog: Any,
) -> dict[str, Any] | None:
    hints = header_hints(text)
    rows: list[Row] = []
    for rt in split_rows(text):
        r = extract_row(rt)
        apply_header_hints(r, rt, hints)
        if r.start is not None or r.end is not None or r.target.strip():
            rows.append(r)
    if not any(r.start is not None or r.end is not None for r in rows):
        return None
    rows = [r for r in rows if not (r.start is None and r.end is None and catalog.resolve(r.target)[0] is None)]

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    night = datetime.strptime(night_date_str, "%Y-%m-%d")

    for r in rows:
        for c, which in ((r.start, "start"), (r.end, "end")):
            if c is not None:
                p = clock_problem(c, which)
                if p:
                    r.errors.append(p)
                    r.blocked = True
        if r.start is None and r.end is None:
            r.errors.append("No start time found for this row — please edit")
            r.blocked = True

    def place(hm: tuple[int, int], after: datetime | None) -> datetime:
        d = night + (timedelta(days=1) if hm[0] < 12 else timedelta())
        dt = datetime(d.year, d.month, d.day, hm[0], hm[1], tzinfo=tz)
        if after is not None and dt < after - timedelta(hours=6):
            dt += timedelta(days=1)
        return dt

    slots = [Slot() for _ in rows]
    prev_end: datetime | None = None
    for i, r in enumerate(rows):
        if r.blocked:
            continue
        if r.start is not None:
            s24, e24 = resolve_pair(r.start, r.end)
            sdt = place(s24, prev_end)
            slots[i].start = sdt
            if e24 is not None:
                edt = datetime(sdt.year, sdt.month, sdt.day, e24[0], e24[1], tzinfo=tz)
                if edt <= sdt:
                    edt += timedelta(days=1)
                slots[i].end = edt
            elif r.duration_min is not None:
                slots[i].end = sdt + timedelta(minutes=r.duration_min)
            prev_end = slots[i].end or sdt
        elif r.end is not None:
            e24 = resolve_pair(r.end, None)[0]
            sdt = prev_end
            if sdt is None:
                r.errors.append("End time given without a start time — please edit")
                r.blocked = True
                continue
            edt = datetime(sdt.year, sdt.month, sdt.day, e24[0], e24[1], tzinfo=tz)
            if edt <= sdt:
                edt += timedelta(days=1)
            slots[i].start = sdt
            slots[i].end = edt
            prev_end = edt

    for i, r in enumerate(rows):
        if r.blocked or slots[i].end is not None or slots[i].start is None:
            continue
        sdt = slots[i].start
        nxt = next((j for j in range(i + 1, len(rows)) if slots[j].start is not None and not rows[j].blocked), None)
        if nxt is not None and slots[nxt].start > sdt:
            slots[i].end = slots[nxt].start
            slots[i].end_derived = "End time assumed from the next row's start"
        else:
            shut = normalize_shutter(r.shutter)[2] if r.shutter else 15.0
            fr = int(r.frames) if r.frames and r.frames.isdigit() else None
            if fr:
                mins = estimate_duration_min(fr, shut)
                slots[i].end = sdt + timedelta(minutes=mins)
                slots[i].end_derived = f"End time assumed from {fr} frames × {r.shutter or '15'} s"
            else:
                slots[i].end = sdt + timedelta(minutes=60)
                slots[i].end_derived = "End time assumed: 60 min (no end, frames or next row)"

    tasks: list[dict[str, Any]] = []
    last_dso = None
    prev_end_dt: datetime | None = None
    for i, r in enumerate(rows):
        warns = list(r.errors)
        raw_target = r.target
        dso, conf = catalog.resolve(raw_target)
        cleaned = AGAIN_WORDS.sub("", raw_target).strip()
        if dso is None and not cleaned and last_dso is not None:
            dso = last_dso
        if dso is not None and cleaned and conf < 0.9:
            warns.append(f"Interpreted '{raw_target}' as {dso['friendlyName']} (fuzzy match) — please check")
        if dso is not None:
            last_dso = dso
        if dso is None:
            warns.append(f"Could not find '{raw_target}' in DSO catalog — please pick target or enter RA/Dec.")

        sdt, edt = slots[i].start, slots[i].end
        start_ep = end_ep = 0
        dur_min = 0
        date_str, start_str, end_str = night_date_str, "?", "?"
        if not r.blocked and sdt is not None and edt is not None:
            start_ep = int(sdt.timestamp())
            end_ep = int(edt.timestamp())
            start_ep -= start_ep % 60
            end_ep -= end_ep % 60
            dur_min = max(1, (end_ep - start_ep) // 60)
            date_str = sdt.strftime("%Y-%m-%d")
            start_str = sdt.strftime("%H:%M")
            end_str = edt.strftime("%H:%M")
            if slots[i].end_derived:
                warns.append(slots[i].end_derived + " (assumed)")
            if prev_end_dt is not None:
                gap = int((sdt - prev_end_dt).total_seconds() // 60)
                if gap < 0:
                    warns.append(f"Overlaps previous target by {-gap} min — DWARF 3 requires at least {TASK_GAP_MIN} min gap.")
                elif gap < TASK_GAP_MIN:
                    warns.append(f"Only {gap} min gap after previous target (DWARF 3 recommends ≥ {TASK_GAP_MIN} min).")
            prev_end_dt = edt
            warns.extend(daylight_window_warnings(lat_deg, lon_deg, tz_name, start_ep, end_ep))
        else:
            r.blocked = True
            if r.end is not None and r.end.hour is not None and r.end.invalid is None:
                e = resolve_pair(r.end, None)[0]
                end_str = "%02d:%02d" % e
            if r.start is not None and r.start.hour is not None and r.start.invalid is None:
                e = resolve_pair(r.start, None)[0]
                start_str = "%02d:%02d" % e
            if not r.errors:
                warns.append("Time could not be read for this row — please edit")

        ev = None
        if dso is not None and not r.blocked:
            ev = evaluate_target_window(dso, lat_deg, lon_deg, tz_name, start_ep, end_ep,
                                        min_alt_deg=min_alt_deg, weather=weather, mount_mode=mount_mode)
            if not ev["viable"]:
                warns.extend(ev["issues"])

        rec = recommend_settings(dso, duration_min=max(1, dur_min), mount_mode=mount_mode) if dso else None
        if r.filter:
            f_name, f_idx, f_warn = normalize_filter(r.filter)
            if f_warn:
                warns.append(f_warn)
        else:
            if rec:
                f_name, f_idx = rec["filter"], rec["filterModeIndex"]
            else:
                f_name, f_idx, _ = normalize_filter("Astro Filter")
            warns.append(f"Filter not given — assumed {f_name}")
        if r.shutter:
            s_name, s_idx, s_sec, s_warn = normalize_shutter(r.shutter)
            if s_warn:
                warns.append(s_warn)
        else:
            if rec:
                s_name, s_idx, s_sec = rec["shutter"], rec["shutterIndex"], rec["shutterSeconds"]
            else:
                s_name, s_idx, s_sec, _ = normalize_shutter("15")
            warns.append(f"Shutter not given — assumed {s_name}s")
        if r.gain:
            g_name, g_idx, g_warn = normalize_gain(r.gain)
            if g_warn:
                warns.append(g_warn)
        else:
            if rec:
                g_name, g_idx = rec["gain"], rec["gainIndex"]
            else:
                g_name, g_idx, _ = normalize_gain(60)
            warns.append(f"Gain not given — assumed {g_name}")
        if r.frames and r.frames.isdigit():
            frames = int(r.frames)
        else:
            frames = estimate_frames(max(1, dur_min), s_sec)
            warns.append(f"Frames not given — assumed {frames}")

        name = dso["friendlyName"] if dso else raw_target
        if dso and re.search(r"\bagain\b", raw_target, I):
            name = name + " (Part 2)"
        ra_h = dso["ra_hours"] if dso else None
        dec_d = dso["dec_deg"] if dso else None
        tasks.append({
            "name": name,
            "raw_target": raw_target,
            "designation": dso["designation"] if dso else "",
            "ra_hours": ra_h,
            "dec_deg": dec_d,
            "ra_hms": format_ra_hms(ra_h) if ra_h is not None else "",
            "dec_dms": format_dec_dms(dec_d) if dec_d is not None else "",
            "type": dso["type"] if dso else "",
            "date": date_str,
            "start_time": start_str,
            "end_time": end_str,
            "start_epoch": start_ep,
            "end_epoch": end_ep,
            "duration_min": dur_min,
            "filter": f_name,
            "filter_index": f_idx,
            "shutter": s_name,
            "shutter_index": s_idx,
            "gain": g_name,
            "gain_index": g_idx,
            "frames": frames,
            "mosaic": r.mosaic,
            "horizontal_scale": r.h_scale,
            "vertical_scale": r.v_scale,
            "max_alt_deg": ev["max_alt_deg"] if ev else None,
            "avg_cloud_pct": ev["avg_cloud_pct"] if ev else None,
            "verdict": ev["verdict"] if ev else "fair",
            "reasoning": rec["reasoning"] if rec else "",
            "highlights": ev["highlights"] if ev else [],
            "issues": ev["issues"] if ev else [],
            "curve": ev["curve"] if ev else [],
            "warnings": warns,
            "push_blocked": r.blocked,
        })
    if not tasks:
        return None
    blocked = sum(1 for t in tasks if t["push_blocked"])
    summary = f"Parsed {len(tasks)} scheduled target(s) from your text. Review & confirm before syncing to DWARF 3."
    if blocked:
        summary += f" {blocked} row(s) need a time fix before pushing."
    return {
        "mode": "table_schedule",
        "summary": summary,
        "tasks": tasks,
        "requested_reports": [],
        "recommendations": [],
        "warnings": [],
    }
