#!/usr/bin/env python3
"""Fetch today's schedules from ClickTheCity and rebuild index.html."""
import concurrent.futures
import datetime
import html
import html.parser
import json
import pathlib
import re
import threading
import urllib.parse
import urllib.request
import zoneinfo

CITIES = (
    ("metro-manila", "Metro Manila"),
    ("iloilo", "Iloilo"),
)
DEFAULT_CITY = "metro-manila"
CITY_KEYS = {k for k, _ in CITIES}

THEATERS = [
    {
        "ctc_slug": "robinsons-galleria-ortigas",
        "fallback_name": "Robinsons Galleria Ortigas",
        "fallback_address": "EDSA cor. Ortigas Ave.",
        "fallback": {"provider": "robinsons", "branch_key": 1},
        "city": "metro-manila",
    },
    {
        "ctc_slug": "power-plant-mall",
        "fallback_name": "Power Plant",  # matches ClickTheCity's own name, NOT slug.title() ("Power Plant Mall")
        "fallback_address": "Rockwell Drive cor. Estrella St.",
        "fallback": {
            "provider": "vista",
            "label": "Power Plant Cinema",
            "url": "https://tickets.powerplantcinema.com/Browsing/Cinemas/Details/0001",
        },
        "city": "metro-manila",
    },
    {
        "ctc_slug": "ortigas-cinemas-estancia",
        "fallback_name": "Ortigas Cinemas Estancia",
        "fallback_address": "Meralco Ave., Capitol Commons, Ortigas Center",
        "fallback": {
            "provider": "vista",
            "label": "Ortigas Cinemas",
            "url": "https://www.ortigascinemas.com/Browsing/Cinemas/Details/0000000001",
        },
        "city": "metro-manila",
    },
    {
        "ctc_slug": "robinsons-place-manila",
        "fallback_name": "Robinsons Place Manila",
        "fallback_address": "Pedro Gil cor. Adriatico Sts., Ermita",
        "fallback": {"provider": "robinsons", "branch_key": 2},
        "city": "metro-manila",
    },
    {
        "ctc_slug": "sm-megamall",
        "fallback_name": "SM MegaMall",  # matches ClickTheCity's own name
        "display_name": "SM Megamall",  # override CTC's "SM MegaMall" casing
        "city": "metro-manila",
    },
    {
        "ctc_slug": "sm-city-north-edsa",
        "fallback_name": "SM City North EDSA",  # matches ClickTheCity's own name
        "display_name": "SM North EDSA",  # drop "City" for a shorter label
        "city": "metro-manila",
    },
    {
        "ctc_slug": "the-podium",
        "fallback_name": "The Podium",  # matches ClickTheCity's own name
        "city": "metro-manila",
    },
    {
        "ctc_slug": "greenbelt-3",
        "fallback_name": "Greenbelt 3",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "glorietta-4",
        "fallback_name": "Glorietta 4",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "trinoma-mall",
        "fallback_name": "TriNoma Mall",
        "display_name": "Trinoma",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "up-town-center",
        "fallback_name": "Ayala U.P. Town Center",
        "display_name": "UP Town Center",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "gateway-mall",
        "fallback_name": "Gateway Mall",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "shangri-la-plaza",
        "fallback_name": "Shangri-La Plaza",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "uptown-place-mall",
        "fallback_name": "Uptown Mall",
        "fallback_address": "3rd Level, Uptown Mall, 9th Ave. corner 36th St., Uptown Bonifacio, The Fort",
        "fallback": {"provider": "megaworld", "branch_key": 2},
        "city": "metro-manila",
    },
    {
        "ctc_slug": "opus-mall",
        "fallback_name": "Opus Mall",
        "fallback_address": "Bridgetowne Blvd. corner C5 Road, Bridgetowne Destination Estate, Brgy. Ugong Norte",
        "fallback": {"provider": "robinsons", "branch_key": 42},
        "city": "metro-manila",
    },
    {
        "ctc_slug": "eastwood-mall",
        "fallback_name": "Eastwood Mall",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "sm-mall-of-asia",
        "fallback_name": "SM Mall of Asia",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "sm-city-iloilo",
        "fallback_name": "SM City Iloilo",
        "city": "iloilo",
    },
    {
        "ctc_slug": "robinsons-place-iloilo",
        "fallback_name": "Robinsons Place Iloilo",
        "fallback_address": "Ledesma St.",
        "fallback": {"provider": "robinsons", "branch_key": 14},
        "city": "iloilo",
    },
    {
        "ctc_slug": "robinsons-place-jaro",
        "fallback_name": "Robinsons Place Jaro",
        "fallback_address": "E. Lopez St, Brgy. San Vicente",
        "fallback": {"provider": "robinsons", "branch_key": 29},
        "city": "iloilo",
    },
    {
        "ctc_slug": "festive-walk-iloilo",
        "fallback_name": "Festive Walk Iloilo",
        "fallback_address": "Megaworld Boulevard, Iloilo Business Park, Mandurriao",
        "fallback": {"provider": "megaworld", "branch_key": 7},
        "city": "iloilo",
    },
]

CTC_API_URL = "https://www.clickthecity.com/api/movies/theater/{slug}?date={date}"
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MANILA = zoneinfo.ZoneInfo("Asia/Manila")

def normalize_title(title: str) -> str:
    t = re.sub(r"['\u2019]", "", title.lower())
    t = re.sub(r"[^\w\s]|_", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def natural_sort_key(s: str) -> list:
    """Case-insensitive, numeric-aware sort key so 'Cinema 2' sorts before
    'Cinema 10' instead of after it (plain string sort would put '10' first)."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


IMDB_SUGGESTION_URL = "https://v3.sg.media-imdb.com/suggestion/{first_char}/{query}.json"
FETCH_WORKERS = 8
_imdb_cache: dict[tuple[str, int], tuple[str, bool] | None] = {}
_imdb_cache_lock = threading.Lock()


def _resolve_year_hint(year_hint: int | None) -> int:
    return year_hint if year_hint is not None else datetime.datetime.now(MANILA).year


def _fetch_imdb_id(title: str, year_hint: int | None = None) -> tuple[str, bool] | None:
    """Returns (tt_id, is_ambiguous). A remake/re-release (e.g. "Moana" 2026)
    will exact-title-collide with the decades-old original on IMDb, but that's
    not real ambiguity — only one candidate is recent enough to be the one
    actually in cinemas now. Genuine ambiguity is 2+ RECENT exact-title
    matches (e.g. two different 2025/2026 films both called "The Furious"),
    where we can't tell which one this listing means from the title alone."""
    target = normalize_title(title)
    if not target:
        return None
    query = target.replace(" ", "_")
    url = IMDB_SUGGESTION_URL.format(
        first_char=urllib.parse.quote(query[0], safe=""),
        query=urllib.parse.quote(query, safe="_"),
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
    except Exception as e:
        print(f"WARN: IMDb lookup failed for {title!r}: {e}")
        return None
    exact_matches = [
        item for item in data.get("d", [])
        if item.get("qid") == "movie" and normalize_title(item.get("l", "")) == target
    ]
    if not exact_matches:
        return None
    resolved_year = _resolve_year_hint(year_hint)
    recent = [m for m in exact_matches if isinstance(m.get("y"), int) and m["y"] >= resolved_year - 1]
    if len(recent) == 1:
        return recent[0]["id"], False
    return exact_matches[0]["id"], True


def imdb_lookup(title: str, year_hint: int | None = None) -> tuple[str, bool] | None:
    resolved_year = _resolve_year_hint(year_hint)
    key = (normalize_title(title), resolved_year)
    with _imdb_cache_lock:
        if key in _imdb_cache:
            return _imdb_cache[key]
    result = _fetch_imdb_id(title, year_hint=resolved_year)
    with _imdb_cache_lock:
        _imdb_cache[key] = result
    return result


def imdb_link_html(imdb: tuple | None) -> str:
    if imdb is None:
        return ""
    tt_id, ambiguous = imdb
    if ambiguous:
        cls, tip = "imdb-link imdb-ambiguous", "Best guess — multiple IMDb entries share this title"
    else:
        cls, tip = "imdb-link", "View on IMDb"
    return (
        f' <a class="{cls}" href="https://www.imdb.com/title/{html.escape(tt_id)}/" '
        f'target="_blank" rel="noopener" title="{html.escape(tip)}">IMDb</a>'
    )


# --- ClickTheCity ---------------------------------------------

def fetch_ctc(slug: str, date: str) -> dict | None:
    url = CTC_API_URL.format(slug=slug, date=date)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except Exception as e:
        print(f"WARN: ClickTheCity fetch failed for {slug}: {e}")
        return None
    if not isinstance(data, dict) or not data.get("status"):
        print(f"WARN: ClickTheCity returned status=false for {slug}")
        return None
    return data


def _is_valid_ctc_payload(data: object) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("now_showing"), list)
        and isinstance(data.get("schedules"), list)
    )


def _has_usable_showtimes(index: dict | None) -> bool:
    if not isinstance(index, dict):
        return False
    for entry in index.values():
        if not isinstance(entry, dict):
            continue
        for _, showtimes in entry.get("cinema_rows") or []:
            if isinstance(showtimes, (list, tuple)) and any(
                isinstance(st, str) and st.strip() for st in showtimes
            ):
                return True
    return False


def _resolve_theater_meta(theater: dict, ctc_data: dict | None) -> tuple[str, str]:
    meta = ctc_data.get("theater") if isinstance(ctc_data, dict) else None
    if not isinstance(meta, dict):
        meta = {}
    ctc_name = meta.get("name").strip() if isinstance(meta.get("name"), str) else ""
    ctc_address = meta.get("address").strip() if isinstance(meta.get("address"), str) else ""
    name = theater.get("display_name") or ctc_name or theater["fallback_name"]
    address = ctc_address or theater.get("fallback_address", "")
    return name, address


def ctc_index(data: dict, date: str) -> dict:
    """movieId -> {raw_title, rating, runtime, cinema_rows}"""
    if not isinstance(data, dict):
        return {}
    now_showing = data.get("now_showing")
    schedules = data.get("schedules")
    if not isinstance(schedules, list):
        return {}
    movies = {}
    if isinstance(now_showing, list):
        for m in now_showing:
            if not isinstance(m, dict):
                continue
            movie_id = m.get("movieId")
            if movie_id is None:
                continue
            try:
                hash(movie_id)
            except TypeError:
                continue
            movies[movie_id] = m
    index = {}
    for s in schedules:
        if not isinstance(s, dict) or s.get("date") != date:
            continue
        movie_id = s.get("movieId")
        if movie_id is None:
            continue
        try:
            hash(movie_id)
        except TypeError:
            continue
        movie = movies.get(movie_id, {})
        raw_title = movie.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raw_title = f"Movie #{movie_id}"
        entry = index.setdefault(movie_id, {
            "raw_title": raw_title,
            "rating": movie.get("mtrcb_rating", ""),
            "runtime": movie.get("running_time", ""),
            "cinema_rows": [],
        })
        raw_cinema = s.get("theaterName")
        cinema = (raw_cinema.lstrip("- ").strip() if isinstance(raw_cinema, str) else "") or "Cinema"
        entry["cinema_rows"].append((cinema, s.get("showtimes")))
    return index


# --- Direct operator fallbacks (used only when ClickTheCity fails/empty) ---

MEGAWORLD_SCHEDULE_URL = "https://www.megaworldcinemas.com/GetMovieSchedule.aspx"
ROBINSONS_BASE_URL = "https://robinsonsmovieworld.com/"
DOTNET_DATE_RE = re.compile(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/")
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _parse_dotnet_ms(value: str | None) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    m = DOTNET_DATE_RE.search(value)
    if not m:
        return None
    ms = int(m.group(1))
    try:
        return datetime.datetime.fromtimestamp(ms / 1000, tz=datetime.timezone.utc).astimezone(MANILA)
    except (OverflowError, OSError, ValueError):
        return None


def _format_showtime(dt: datetime.datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _format_runtime(minutes: int | float | None) -> str:
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        return ""
    total = int(round(minutes))
    hours, mins = divmod(total, 60)
    if hours == 0:
        return f"{mins} min"
    hr_label = "hr" if hours == 1 else "hrs"
    if mins == 0:
        return f"{hours} {hr_label}"
    return f"{hours} {hr_label} {mins:02d} min"


def _sorted_unique_times(datetimes: list[datetime.datetime]) -> list[str]:
    seen = set()
    out = []
    for dt in sorted(datetimes):
        label = _format_showtime(dt)
        if label not in seen:
            seen.add(label)
            out.append(label)
    return out


def fetch_megaworld_all() -> list | None:
    req = urllib.request.Request(
        MEGAWORLD_SCHEDULE_URL,
        data=b"",
        headers={
            "User-Agent": BROWSER_UA,
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Requested-With": "XMLHttpRequest",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except Exception as e:
        print(f"WARN: Megaworld Cinemas fetch failed: {e}")
        return None
    return data if isinstance(data, list) else None


def megaworld_index(data: list, branch_key: int, date: str) -> dict:
    index = {}
    for idx, movie in enumerate(data):
        if not isinstance(movie, dict):
            continue
        raw_title = movie.get("MovieName").strip() if isinstance(movie.get("MovieName"), str) else ""
        if not raw_title:
            continue
        rating = movie.get("MtrcbRating") if isinstance(movie.get("MtrcbRating"), str) else ""
        cinema_times: dict[str, list[datetime.datetime]] = {}
        duration_mins: int | None = None
        branch_list = movie.get("BranchList")
        if not isinstance(branch_list, list):
            continue
        for branch in branch_list:
            if not isinstance(branch, dict) or branch.get("BranchKey") != branch_key:
                continue
            cinema_list = branch.get("CinemaList")
            if not isinstance(cinema_list, list):
                continue
            for cinema in cinema_list:
                if not isinstance(cinema, dict):
                    continue
                cinema_name = (
                    cinema.get("Cinema").strip() if isinstance(cinema.get("Cinema"), str) else ""
                ) or "Cinema"
                schedule_list = cinema.get("ScheduleList")
                if not isinstance(schedule_list, list):
                    continue
                for sched in schedule_list:
                    if not isinstance(sched, dict):
                        continue
                    start_dt = _parse_dotnet_ms(sched.get("StartTime"))
                    if start_dt is None or start_dt.strftime("%Y-%m-%d") != date:
                        continue
                    cinema_times.setdefault(cinema_name, []).append(start_dt)
                    if duration_mins is None:
                        end_dt = _parse_dotnet_ms(sched.get("EndTime"))
                        if end_dt is not None and end_dt > start_dt:
                            duration_mins = int((end_dt - start_dt).total_seconds() // 60)
        if not cinema_times:
            continue
        index[f"mw-{idx}"] = {
            "raw_title": raw_title,
            "rating": rating,
            "runtime": _format_runtime(duration_mins),
            "cinema_rows": [
                (cinema_name, _sorted_unique_times(times))
                for cinema_name, times in cinema_times.items()
            ],
        }
    return index


def _robinsons_post_json(path: str):
    url = ROBINSONS_BASE_URL + path.lstrip("/")
    req = urllib.request.Request(
        url,
        data=b"",
        headers={
            "User-Agent": BROWSER_UA,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", "replace")
        parsed = json.loads(raw)
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        return parsed
    except Exception as e:
        print(f"WARN: Robinsons Movieworld request failed ({path}): {e}")
        return None


def fetch_robinsons(branch_key: int, date: str) -> dict | None:
    movies = _robinsons_post_json(f"webservice/getmovieswithdetailsbybranch?branchKey={branch_key}")
    if not isinstance(movies, list):
        return None
    index = {}
    for idx, movie in enumerate(movies):
        if not isinstance(movie, dict):
            continue
        raw_title = movie.get("Movie_Name").strip() if isinstance(movie.get("Movie_Name"), str) else ""
        if not raw_title:
            continue
        details = _robinsons_post_json(
            f"webservice/GetScreeningDetailsList?branchKey={branch_key}&movieName={urllib.parse.quote(raw_title)}"
        )
        items = details.get("Data") if isinstance(details, dict) else None
        if not isinstance(items, list):
            continue
        movie_codes = []
        for item in items:
            if not isinstance(item, dict):
                continue
            s_dt = _parse_dotnet_ms(item.get("ScreeningDate"))
            code = item.get("MovieCode").strip() if isinstance(item.get("MovieCode"), str) else ""
            if s_dt is not None and s_dt.strftime("%Y-%m-%d") == date and code and code not in movie_codes:
                movie_codes.append(code)
        if not movie_codes:
            continue
        cinema_times: dict[str, list[datetime.datetime]] = {}
        for code in movie_codes:
            scheds = _robinsons_post_json(
                f"webservice/getschedulesbybranchandmovie?movieDate={urllib.parse.quote(date)}"
                f"&branchId={branch_key}&movieCode={urllib.parse.quote(code)}"
            )
            if not isinstance(scheds, list):
                continue
            for sched in scheds:
                if not isinstance(sched, dict):
                    continue
                start_dt = _parse_dotnet_ms(sched.get("Start_Time"))
                if start_dt is None or start_dt.strftime("%Y-%m-%d") != date:
                    continue
                cinema_name = (
                    sched.get("Cinema_Name").strip() if isinstance(sched.get("Cinema_Name"), str) else ""
                ) or "Cinema"
                cinema_times.setdefault(cinema_name, []).append(start_dt)
        if not cinema_times:
            continue
        rating = movie.get("Mtrcb_Rating") if isinstance(movie.get("Mtrcb_Rating"), str) else ""
        runtime = _format_runtime(movie.get("RunningTime"))
        index[f"rmw-{idx}"] = {
            "raw_title": raw_title,
            "rating": rating,
            "runtime": runtime,
            "cinema_rows": [
                (cinema_name, _sorted_unique_times(times))
                for cinema_name, times in cinema_times.items()
            ],
        }
    return index or None


class _VistaCinemaParser(html.parser.HTMLParser):
    """Parse Vista WebTicketing /Browsing/Cinemas/Details/<id> HTML."""

    def __init__(self, target_date: str):
        super().__init__()
        self.target_date = target_date
        self.films: list[dict] = []
        self._film: dict | None = None
        self._film_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._in_session_anchor = False
        self._session_attrs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag == "div":
            if self._film is not None:
                self._film_depth += 1
            elif "film-item" in classes:
                self._film = {"title": "", "rating": "", "sessions": []}
                self._film_depth = 1
                return

        if self._film is None:
            return

        if tag == "img":
            src = attr_map.get("src") or ""
            if "rating-image" in classes and "RatingIconGraphic/" in src:
                rating_part = src.split("RatingIconGraphic/", 1)[1].split("?", 1)[0]
                self._film["rating"] = urllib.parse.unquote(rating_part).strip()
            elif self._in_session_anchor and "AttributeIconGraphic/" in src:
                alt = (attr_map.get("alt") or "").strip()
                if alt:
                    self._session_attrs.append(alt)
        elif tag == "h3" and "film-title" in classes:
            self._in_title = True
            self._title_parts = []
        elif tag == "a" and "session-time" in classes:
            self._in_session_anchor = True
            self._session_attrs = []
        elif tag == "time" and self._in_session_anchor:
            dt_str = (attr_map.get("datetime") or "").strip()
            if dt_str.startswith(self.target_date + "T"):
                try:
                    dt = datetime.datetime.fromisoformat(dt_str[:19]).replace(tzinfo=MANILA)
                except ValueError:
                    return
                labels = [a for a in self._session_attrs if a.lower() != "blockbuster"]
                screen = " / ".join(dict.fromkeys(labels)) if labels else (self._session_attrs[0] if self._session_attrs else "Regular")
                self._film["sessions"].append((screen, dt))

    def handle_data(self, data: str):
        if self._in_title:
            self._title_parts.append(data)

    def handle_endtag(self, tag: str):
        if self._film is None:
            return
        if tag == "h3" and self._in_title:
            self._in_title = False
            title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
            if title.upper().startswith("ESTANCIA_"):
                title = title[len("ESTANCIA_"):].strip()
            self._film["title"] = title
        elif tag == "a" and self._in_session_anchor:
            self._in_session_anchor = False
            self._session_attrs = []
        elif tag == "div":
            self._film_depth -= 1
            if self._film_depth == 0:
                if self._film["title"] and self._film["sessions"]:
                    self.films.append(self._film)
                self._film = None


def parse_vista_cinema_html(html_text: str, date: str) -> dict:
    parser = _VistaCinemaParser(date)
    parser.feed(html_text)
    parser.close()
    index = {}
    for idx, film in enumerate(parser.films):
        cinema_times: dict[str, list[datetime.datetime]] = {}
        for screen, dt in film["sessions"]:
            cinema_times.setdefault(screen, []).append(dt)
        index[f"vista-{idx}"] = {
            "raw_title": film["title"],
            "rating": film["rating"],
            "runtime": "",
            "cinema_rows": [
                (screen, _sorted_unique_times(times))
                for screen, times in cinema_times.items()
            ],
        }
    return index


def fetch_vista(url: str, date: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            html_text = resp.read().decode("utf-8", "replace")
    except Exception as e:
        print(f"WARN: Vista fetch failed for {url}: {e}")
        return None
    return parse_vista_cinema_html(html_text, date) or None


class _MegaworldSession:
    """Lazy, thread-safe single-fetch holder so multiple Megaworld branches share one POST per build()."""

    def __init__(self):
        self._lock = threading.Lock()
        self._loaded = False
        self._data: list | None = None

    def get(self) -> list | None:
        with self._lock:
            if not self._loaded:
                self._data = fetch_megaworld_all()
                self._loaded = True
            return self._data


def fetch_fallback(
    theater: dict,
    date: str,
    megaworld_session: _MegaworldSession | None = None,
) -> tuple[str, dict] | None:
    cfg = theater.get("fallback")
    if not cfg:
        return None
    provider = cfg.get("provider")
    try:
        if provider == "megaworld":
            data = megaworld_session.get() if megaworld_session is not None else fetch_megaworld_all()
            if not data:
                return None
            idx = megaworld_index(data, cfg["branch_key"], date)
            return ("Megaworld Cinemas", idx) if idx else None
        if provider == "robinsons":
            idx = fetch_robinsons(cfg["branch_key"], date)
            return ("Robinsons Movieworld", idx) if idx else None
        if provider == "vista":
            idx = fetch_vista(cfg["url"], date)
            return (cfg.get("label") or "Operator site", idx) if idx else None
    except Exception as e:
        print(f"WARN: Fallback failed for {theater.get('ctc_slug', '<unknown>')}: {e}")
        return None
    return None


# --- Rendering ------------------------------------------------------------

def render_theater(
    name: str,
    address: str,
    ctc: dict,
    city: str,
    year_hint: int | None = None,
    imdb_results: dict[str, tuple[str, bool] | None] | None = None,
    fallback_note: str | None = None,
) -> str:
    rows_data = []
    for entry in ctc.values():
        if imdb_results is not None:
            imdb_match = imdb_results.get(normalize_title(entry["raw_title"]))
        else:
            imdb_match = imdb_lookup(entry["raw_title"], year_hint=year_hint)
        imdb = imdb_link_html(imdb_match)
        for cinema, showtimes in entry["cinema_rows"]:
            rows_data.append((cinema, entry["raw_title"], entry["rating"], entry["runtime"], imdb, showtimes))

    # sort by cinema (natural order), then by movie name within each cinema
    rows_data.sort(key=lambda r: (natural_sort_key(r[0]), r[1].lower()))

    rows = []
    for cinema, title, rating, runtime, imdb, showtimes in rows_data:
        rating = rating if isinstance(rating, str) else ""
        runtime = runtime if isinstance(runtime, str) else ""
        safe_showtimes = (
            [html.escape(st) for st in showtimes if isinstance(st, str)]
            if isinstance(showtimes, (list, tuple))
            else []
        )
        rows.append(
            f'<tr data-title="{html.escape(title.lower())}">'
            f'<td class="title" data-label="Movie">{html.escape(title)}{imdb}</td>'
            f'<td class="meta" data-label="Rating / Runtime">{html.escape(rating)} &middot; {html.escape(runtime)}</td>'
            f'<td class="cinema" data-label="Cinema">{html.escape(cinema)}</td>'
            f'<td class="showtimes" data-label="Showtimes">{", ".join(safe_showtimes)}</td></tr>'
        )
    rows_html = "\n".join(rows) if rows else '<tr><td colspan="4" class="empty">No schedule available today.</td></tr>'
    note_html = f'\n      <p class="fallback-note">{html.escape(fallback_note)}</p>' if fallback_note else ""
    return f"""
    <section class="theater" data-theater="{html.escape(name)}" data-city="{html.escape(city)}">
      <h2>{html.escape(name)}</h2>
      <p class="address">{html.escape(address)}</p>{note_html}
      <table>
        <thead><tr><th>Movie</th><th>Rating / Runtime</th><th>Cinema</th><th>Showtimes</th></tr></thead>
        <tbody>
        {rows_html}
        </tbody>
      </table>
    </section>
    """


def build(date: str) -> str:
    year_hint = int(date[:4])
    for t in THEATERS:
        if t.get("city") not in CITY_KEYS:
            raise ValueError(f"theater {t.get('ctc_slug')!r} has invalid city {t.get('city')!r}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        ctc_futures = [pool.submit(fetch_ctc, theater["ctc_slug"], date) for theater in THEATERS]
        ctc_results = []
        for theater, future in zip(THEATERS, ctc_futures):
            try:
                ctc_results.append(future.result())
            except Exception as e:
                print(f"WARN: ClickTheCity fetch failed for {theater['ctc_slug']}: {e}")
                ctc_results.append(None)

        indexed = []
        fallback_indices = []
        for pos, (theater, ctc_data) in enumerate(zip(THEATERS, ctc_results)):
            if _is_valid_ctc_payload(ctc_data):
                try:
                    ctc = ctc_index(ctc_data, date)
                except Exception as e:
                    print(f"WARN: ClickTheCity parse failed for {theater['ctc_slug']}: {e}")
                    ctc_data = None
                    ctc = None
            elif ctc_data is not None:
                print(f"WARN: ClickTheCity returned malformed payload for {theater['ctc_slug']}")
                ctc_data = None
                ctc = None
            else:
                ctc = None

            if ctc_data is not None:
                indexed.append([theater, ctc_data, ctc, None, False])
                if not _has_usable_showtimes(ctc) and theater.get("fallback"):
                    fallback_indices.append(pos)
            else:
                indexed.append([theater, None, None, None, False])
                if theater.get("fallback"):
                    fallback_indices.append(pos)

        if fallback_indices:
            megaworld_session = _MegaworldSession()
            fb_futures = {
                pos: pool.submit(
                    fetch_fallback,
                    indexed[pos][0],
                    date,
                    megaworld_session=megaworld_session,
                )
                for pos in fallback_indices
            }
            for pos, future in fb_futures.items():
                try:
                    fb_result = future.result()
                except Exception as e:
                    slug = indexed[pos][0]["ctc_slug"]
                    print(f"WARN: Fallback failed for {slug}: {e}")
                    fb_result = None
                if (
                    isinstance(fb_result, tuple)
                    and len(fb_result) == 2
                    and _has_usable_showtimes(fb_result[1])
                ):
                    source_label, fb_index = fb_result
                    reason = "ClickTheCity had no schedule" if indexed[pos][1] is not None else "ClickTheCity unavailable"
                    indexed[pos][2] = fb_index
                    indexed[pos][3] = f"Schedule via {source_label} ({reason})."
                else:
                    indexed[pos][4] = True

        unique_titles: dict[str, str] = {}
        for _, _, ctc, _, _ in indexed:
            if ctc:
                for entry in ctc.values():
                    unique_titles.setdefault(normalize_title(entry["raw_title"]), entry["raw_title"])

        imdb_futures = {
            norm: pool.submit(imdb_lookup, raw_title, year_hint=year_hint)
            for norm, raw_title in unique_titles.items()
        }
        imdb_results = {}
        for norm, future in imdb_futures.items():
            try:
                imdb_results[norm] = future.result()
            except Exception as e:
                print(f"WARN: IMDb lookup failed for {norm!r}: {e}")
                imdb_results[norm] = None

    sections = []  # list of (display_name, city, html) — sorted by name before assembly
    for theater, ctc_data, ctc, fallback_note, fallback_failed in indexed:
        city = theater["city"]
        name, address = _resolve_theater_meta(theater, ctc_data)
        if not fallback_failed and (ctc_data is not None or ctc is not None):
            sections.append((
                name,
                city,
                render_theater(
                    name,
                    address,
                    ctc or {},
                    city,
                    year_hint=year_hint,
                    imdb_results=imdb_results,
                    fallback_note=fallback_note,
                ),
            ))
        else:
            if fallback_failed:
                detail = (
                    "ClickTheCity had no schedule and operator fallback unavailable"
                    if ctc_data is not None
                    else "ClickTheCity and operator fallback unavailable"
                )
            else:
                detail = "ClickTheCity unavailable"
            sections.append((
                name,
                city,
                f'<section class="theater theater-error" data-theater="{html.escape(name)}" data-city="{html.escape(city)}">'
                f'<p>Could not load schedule for <strong>{html.escape(name)}</strong> today '
                f'({html.escape(detail)}).</p></section>',
            ))
    sections.sort(key=lambda s: natural_sort_key(s[0]))
    theater_entries = [(name, city) for name, city, _ in sections]
    sections = [html_str for _, _, html_str in sections]
    theater_options = "\n".join(
        f'<option value="{html.escape(n)}" data-city="{html.escape(c)}">{html.escape(n)}</option>'
        for n, c in theater_entries
    )
    city_options = "\n".join(
        f'<option value="{html.escape(k)}">{html.escape(label)}</option>' for k, label in CITIES
    )
    valid_cities = [k for k, _ in CITIES]
    default_city = DEFAULT_CITY
    now = datetime.datetime.now(MANILA).strftime("%Y-%m-%d %H:%M %Z")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Now Showing — Metro Manila &amp; Iloilo</title>
<link rel="stylesheet" href="style.css">
</head>
<body>
<header class="site-header">
  <div class="header-text">
    <h1>Now Showing</h1>
    <p class="updated">Schedules for {date} &middot; last updated {now}</p>
  </div>
  <label class="city-filter">
    <span class="visually-hidden">City</span>
    <select id="city-filter" aria-label="Filter by city">
      {city_options}
    </select>
  </label>
</header>
<div class="filters">
  <input type="search" id="movie-filter" placeholder="Filter by movie&hellip;" aria-label="Filter by movie">
  <select id="cinema-filter" aria-label="Filter by movie house">
    <option value="">All movie houses</option>
    {theater_options}
  </select>
</div>
<p id="no-results" hidden>No showings match your filters.</p>
<main>
{''.join(sections)}
</main>
<footer>
  <p>Source: <a href="https://www.clickthecity.com">ClickTheCity</a> (with direct operator fallbacks). Refreshed 3x daily.</p>
  <p>Built by <a href="https://ngpestelos.com">ngpestelos.com</a></p>
</footer>
<button type="button" id="back-to-top" class="back-to-top" aria-label="Back to top">&uarr;</button>
<script>
(function() {{
  var VALID_CITIES = {json.dumps(valid_cities)};
  var DEFAULT_CITY = {json.dumps(default_city)};
  var movieInput = document.getElementById('movie-filter');
  var cinemaSelect = document.getElementById('cinema-filter');
  var citySelect = document.getElementById('city-filter');
  var noResults = document.getElementById('no-results');
  var backToTop = document.getElementById('back-to-top');
  var sections = Array.prototype.slice.call(document.querySelectorAll('main > section.theater[data-theater]'));
  var allOption = cinemaSelect.querySelector('option[value=""]');
  var allCinemaOptions = Array.prototype.slice.call(cinemaSelect.querySelectorAll('option[data-city]'));

  function isValidCity(city) {{
    return VALID_CITIES.indexOf(city) !== -1;
  }}

  function resolveCity() {{
    try {{
      var params = new URLSearchParams(window.location.search);
      var fromUrl = params.get('city');
      if (isValidCity(fromUrl)) return fromUrl;
    }} catch (e) {{}}
    try {{
      var stored = localStorage.getItem('nowshowing-city');
      if (isValidCity(stored)) return stored;
    }} catch (e) {{}}
    return DEFAULT_CITY;
  }}

  function persistCity(city) {{
    try {{
      localStorage.setItem('nowshowing-city', city);
    }} catch (e) {{}}
    try {{
      var url = new URL(window.location.href);
      if (city === DEFAULT_CITY) {{
        url.searchParams.delete('city');
      }} else {{
        url.searchParams.set('city', city);
      }}
      history.replaceState(null, '', url.pathname + url.search + url.hash);
    }} catch (e) {{}}
  }}

  function rebuildCinemaOptions(cityChoice) {{
    var prev = cinemaSelect.value;
    while (cinemaSelect.firstChild) {{
      cinemaSelect.removeChild(cinemaSelect.firstChild);
    }}
    cinemaSelect.appendChild(allOption);
    allCinemaOptions.forEach(function(opt) {{
      if (opt.dataset.city === cityChoice) {{
        cinemaSelect.appendChild(opt);
      }}
    }});
    var stillValid = false;
    Array.prototype.forEach.call(cinemaSelect.options, function(opt) {{
      if (opt.value === prev) stillValid = true;
    }});
    cinemaSelect.value = stillValid ? prev : '';
  }}

  function applyFilters() {{
    var cityChoice = citySelect.value;
    if (!isValidCity(cityChoice)) cityChoice = DEFAULT_CITY;
    var movieQuery = movieInput.value.trim().toLowerCase();
    var cinemaChoice = cinemaSelect.value;
    var anySectionVisible = false;

    sections.forEach(function(section) {{
      if (section.dataset.city !== cityChoice) {{
        section.hidden = true;
        return;
      }}

      var theaterName = section.dataset.theater;
      if (cinemaChoice && cinemaChoice !== theaterName) {{
        section.hidden = true;
        return;
      }}

      var rows = Array.prototype.slice.call(section.querySelectorAll('tbody tr[data-title]'));
      var anyRowVisible = false;
      rows.forEach(function(row) {{
        var match = !movieQuery || row.dataset.title.indexOf(movieQuery) !== -1;
        row.hidden = !match;
        if (match) anyRowVisible = true;
      }});

      var sectionVisible = movieQuery ? anyRowVisible : (rows.length === 0 || anyRowVisible);
      section.hidden = !sectionVisible;
      if (sectionVisible) anySectionVisible = true;
    }});

    noResults.hidden = anySectionVisible;
  }}

  function setCity(city, persist) {{
    if (!isValidCity(city)) city = DEFAULT_CITY;
    citySelect.value = city;
    document.body.dataset.city = city;
    rebuildCinemaOptions(city);
    if (persist) persistCity(city);
    applyFilters();
  }}

  movieInput.addEventListener('input', applyFilters);
  cinemaSelect.addEventListener('change', applyFilters);
  citySelect.addEventListener('change', function() {{
    setCity(citySelect.value, true);
  }});

  setCity(resolveCity(), false);

  function toggleBackToTop() {{
    if (window.pageYOffset > 300) {{
      backToTop.classList.add('visible');
    }} else {{
      backToTop.classList.remove('visible');
    }}
  }}
  window.addEventListener('scroll', toggleBackToTop, {{ passive: true }});
  backToTop.addEventListener('click', function() {{
    window.scrollTo({{ top: 0, behavior: 'smooth' }});
  }});
  toggleBackToTop();
}})();
</script>
</body>
</html>
"""


UPDATED_TS_RE = re.compile(
    r'(<p class="updated">Schedules for \d{4}-\d{2}-\d{2} &middot; last updated )'
    r'\d{4}-\d{2}-\d{2} \d{2}:\d{2} [A-Za-z0-9_+-]+'
    r'(</p>)'
)


def _strip_updated_timestamp(html_text: str) -> str:
    return UPDATED_TS_RE.sub(r"\1\2", html_text, count=1)


def write_if_changed(output_path: pathlib.Path, html_out: str) -> bool:
    if output_path.exists():
        existing = output_path.read_text(encoding="utf-8")
        if _strip_updated_timestamp(existing) == _strip_updated_timestamp(html_out):
            return False
    output_path.write_text(html_out, encoding="utf-8")
    return True


def main():
    date = datetime.datetime.now(MANILA).strftime("%Y-%m-%d")
    html_out = build(date)
    output_path = REPO_ROOT / "public" / "index.html"
    if write_if_changed(output_path, html_out):
        print(f"Wrote public/index.html for {date}")
    else:
        print(f"No schedule changes for {date}; skipped writing public/index.html")


if __name__ == "__main__":
    main()
