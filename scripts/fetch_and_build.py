#!/usr/bin/env python3
"""Fetch today's schedules from ClickTheCity and rebuild index.html."""
import concurrent.futures
import datetime
import html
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
        "city": "metro-manila",
    },
    {
        "ctc_slug": "power-plant-mall",
        "fallback_name": "Power Plant",  # matches ClickTheCity's own name, NOT slug.title() ("Power Plant Mall")
        "city": "metro-manila",
    },
    {
        "ctc_slug": "ortigas-cinemas-estancia",
        "fallback_name": "Ortigas Cinemas Estancia",
        "city": "metro-manila",
    },
    {
        "ctc_slug": "robinsons-place-manila",
        "fallback_name": "Robinsons Place Manila",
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
        "ctc_slug": "sm-city-iloilo",
        "fallback_name": "SM City Iloilo",
        "city": "iloilo",
    },
    {
        "ctc_slug": "robinsons-place-iloilo",
        "fallback_name": "Robinsons Place Iloilo",
        "city": "iloilo",
    },
    {
        "ctc_slug": "robinsons-place-jaro",
        "fallback_name": "Robinsons Place Jaro",
        "city": "iloilo",
    },
    {
        "ctc_slug": "festive-walk-iloilo",
        "fallback_name": "Festive Walk Iloilo",
        "city": "iloilo",
    },
]

# Per-seat ticket prices (PHP), verified directly against each operator's own
# booking site — not a live daily fetch. Both theaters here run the same
# Vista Entertainment ticketing platform (ortigascinemas.com /
# tickets.powerplantcinema.com), confirmed by pulling a real session's
# checkout page. Regular vs premium is a tier, not a per-room price — a
# cinema room's NAME is classified into a tier via keyword match below.
# Robinsons Movieworld (Robinsons Galleria Ortigas, Robinsons Place Manila)
# runs a different, custom booking backend that doesn't expose price without
# going through a reCAPTCHA-gated flow, which this script won't automate
# around — those theaters show "Price unavailable" rather than a guess.
# Ticket prices change infrequently; re-verify periodically, not per-run.
THEATER_PRICING = {
    "Ortigas Cinemas Estancia": {"regular": 440.00, "premium": 590.00, "verified": "2026-07-12"},
    "Power Plant": {"regular": 470.00, "premium": None, "verified": "2026-07-12"},
}
PREMIUM_CINEMA_KEYWORDS = ["screening room", "vip", "premiere", "dolby atmos", "imax"]


def price_for_cinema(theater_name: str, cinema_name: str) -> float | None:
    pricing = THEATER_PRICING.get(theater_name)
    if pricing is None:
        return None
    tier = "premium" if any(k in cinema_name.lower() for k in PREMIUM_CINEMA_KEYWORDS) else "regular"
    return pricing.get(tier)


def price_html(theater_name: str, cinema_name: str) -> str:
    price = price_for_cinema(theater_name, cinema_name)
    if price is None:
        return '<span class="price-unavailable" title="No verified price source for this theater/room tier">Price unavailable</span>'
    return f"&#8369;{price:,.2f}"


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
    if not data.get("status"):
        print(f"WARN: ClickTheCity returned status=false for {slug}")
        return None
    return data


def ctc_index(data: dict, date: str) -> dict:
    """movieId -> {raw_title, rating, runtime, cinema_rows}"""
    movies = {m["movieId"]: m for m in data["now_showing"]}
    index = {}
    for s in data["schedules"]:
        if s["date"] != date:
            continue
        movie_id = s["movieId"]
        movie = movies.get(movie_id, {})
        raw_title = movie.get("title", f"Movie #{movie_id}")
        entry = index.setdefault(movie_id, {
            "raw_title": raw_title,
            "rating": movie.get("mtrcb_rating", ""),
            "runtime": movie.get("running_time", ""),
            "cinema_rows": [],
        })
        cinema = s["theaterName"].lstrip("- ").strip()
        entry["cinema_rows"].append((cinema, s["showtimes"]))
    return index


# --- Rendering ------------------------------------------------------------

def render_theater(
    name: str,
    address: str,
    ctc: dict,
    city: str,
    year_hint: int | None = None,
    imdb_results: dict[str, tuple[str, bool] | None] | None = None,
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
            f'<td class="price" data-label="Ticket Price">{price_html(name, cinema)}</td>'
            f'<td class="showtimes" data-label="Showtimes">{", ".join(safe_showtimes)}</td></tr>'
        )
    rows_html = "\n".join(rows) if rows else '<tr><td colspan="5" class="empty">No schedule available today.</td></tr>'
    pricing = THEATER_PRICING.get(name)
    price_note = (
        f'<p class="source-note">Ticket prices verified {pricing["verified"]} against the operator\'s own booking site &mdash; a dated snapshot, not fetched live.</p>'
        if pricing else
        '<p class="source-note">No verified ticket-price source for this theater.</p>'
    )
    return f"""
    <section class="theater" data-theater="{html.escape(name)}" data-city="{html.escape(city)}">
      <h2>{html.escape(name)}</h2>
      <p class="address">{html.escape(address)}</p>
      {price_note}
      <table>
        <thead><tr><th>Movie</th><th>Rating / Runtime</th><th>Cinema</th><th>Ticket Price</th><th>Showtimes</th></tr></thead>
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
        ctc_results = [future.result() for future in ctc_futures]

        indexed = []
        unique_titles: dict[str, str] = {}
        for theater, ctc_data in zip(THEATERS, ctc_results):
            if ctc_data is not None:
                ctc = ctc_index(ctc_data, date)
                for entry in ctc.values():
                    unique_titles.setdefault(normalize_title(entry["raw_title"]), entry["raw_title"])
                indexed.append((theater, ctc_data, ctc))
            else:
                indexed.append((theater, None, None))

        imdb_futures = {
            norm: pool.submit(imdb_lookup, raw_title, year_hint=year_hint)
            for norm, raw_title in unique_titles.items()
        }
        imdb_results = {norm: future.result() for norm, future in imdb_futures.items()}

    sections = []  # list of (display_name, city, html) — sorted by name before assembly
    for theater, ctc_data, ctc in indexed:
        city = theater["city"]
        if ctc_data is not None:
            name = theater.get("display_name") or ctc_data["theater"]["name"]
            sections.append((
                name,
                city,
                render_theater(
                    name,
                    ctc_data["theater"]["address"],
                    ctc,
                    city,
                    year_hint=year_hint,
                    imdb_results=imdb_results,
                ),
            ))
        else:
            name = theater.get("display_name") or theater["fallback_name"]
            sections.append((
                name,
                city,
                f'<section class="theater theater-error" data-theater="{html.escape(name)}" data-city="{html.escape(city)}">'
                f'<p>Could not load schedule for <strong>{html.escape(name)}</strong> today '
                f'(ClickTheCity unavailable).</p></section>',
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
  <p>Source: <a href="https://www.clickthecity.com">ClickTheCity</a>. Refreshed 3x daily.</p>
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


def main():
    date = datetime.datetime.now(MANILA).strftime("%Y-%m-%d")
    html_out = build(date)
    (REPO_ROOT / "public" / "index.html").write_text(html_out, encoding="utf-8")
    print(f"Wrote public/index.html for {date}")


if __name__ == "__main__":
    main()
