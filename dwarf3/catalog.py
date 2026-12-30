"""DSO Catalog loader with rich common-name aliases and fuzzy resolution."""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any

# Popular common names, nicknames, and frequent speech-to-text spellings -> canonical designation
COMMON_ALIASES: dict[str, str] = {
    "rosette": "NGC 2237",
    "rosetta": "NGC 2237",
    "rosette nebula": "NGC 2237",
    "rosetta nebula": "NGC 2237",
    "caldwell 49": "NGC 2237",
    "c49": "NGC 2237",
    "c 49": "NGC 2237",
    "christmas tree": "NGC 2264",
    "christmas tree cluster": "NGC 2264",
    "christmas tree nebula": "NGC 2264",
    "cone nebula": "NGC 2264",
    "cone": "NGC 2264",
    "fox fur": "NGC 2264",
    "andromeda": "M 31",
    "andromeda galaxy": "M 31",
    "pleiades": "M 45",
    "seven sisters": "M 45",
    "subaru": "M 45",
    "orion": "M 42",
    "orion nebula": "M 42",
    "great orion nebula": "M 42",
    "running man": "NGC 1977",
    "horsehead": "IC 434",
    "horsehead nebula": "IC 434",
    "flame nebula": "NGC 2024",
    "flame": "NGC 2024",
    "crab": "M 1",
    "crab nebula": "M 1",
    "lagoon": "M 8",
    "lagoon nebula": "M 8",
    "trifid": "M 20",
    "trifid nebula": "M 20",
    "eagle": "M 16",
    "eagle nebula": "M 16",
    "pillars of creation": "M 16",
    "omega nebula": "M 17",
    "swan nebula": "M 17",
    "triangulum": "M 33",
    "triangulum galaxy": "M 33",
    "whirlpool": "M 51",
    "whirlpool galaxy": "M 51",
    "pinwheel": "M 101",
    "pinwheel galaxy": "M 101",
    "sombrero": "M 104",
    "sombrero galaxy": "M 104",
    "bode": "M 81",
    "bodes galaxy": "M 81",
    "bode's galaxy": "M 81",
    "cigar": "M 82",
    "cigar galaxy": "M 82",
    "ring": "M 57",
    "ring nebula": "M 57",
    "dumbbell": "M 27",
    "dumbbell nebula": "M 27",
    "hercules": "M 13",
    "hercules cluster": "M 13",
    "great globular": "M 13",
    "sunflower": "M 63",
    "sunflower galaxy": "M 63",
    "black eye": "M 64",
    "black eye galaxy": "M 64",
    "owl nebula": "M 97",
    "owl": "M 97",
    "leo triplet": "M 65",
    "hamburger galaxy": "NGC 3628",
    "heart": "IC 1805",
    "heart nebula": "IC 1805",
    "soul": "IC 1848",
    "soul nebula": "IC 1848",
    "california": "NGC 1499",
    "california nebula": "NGC 1499",
    "north america": "NGC 7000",
    "north america nebula": "NGC 7000",
    "north american nebula": "NGC 7000",
    "pelican": "IC 5070",
    "pelican nebula": "IC 5070",
    "veil": "NGC 6992",
    "eastern veil": "NGC 6992",
    "western veil": "NGC 6960",
    "witch's broom": "NGC 6960",
    "witches broom": "NGC 6960",
    "pacman": "NGC 281",
    "pacman nebula": "NGC 281",
    "bubble": "NGC 7635",
    "bubble nebula": "NGC 7635",
    "wizard": "NGC 7380",
    "wizard nebula": "NGC 7380",
    "elephant trunk": "IC 1396",
    "elephant's trunk": "IC 1396",
    "carina": "NGC 3372",
    "eta carinae": "NGC 3372",
    "carina nebula": "NGC 3372",
    "tarantula": "NGC 2070",
    "tarantula nebula": "NGC 2070",
    "omega centauri": "NGC 5139",
    "sculptor": "NGC 253",
    "sculptor galaxy": "NGC 253",
    "helix": "NGC 7293",
    "helix nebula": "NGC 7293",
    "flaming star": "IC 405",
    "flaming star nebula": "IC 405",
    "tadpole": "IC 410",
    "tadpole nebula": "IC 410",
    "jellyfish": "IC 443",
    "jellyfish nebula": "IC 443",
    "monkey head": "NGC 2174",
    "monkey head nebula": "NGC 2174",
    "thor's helmet": "NGC 2359",
    "thors helmet": "NGC 2359",
    "seagull": "IC 2177",
    "seagull nebula": "IC 2177",
    "witch head": "IC 2118",
    "double cluster": "NGC 869",
    "beehive": "M 44",
    "beehive cluster": "M 44",
    "centaurus a": "NGC 5128",
    "iris": "NGC 7023",
    "iris nebula": "NGC 7023",
    "cocoon": "IC 5146",
    "cocoon nebula": "IC 5146",
    "crescent": "NGC 6888",
    "crescent nebula": "NGC 6888",
    "tulip": "SH2-101",
    "cave nebula": "C 9",
    "shark nebula": "LDN 1235",
    "ngc 2244": "NGC 2237",
}

# Fallback built-in entries if a popular object is absent or named differently in dso_catalog.json
EXTRA_OBJECTS: list[dict[str, Any]] = [
    {
        "designation": "NGC 2237",
        "displayName": "NGC 2237 - Rosette Nebula",
        "alternateNames": "Rosette Nebula, Rosetta, C 49, Caldwell 49, NGC 2244",
        "ra": "6h 31m 55s",
        "dec": "+04° 56' 34\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Monoceros",
        "magnitude": 6.0,
        "size": "80'x60'",
        "showcase": True,
    },
    {
        "designation": "NGC 2264",
        "displayName": "NGC 2264 - Christmas Tree & Cone Nebula",
        "alternateNames": "Christmas Tree Cluster, Cone Nebula, Fox Fur Nebula",
        "ra": "6h 40m 58s",
        "dec": "+09° 53' 44\"",
        "type": "HII Emission Nebula & Cluster",
        "typeCategory": "nebulae",
        "constellation": "Monoceros",
        "magnitude": 3.9,
        "size": "40'x20'",
        "showcase": True,
    },
    {
        "designation": "IC 434",
        "displayName": "IC 434 - Horsehead Nebula",
        "alternateNames": "Horsehead Nebula, Barnard 33",
        "ra": "5h 40m 59s",
        "dec": "-02° 27' 30\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Orion",
        "magnitude": 7.3,
        "size": "60'x10'",
        "showcase": True,
    },
    {
        "designation": "NGC 2024",
        "displayName": "NGC 2024 - Flame Nebula",
        "alternateNames": "Flame Nebula",
        "ra": "5h 41m 43s",
        "dec": "-01° 50' 30\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Orion",
        "magnitude": 7.2,
        "size": "30'x30'",
        "showcase": True,
    },
    {
        "designation": "IC 2177",
        "displayName": "IC 2177 - Seagull Nebula",
        "alternateNames": "Seagull Nebula",
        "ra": "7h 04m 25s",
        "dec": "-10° 27' 18\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Monoceros",
        "magnitude": 7.0,
        "size": "120'x40'",
        "showcase": True,
    },
    {
        "designation": "NGC 2359",
        "displayName": "NGC 2359 - Thor's Helmet",
        "alternateNames": "Thor's Helmet, Duck Nebula",
        "ra": "7h 18m 30s",
        "dec": "-13° 13' 48\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Canis Major",
        "magnitude": 11.4,
        "size": "10'x8'",
        "showcase": True,
    },
    {
        "designation": "NGC 2174",
        "displayName": "NGC 2174 - Monkey Head Nebula",
        "alternateNames": "Monkey Head Nebula, NGC 2175",
        "ra": "6h 09m 40s",
        "dec": "+20° 30' 00\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Orion",
        "magnitude": 6.8,
        "size": "40'x30'",
        "showcase": True,
    },
    {
        "designation": "IC 443",
        "displayName": "IC 443 - Jellyfish Nebula",
        "alternateNames": "Jellyfish Nebula",
        "ra": "6h 16m 58s",
        "dec": "+22° 34' 00\"",
        "type": "Supernova Remnant",
        "typeCategory": "nebulae",
        "constellation": "Gemini",
        "magnitude": 12.0,
        "size": "50'x40'",
        "showcase": True,
    },
    {
        "designation": "IC 405",
        "displayName": "IC 405 - Flaming Star Nebula",
        "alternateNames": "Flaming Star Nebula, C 31",
        "ra": "5h 16m 12s",
        "dec": "+34° 16' 00\"",
        "type": "HII Emission Nebula",
        "typeCategory": "nebulae",
        "constellation": "Auriga",
        "magnitude": 6.0,
        "size": "37'x19'",
        "showcase": True,
    },
]

# Top DWARF 3 showcase designations used to prioritize Tonight's Auto-Plan
SHOWCASE_DESIGNATIONS: set[str] = {
    "M 31", "M 33", "M 42", "M 45", "M 1", "M 8", "M 13", "M 16", "M 17", "M 20",
    "M 27", "M 44", "M 51", "M 57", "M 63", "M 64", "M 65", "M 81", "M 82", "M 97",
    "M 101", "M 104", "NGC 2237", "NGC 2264", "IC 434", "NGC 2024", "NGC 1499",
    "IC 1805", "IC 1848", "NGC 7000", "IC 5070", "NGC 6992", "NGC 6960", "NGC 281",
    "NGC 7635", "NGC 7380", "IC 1396", "NGC 3372", "NGC 253", "NGC 7293", "NGC 2174",
    "IC 443", "IC 405", "IC 2177", "NGC 2359", "NGC 869", "NGC 5128", "NGC 5139",
    "NGC 6888", "NGC 7023",
}


def parse_ra_hours(ra_str: str | float | int) -> float | None:
    """Parse RA in '6h 31m 55s', '06:31:55', or decimal hours to float [0, 24)."""
    if isinstance(ra_str, (int, float)):
        val = float(ra_str)
        return val % 24.0
    s = str(ra_str or "").strip()
    if not s:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[h:]\s*(\d+(?:\.\d+)?)?\s*[m:]?\s*(\d+(?:\.\d+)?)?\s*s?\s*$", s, re.I)
    if m:
        h = float(m.group(1))
        mi = float(m.group(2) or 0)
        sec = float(m.group(3) or 0)
        return (h + mi / 60.0 + sec / 3600.0) % 24.0
    try:
        return float(s) % 24.0
    except ValueError:
        return None


def parse_dec_deg(dec_str: str | float | int) -> float | None:
    """Parse Dec in '+04° 56\' 34\"', '-05:23:28', or decimal degrees to float [-90, +90]."""
    if isinstance(dec_str, (int, float)):
        return max(-90.0, min(90.0, float(dec_str)))
    s = str(dec_str or "").strip()
    if not s:
        return None
    s_clean = s.replace("−", "-").replace("–", "-")
    m = re.match(
        r"^\s*([+-]?)\s*(\d+(?:\.\d+)?)\s*[°d:]\s*(\d+(?:\.\d+)?)?\s*['′m:]?\s*(\d+(?:\.\d+)?)?\s*[\"″s]?\s*$",
        s_clean,
        re.I,
    )
    if m:
        sign = -1.0 if m.group(1) == "-" else 1.0
        d = float(m.group(2))
        mi = float(m.group(3) or 0)
        sec = float(m.group(4) or 0)
        return max(-90.0, min(90.0, sign * (d + mi / 60.0 + sec / 3600.0)))
    try:
        return max(-90.0, min(90.0, float(s_clean)))
    except ValueError:
        return None


def format_ra_hms(ra_hours: float) -> str:
    ra_hours = ra_hours % 24.0
    h = int(ra_hours)
    rem = (ra_hours - h) * 60.0
    m = int(rem)
    s = (rem - m) * 60.0
    return f"{h:02d}h {m:02d}m {s:04.1f}s"


def format_dec_dms(dec_deg: float) -> str:
    sign = "+" if dec_deg >= 0 else "-"
    val = abs(dec_deg)
    d = int(val)
    rem = (val - d) * 60.0
    m = int(rem)
    s = (rem - m) * 60.0
    return f"{sign}{d:02d}° {m:02d}′ {s:02.0f}″"


def _parse_size_arcmin(size_str: str | None) -> float:
    if not size_str:
        return 0.0
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(size_str))]
    return max(nums) if nums else 0.0


def _norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def _canonical_designation(raw: str) -> str | None:
    """Normalize 'M31', 'm 31', 'ngc2264', 'IC434', 'C49', 'Sh2-101' -> 'M 31', 'NGC 2264'."""
    m = re.match(r"^\s*(M|NGC|IC|C|B|SH2|LDN|LBN|PGC|UGC|ARP)\s*[- ]?\s*(\d+[A-Z]?)\s*$", raw.strip(), re.I)
    if not m:
        return None
    cat = m.group(1).upper()
    num = m.group(2).lstrip("0") or "0"
    if cat == "SH2":
        return f"SH2-{num}"
    return f"{cat} {num}"


class DSOCatalog:
    def __init__(self, catalog_path: Path | None = None):
        if catalog_path is None:
            catalog_path = Path(__file__).resolve().parent.parent / "data" / "dso_catalog.json"
        self.catalog_path = catalog_path
        self.entries: list[dict[str, Any]] = []
        self._by_desig: dict[str, dict[str, Any]] = {}
        self._by_norm_desig: dict[str, dict[str, Any]] = {}
        self._load()

    def _enrich(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        ra_h = parse_ra_hours(raw.get("ra"))
        dec_d = parse_dec_deg(raw.get("dec"))
        if ra_h is None or dec_d is None:
            return None
        desig_raw = (raw.get("designation") or "").strip()
        canon = _canonical_designation(desig_raw) or desig_raw.upper()
        alt = str(raw.get("alternateNames") or "").strip()
        display = str(raw.get("displayName") or canon).strip()
        # Friendly short name e.g. "Rosette Nebula (NGC 2237)" or "Andromeda Galaxy (M31)"
        primary_common = alt.split(",")[0].strip() if alt else ""
        if primary_common and primary_common.lower() not in canon.lower():
            friendly = f"{primary_common} ({canon.replace(' ', '') if canon.startswith('M ') else canon})"
        else:
            friendly = display

        return {
            "designation": canon,
            "displayName": display,
            "friendlyName": friendly,
            "alternateNames": alt,
            "ra_hours": round(ra_h, 6),
            "dec_deg": round(dec_d, 6),
            "ra_hms": format_ra_hms(ra_h),
            "dec_dms": format_dec_dms(dec_d),
            "type": str(raw.get("type") or ""),
            "typeCategory": str(raw.get("typeCategory") or ""),
            "constellation": str(raw.get("constellation") or ""),
            "magnitude": raw.get("magnitude"),
            "size": str(raw.get("size") or ""),
            "size_max_arcmin": _parse_size_arcmin(raw.get("size")),
            "showcase": bool(raw.get("showcase")) or canon in SHOWCASE_DESIGNATIONS,
        }

    def _load(self) -> None:
        raw_list: list[dict[str, Any]] = []
        if self.catalog_path.exists():
            try:
                raw_list = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            except Exception:
                raw_list = []

        # Load main catalog first
        for item in raw_list:
            e = self._enrich(item)
            if e and e["designation"] not in self._by_desig:
                self._by_desig[e["designation"]] = e
                self._by_norm_desig[_norm_key(e["designation"])] = e
                self.entries.append(e)

        # Merge curated extras (and ensure showcase/aliases/friendlyName are enriched)
        for item in EXTRA_OBJECTS:
            e = self._enrich(item)
            if not e:
                continue
            existing = self._by_desig.get(e["designation"])
            if existing:
                # Merge alternate names & showcase flag & cleaner friendly name
                if e["alternateNames"] and e["alternateNames"].lower() not in existing["alternateNames"].lower():
                    existing["alternateNames"] = (
                        f"{existing['alternateNames']}, {e['alternateNames']}".strip(", ")
                    )
                existing["friendlyName"] = e["friendlyName"]
                existing["showcase"] = True
            else:
                self._by_desig[e["designation"]] = e
                self._by_norm_desig[_norm_key(e["designation"])] = e
                self.entries.append(e)

    def get_by_designation(self, desig: str) -> dict[str, Any] | None:
        canon = _canonical_designation(desig)
        if canon and canon in self._by_desig:
            return self._by_desig[canon]
        return self._by_norm_desig.get(_norm_key(desig))

    def resolve(self, query: str) -> tuple[dict[str, Any] | None, float]:
        """Resolve a target name/designation/typo to (dso_dict, confidence 0..1)."""
        q_raw = (query or "").strip()
        if not q_raw:
            return None, 0.0

        # 1. Strip filler suffixes like "again", "part 2", "session 2", "nebula" fallback later
        q_clean = re.sub(
            r"\b(again|part\s*\d+|session\s*\d+|round\s*\d+|cont\.?|continued|redux)\b",
            "",
            q_raw,
            flags=re.I,
        ).strip(" -–—,;")

        # 2. Extract parenthetical designation like "Andromeda (M31)" or "Christmas Tree (NGC 2264)"
        paren_matches = re.findall(r"\(([^)]+)\)", q_clean)
        for pm in paren_matches:
            hit = self.get_by_designation(pm)
            if hit:
                return hit, 1.0

        # 3. Direct designation anywhere in string (e.g. "M31", "NGC 2264", "IC 434")
        desig_hits = re.findall(r"\b(M|NGC|IC|C|SH2)\s*[- ]?\s*(\d+[A-Z]?)\b", q_clean, re.I)
        for cat, num in desig_hits:
            hit = self.get_by_designation(f"{cat} {num}")
            if hit:
                return hit, 1.0

        # 4. Exact alias match (with and without parentheticals)
        q_noparen = re.sub(r"\([^)]*\)", "", q_clean).strip().lower()
        for candidate in (q_noparen, q_clean.lower()):
            if candidate in COMMON_ALIASES:
                hit = self.get_by_designation(COMMON_ALIASES[candidate])
                if hit:
                    return hit, 0.99
            # Also try removing trailing "nebula"/"galaxy"/"cluster"
            stripped = re.sub(r"\b(the|nebula|galaxy|cluster|star|object)\b", "", candidate).strip()
            if stripped in COMMON_ALIASES:
                hit = self.get_by_designation(COMMON_ALIASES[stripped])
                if hit:
                    return hit, 0.97

        # 5. Substring match on common aliases (longest alias wins)
        best_alias_len = 0
        best_alias_hit = None
        for alias, target_desig in COMMON_ALIASES.items():
            if len(alias) >= 4 and re.search(rf"\b{re.escape(alias)}\b", q_noparen):
                if len(alias) > best_alias_len:
                    hit = self.get_by_designation(target_desig)
                    if hit:
                        best_alias_len = len(alias)
                        best_alias_hit = hit
        if best_alias_hit:
            return best_alias_hit, 0.95

        # 6. Substring match against catalog displayName & alternateNames
        q_low = q_noparen
        if len(q_low) >= 3:
            substring_hits: list[tuple[int, dict[str, Any]]] = []
            for e in self.entries:
                alt_l = e["alternateNames"].lower()
                disp_l = e["displayName"].lower()
                if q_low in alt_l or q_low in disp_l:
                    score = (2 if e["showcase"] else 1) * 100 - len(disp_l)
                    substring_hits.append((score, e))
            if substring_hits:
                substring_hits.sort(key=lambda x: x[0], reverse=True)
                return substring_hits[0][1], 0.90

        # 7. Fuzzy match against aliases + catalog common names (catches typos like "Rosetta", "Andromda", "Pliedes")
        best_score = 0.0
        best_entry = None
        q_stripped = re.sub(r"\b(the|nebula|galaxy|cluster)\b", "", q_low).strip() or q_low
        for alias, target_desig in COMMON_ALIASES.items():
            ratio = difflib.SequenceMatcher(None, q_stripped, alias).ratio()
            if ratio > best_score:
                hit = self.get_by_designation(target_desig)
                if hit:
                    best_score = ratio
                    best_entry = hit

        for e in self.entries:
            for name in [n.strip().lower() for n in e["alternateNames"].split(",") if n.strip()]:
                ratio = difflib.SequenceMatcher(None, q_stripped, name).ratio()
                if ratio > best_score:
                    best_score = ratio
                    best_entry = e

        if best_entry and best_score >= 0.72:
            return best_entry, min(0.89, round(best_score, 2))

        return None, 0.0

    def search(self, query: str, limit: int = 15) -> list[dict[str, Any]]:
        """Autocomplete search across designations, common names, and aliases."""
        q = (query or "").strip().lower()
        if not q:
            return [e for e in self.entries if e["showcase"]][:limit]

        scored: list[tuple[float, dict[str, Any]]] = []
        seen: set[str] = set()

        # Check direct resolve first
        top, conf = self.resolve(query)
        if top and conf >= 0.75:
            scored.append((1000.0 + conf * 100, top))
            seen.add(top["designation"])

        for e in self.entries:
            if e["designation"] in seen:
                continue
            hay = f"{e['designation']} {e['displayName']} {e['alternateNames']} {e['constellation']} {e['type']}".lower()
            if q in hay:
                s = 50.0 + (20.0 if e["showcase"] else 0.0)
                if e["designation"].lower().startswith(q) or e["alternateNames"].lower().startswith(q):
                    s += 40.0
                scored.append((s, e))
                seen.add(e["designation"])

        scored.sort(key=lambda x: x[0], reverse=True)
        return [e for _, e in scored[:limit]]


_singleton: DSOCatalog | None = None


def get_catalog() -> DSOCatalog:
    global _singleton
    if _singleton is None:
        _singleton = DSOCatalog()
    return _singleton
