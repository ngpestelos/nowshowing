import datetime
import io
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import call, patch

from scripts import fetch_and_build as builder


class MovieMetadataTests(unittest.TestCase):
    def build_movie(self, **metadata):
        data = {
            "theater": {"name": "Test Theater", "address": "Test Address"},
            "now_showing": [{"movieId": 1, "title": "Test Movie", **metadata}],
            "schedules": [{
                "movieId": 1,
                "date": "2026-10-03",
                "theaterName": "Cinema 1",
                "showtimes": ["13:00", "15:00"],
            }],
        }
        with patch.object(builder, "fetch_ctc", return_value=data), \
                patch.object(builder, "imdb_lookup", return_value=None):
            return builder.build("2026-10-03")

    def test_missing_metadata_keeps_schedule(self):
        output = self.build_movie()
        self.assertIn('data-label="Rating / Runtime"> &middot; </td>', output)
        self.assertIn('data-label="Movie">Test Movie</td>', output)
        self.assertIn('data-label="Cinema">Cinema 1</td>', output)
        self.assertIn('data-label="Showtimes">13:00, 15:00</td>', output)

    def test_unusable_metadata_renders_blank(self):
        for field in ("mtrcb_rating", "running_time"):
            for value in (None, "", 120, False, [], {}):
                with self.subTest(field=field, value=value):
                    metadata = {"mtrcb_rating": "PG", "running_time": "120 mins"}
                    metadata[field] = value
                    output = self.build_movie(**metadata)
                    expected = " &middot; 120 mins" if field == "mtrcb_rating" else "PG &middot; "
                    self.assertIn(f'data-label="Rating / Runtime">{expected}</td>', output)
                    self.assertIn('data-label="Showtimes">13:00, 15:00</td>', output)

    def test_valid_metadata_remains_escaped(self):
        output = self.build_movie(mtrcb_rating='PG <&"', running_time='120 <&" mins')
        self.assertIn(
            'data-label="Rating / Runtime">PG &lt;&amp;&quot; &middot; 120 &lt;&amp;&quot; mins</td>',
            output,
        )


class GatewayMallTests(unittest.TestCase):
    date = "2026-10-11"

    def gateway_data(self):
        # Representative fields from the verified Gateway Mall API for this date.
        return {
            "theater": {"name": "Gateway Mall", "address": "Araneta Center, Cubao"},
            "now_showing": [{
                "movieId": 21452, "title": "Always Yours, Never Mine",
                "mtrcb_rating": "PG", "running_time": "1 hr 52 min",
            }],
            "schedules": [{
                "movieId": 21452, "date": self.date,
                "theaterName": "Gateway Cineplex 1",
                "showtimes": ["1:45 PM", "4:05 PM", "6:20 PM"],
            }],
        }

    def build_gateway(self, data):
        other = {
            "theater": {"name": "Power Plant", "address": "Rockwell"},
            "now_showing": [{"movieId": 2, "title": "Other Theater Movie"}],
            "schedules": [{
                "movieId": 2, "date": self.date, "theaterName": "Cinema 2",
                "showtimes": ["7:00 PM"],
            }],
        }
        def source(slug, date):
            if slug == "gateway-mall":
                return data
            return other if slug == "power-plant-mall" else None
        with patch.object(builder, "fetch_ctc", side_effect=source) as fetch, \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn(call("gateway-mall", self.date), fetch.call_args_list)
        self.assertIn('data-label="Movie">Other Theater Movie</td>', output)
        return output

    def test_gateway_entry_renders_for_metro_manila_filters(self):
        output = self.build_gateway(self.gateway_data())
        self.assertIn('data-theater="Gateway Mall" data-city="metro-manila"', output)
        self.assertIn('<option value="Gateway Mall" data-city="metro-manila">Gateway Mall</option>', output)
        self.assertIn('<tr data-title="always yours, never mine">', output)
        self.assertNotIn('data-cinema=', output)
        self.assertIn('data-label="Rating / Runtime">PG &middot; 1 hr 52 min</td>', output)
        self.assertIn('data-label="Cinema">Gateway Cineplex 1</td>', output)
        self.assertIn('data-label="Showtimes">1:45 PM, 4:05 PM, 6:20 PM</td>', output)
        self.assertIn('Schedules for 2026-10-11', output)
        self.assertNotIn('value="Gateway Mall 2"', output)

    def test_other_date_is_not_presented_as_current(self):
        data = self.gateway_data()
        data["now_showing"].append({"movieId": 3, "title": "Yesterday Only"})
        data["schedules"].append({
            "movieId": 3, "date": "2026-10-10", "theaterName": "Gateway Cineplex 10",
            "showtimes": ["11:59 PM"],
        })
        output = self.build_gateway(data)
        self.assertIn('data-title="always yours, never mine"', output)
        self.assertNotIn('Yesterday Only', output)
        self.assertNotIn('11:59 PM', output)

    def test_empty_or_other_date_only_schedule_uses_empty_state(self):
        for schedules in ([], [{**self.gateway_data()["schedules"][0], "date": "2026-10-10"}]):
            with self.subTest(schedules=schedules):
                data = self.gateway_data()
                data["schedules"] = schedules
                output = self.build_gateway(data)
                self.assertIn('<h2>Gateway Mall</h2>', output)
                self.assertIn('No schedule available today.', output)
                self.assertNotIn('Always Yours, Never Mine', output)

    def test_fetch_failure_uses_gateway_fallback_and_preserves_other_theaters(self):
        output = self.build_gateway(None)
        self.assertIn('theater-error" data-theater="Gateway Mall" data-city="metro-manila"', output)
        self.assertIn('Could not load schedule for <strong>Gateway Mall</strong> today', output)
        self.assertIn('<option value="Gateway Mall" data-city="metro-manila">Gateway Mall</option>', output)

    def test_gateway_schedule_survives_missing_metadata(self):
        data = self.gateway_data()
        del data["now_showing"][0]["mtrcb_rating"]
        data["now_showing"][0]["running_time"] = None
        output = self.build_gateway(data)
        self.assertIn('data-label="Rating / Runtime"> &middot; </td>', output)
        self.assertIn('data-label="Showtimes">1:45 PM, 4:05 PM, 6:20 PM</td>', output)


class ShangriLaAndVistaMallTests(unittest.TestCase):
    date = "2026-12-29"

    def shangrila_data(self):
        return {
            "theater": {"name": "Shangri-La Plaza", "address": "EDSA cor. Shaw Blvd."},
            "now_showing": [{
                "movieId": 21554, "title": "Haunted Carnival",
                "mtrcb_rating": "R-13", "running_time": "1 hr 35 min",
            }],
            "schedules": [{
                "movieId": 21554, "date": self.date,
                "theaterName": "Red Carpet Cinema 3",
                "showtimes": ["2:00 PM", "5:00 PM", "7:55 PM"],
            }],
        }

    def test_vista_mall_iloilo_is_removed_and_other_iloilo_theaters_remain(self):
        slugs = [t["ctc_slug"] for t in builder.THEATERS]
        self.assertNotIn("vista-mall-iloilo", slugs)
        for slug in ("sm-city-iloilo", "robinsons-place-iloilo", "robinsons-place-jaro", "festive-walk-iloilo"):
            self.assertIn(slug, slugs)
        with patch.object(builder, "fetch_ctc", return_value=None) as fetch, \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertNotIn(call("vista-mall-iloilo", self.date), fetch.call_args_list)
        self.assertNotIn("Vista Mall Iloilo", output)

    def test_shangrila_plaza_renders_under_metro_manila(self):
        def source(slug, date):
            return self.shangrila_data() if slug == "shangri-la-plaza" else None
        with patch.object(builder, "fetch_ctc", side_effect=source) as fetch, \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn(call("shangri-la-plaza", self.date), fetch.call_args_list)
        self.assertIn('data-theater="Shangri-La Plaza" data-city="metro-manila"', output)
        self.assertIn('<option value="Shangri-La Plaza" data-city="metro-manila">Shangri-La Plaza</option>', output)
        self.assertIn('<p class="address">EDSA cor. Shaw Blvd.</p>', output)
        self.assertIn('data-label="Cinema">Red Carpet Cinema 3</td>', output)
        self.assertIn('data-label="Showtimes">2:00 PM, 5:00 PM, 7:55 PM</td>', output)

    def test_shangrila_plaza_fetch_failure_uses_fallback_name(self):
        with patch.object(builder, "fetch_ctc", return_value=None), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn('theater-error" data-theater="Shangri-La Plaza" data-city="metro-manila"', output)
        self.assertIn('Could not load schedule for <strong>Shangri-La Plaza</strong> today', output)


class CleanupAndSingleSourceConfigTests(unittest.TestCase):
    date = "2026-12-29"

    def test_ctc_index_groups_by_movie_id(self):
        data = {
            "now_showing": [
                {"movieId": 101, "title": "Alpha", "mtrcb_rating": "PG", "running_time": "1 hr 40 min"},
                {"movieId": 102, "title": "Alpha", "mtrcb_rating": "R-13", "running_time": "2 hrs"},
            ],
            "schedules": [
                {"movieId": 101, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["1:00 PM"]},
                {"movieId": 101, "date": self.date, "theaterName": "Cinema 2", "showtimes": ["3:00 PM"]},
                {"movieId": 102, "date": self.date, "theaterName": "Cinema 3", "showtimes": ["5:00 PM"]},
            ],
        }
        index = builder.ctc_index(data, self.date)
        self.assertEqual(set(index.keys()), {101, 102})
        self.assertEqual(index[101]["cinema_rows"], [("Cinema 1", ["1:00 PM"]), ("Cinema 2", ["3:00 PM"])])
        self.assertEqual(index[102]["rating"], "R-13")

    def test_inline_js_derives_valid_cities_from_cities_config(self):
        cities = (("metro-manila", "Metro Manila"), ("iloilo", "Iloilo"), ("cebu", "Cebu"))
        theaters = [{"ctc_slug": "cebu-cinema", "fallback_name": "Cebu Cinema", "city": "cebu"}]
        with patch.object(builder, "CITIES", cities), \
                patch.object(builder, "CITY_KEYS", {k for k, _ in cities}), \
                patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn('var VALID_CITIES = ["metro-manila", "iloilo", "cebu"];', output)
        self.assertIn('<option value="cebu">Cebu</option>', output)
        self.assertNotIn("city === 'metro-manila' || city === 'iloilo'", output)
        self.assertNotIn("data-cinema=", output)

    def test_removed_popcorn_title_lists_do_not_exist(self):
        self.assertFalse(hasattr(builder, "STUDIO_PREFIXES"))
        self.assertFalse(hasattr(builder, "QUALIFIER_SUFFIXES"))


class CorrectnessFixTests(unittest.TestCase):
    date = "2026-12-29"

    def test_showtimes_are_escaped_and_non_strings_ignored(self):
        data = {
            "theater": {"name": "Test Theater", "address": "Test Address"},
            "now_showing": [{"movieId": 1, "title": "Test Movie", "mtrcb_rating": "PG", "running_time": "2 hrs"}],
            "schedules": [{
                "movieId": 1,
                "date": self.date,
                "theaterName": "Cinema 1",
                "showtimes": ['1:00 PM <script>', None, 123, {}, '3:00 PM & "IMAX"'],
            }],
        }
        with patch.object(builder, "fetch_ctc", return_value=data), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn(
            'data-label="Showtimes">1:00 PM &lt;script&gt;, 3:00 PM &amp; &quot;IMAX&quot;</td>',
            output,
        )
        self.assertNotIn("<script></td>", output)

    def test_non_list_showtimes_renders_blank(self):
        data = {
            "theater": {"name": "Test Theater", "address": "Test Address"},
            "now_showing": [{"movieId": 1, "title": "Test Movie"}],
            "schedules": [{
                "movieId": 1,
                "date": self.date,
                "theaterName": "Cinema 1",
                "showtimes": None,
            }],
        }
        with patch.object(builder, "fetch_ctc", return_value=data), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn('data-label="Showtimes"></td>', output)

    def test_movie_filter_js_hides_zero_row_sections_when_query_active(self):
        with patch.object(builder, "fetch_ctc", return_value=None), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        self.assertIn(
            "var sectionVisible = movieQuery ? anyRowVisible : (rows.length === 0 || anyRowVisible);",
            output,
        )

    def test_normalize_title_handles_punctuation_and_apostrophes(self):
        self.assertEqual(
            builder.normalize_title("2nd Miracle in Cell No.7"),
            builder.normalize_title("2nd Miracle in Cell No. 7"),
        )
        self.assertEqual(builder.normalize_title("2nd Miracle in Cell No.7"), "2nd miracle in cell no 7")
        self.assertEqual(builder.normalize_title("Ocean's Eleven"), "oceans eleven")
        self.assertEqual(builder.normalize_title("Ocean\u2019s Eleven"), "oceans eleven")
        self.assertEqual(builder.normalize_title("Spider-Man: No Way Home"), "spider man no way home")

    def test_imdb_lookup_works_directly_without_build_and_matches_punctuation(self):
        current_year = datetime.datetime.now(builder.MANILA).year
        fake_response = {
            "d": [
                {"id": "tt45969665", "l": "2nd Miracle in Cell No. 7", "qid": "movie", "y": current_year},
                {"id": "tt33701992", "l": "2nd Miracle in Cell No. 7", "qid": "movie", "y": current_year - 2},
            ]
        }

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        self.assertFalse(hasattr(builder, "_imdb_year_hint"))
        with patch.dict(builder._imdb_cache, {}, clear=True), \
                patch.object(
                    builder.urllib.request,
                    "urlopen",
                    side_effect=lambda *a, **kw: FakeResp(json.dumps(fake_response).encode("utf-8")),
                ) as mock_open:
            result = builder.imdb_lookup("2nd Miracle in Cell No.7")
            older_result = builder.imdb_lookup("2nd Miracle in Cell No.7", year_hint=current_year - 2)
        self.assertEqual(result, ("tt45969665", False))
        self.assertEqual(older_result, ("tt45969665", True))
        requested_url = mock_open.call_args_list[0].args[0].full_url
        self.assertEqual(
            requested_url,
            "https://v3.sg.media-imdb.com/suggestion/2/2nd_miracle_in_cell_no_7.json",
        )


class ConcurrentFetchTests(unittest.TestCase):
    date = "2026-12-29"

    def test_concurrent_fetches_deduplicate_imdb_and_tolerate_partial_failures(self):
        theaters = [
            {"ctc_slug": "theater-b", "fallback_name": "Theater B", "city": "metro-manila"},
            {"ctc_slug": "theater-fail", "fallback_name": "Theater Fail", "city": "metro-manila"},
            {"ctc_slug": "theater-a", "fallback_name": "Theater A", "city": "metro-manila"},
        ]
        barrier = threading.Barrier(3, timeout=2)

        def fake_ctc(slug, date):
            # Proves all 3 theaters are fetched concurrently (sequential would time out on the barrier).
            barrier.wait()
            if slug == "theater-fail":
                return None
            if slug == "theater-b":
                time.sleep(0.02)
                return {
                    "theater": {"name": "Theater B", "address": "Addr B"},
                    "now_showing": [
                        {"movieId": 1, "title": "Shared Movie", "mtrcb_rating": "PG", "running_time": "2 hrs"},
                        {"movieId": 2, "title": "Miss Movie", "mtrcb_rating": "G", "running_time": "1 hr 30 min"},
                    ],
                    "schedules": [
                        {"movieId": 1, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["1:00 PM"]},
                        {"movieId": 2, "date": self.date, "theaterName": "Cinema 2", "showtimes": ["3:00 PM"]},
                    ],
                }
            return {
                "theater": {"name": "Theater A", "address": "Addr A"},
                "now_showing": [
                    {"movieId": 10, "title": "Shared Movie", "mtrcb_rating": "PG", "running_time": "2 hrs"},
                ],
                "schedules": [
                    {"movieId": 10, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["2:00 PM"]},
                ],
            }

        imdb_barrier = threading.Barrier(2, timeout=2)
        imdb_calls = []
        imdb_calls_lock = threading.Lock()

        def fake_imdb(title, year_hint=None):
            with imdb_calls_lock:
                imdb_calls.append((title, year_hint))
            imdb_barrier.wait()
            if title == "Shared Movie":
                return ("tt9999999", False)
            return None

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", side_effect=fake_ctc), \
                patch.object(builder, "imdb_lookup", side_effect=fake_imdb):
            output = builder.build(self.date)

        # Unique titles resolved once each with explicit year_hint
        self.assertEqual(sorted(imdb_calls), [("Miss Movie", 2026), ("Shared Movie", 2026)])
        # Deterministic alphabetical section order despite out-of-order completion
        pos_a = output.index('data-theater="Theater A"')
        pos_b = output.index('data-theater="Theater B"')
        pos_fail = output.index('data-theater="Theater Fail"')
        self.assertTrue(pos_a < pos_b < pos_fail)
        self.assertIn("https://www.imdb.com/title/tt9999999/", output)
        self.assertIn("Could not load schedule for <strong>Theater Fail</strong> today", output)
        self.assertIn('data-label="Movie">Miss Movie</td>', output)


class TicketPricingRemovalTests(unittest.TestCase):
    date = "2026-12-29"

    def test_four_column_table_and_no_pricing_markup(self):
        for name in ("THEATER_PRICING", "PREMIUM_CINEMA_KEYWORDS", "price_for_cinema", "price_html"):
            self.assertFalse(hasattr(builder, name))

        estancia = {
            "theater": {"name": "Ortigas Cinemas Estancia", "address": "Capitol Commons"},
            "now_showing": [{"movieId": 1, "title": "Dune: Part Three", "mtrcb_rating": "PG", "running_time": "2 hrs 31 min"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "The Screening Room 1", "showtimes": ["1:00 PM"]}],
        }
        empty_theater = {
            "theater": {"name": "SM MegaMall", "address": "EDSA cor. Julia Vargas Ave."},
            "now_showing": [],
            "schedules": [],
        }

        def source(slug, date):
            if slug == "ortigas-cinemas-estancia":
                return estancia
            if slug == "sm-megamall":
                return empty_theater
            return None

        with patch.object(builder, "fetch_ctc", side_effect=source), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        self.assertIn(
            "<thead><tr><th>Movie</th><th>Rating / Runtime</th><th>Cinema</th><th>Showtimes</th></tr></thead>",
            output,
        )
        self.assertIn('<tr><td colspan="4" class="empty">No schedule available today.</td></tr>', output)
        self.assertNotIn("Ticket Price", output)
        self.assertNotIn("Price unavailable", output)
        self.assertNotIn("source-note", output)
        self.assertNotIn("&#8369;", output)


class WriteIfChangedTests(unittest.TestCase):
    def sample_html(self, date: str, updated: str, body: str = "<p>Showtime 1:00 PM</p>") -> str:
        return (
            "<!doctype html><html><body>"
            f'<p class="updated">Schedules for {date} &middot; last updated {updated}</p>'
            f"<main>{body}</main></body></html>"
        )

    def test_writes_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            content = self.sample_html("2026-12-29", "2026-12-29 06:17 PST")
            self.assertTrue(builder.write_if_changed(path, content))
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_skips_when_only_updated_timestamp_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            first = self.sample_html("2026-12-29", "2026-12-29 06:17 PST")
            second = self.sample_html("2026-12-29", "2026-12-29 13:17 PST")
            path.write_text(first, encoding="utf-8")
            self.assertFalse(builder.write_if_changed(path, second))
            self.assertEqual(path.read_text(encoding="utf-8"), first)

    def test_writes_when_schedule_date_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            first = self.sample_html("2026-12-29", "2026-12-29 19:17 PST")
            next_day = self.sample_html("2026-12-30", "2026-12-30 06:17 PST")
            path.write_text(first, encoding="utf-8")
            self.assertTrue(builder.write_if_changed(path, next_day))
            self.assertEqual(path.read_text(encoding="utf-8"), next_day)

    def test_writes_when_schedule_body_changes_same_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            first = self.sample_html("2026-12-29", "2026-12-29 06:17 PST", "<p>1:00 PM</p>")
            changed = self.sample_html("2026-12-29", "2026-12-29 13:17 PST", "<p>1:00 PM, 4:00 PM</p>")
            path.write_text(first, encoding="utf-8")
            self.assertTrue(builder.write_if_changed(path, changed))
            self.assertEqual(path.read_text(encoding="utf-8"), changed)

    def test_writes_when_wording_after_timestamp_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            first = self.sample_html("2026-12-29", "2026-12-29 06:17 PST")
            wording_changed = first.replace("PST</p>", "PST (estimated)</p>")
            path.write_text(first, encoding="utf-8")
            self.assertTrue(builder.write_if_changed(path, wording_changed))
            self.assertEqual(path.read_text(encoding="utf-8"), wording_changed)

    def test_skips_numeric_timezone_offset_timestamp_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "index.html"
            first = self.sample_html("2026-12-29", "2026-12-29 06:17 +08")
            second = self.sample_html("2026-12-29", "2026-12-29 13:17 PST")
            path.write_text(first, encoding="utf-8")
            self.assertFalse(builder.write_if_changed(path, second))
            self.assertEqual(path.read_text(encoding="utf-8"), first)


class MetroManilaExpansionTests(unittest.TestCase):
    date = "2026-12-29"
    expected_theaters = (
        ("uptown-place-mall", "Uptown Mall", "9th Ave. corner 36th St., Uptown Bonifacio", "Ultra Cinema"),
        ("opus-mall", "Opus Mall", "Bridgetowne Blvd. corner C5 Road", "OPUS Premier Cinemas 3"),
        ("eastwood-mall", "Eastwood Mall", "188 E. Rodriguez Jr. Avenue, Libis", "Ultra Cinema 7"),
        ("sm-mall-of-asia", "SM Mall of Asia", "Central Business Park, Bay Blvd.", "Cinema 1"),
    )

    def test_added_theaters_fetch_and_render_under_metro_manila(self):
        payloads = {
            slug: {
                "theater": {"name": name, "address": address},
                "now_showing": [{"movieId": 1, "title": "Dune: Part Three", "mtrcb_rating": "PG", "running_time": "2 hrs 31 min"}],
                "schedules": [{"movieId": 1, "date": self.date, "theaterName": screen, "showtimes": ["7:00 PM"]}],
            }
            for slug, name, address, screen in self.expected_theaters
        }

        def source(slug, date):
            return payloads.get(slug)

        with patch.object(builder, "fetch_ctc", side_effect=source) as fetch, \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        for slug, name, address, screen in self.expected_theaters:
            with self.subTest(slug=slug):
                self.assertIn(call(slug, self.date), fetch.call_args_list)
                self.assertIn(f'data-theater="{name}" data-city="metro-manila"', output)
                self.assertIn(f'<option value="{name}" data-city="metro-manila">{name}</option>', output)
                self.assertIn(f'<p class="address">{address}</p>', output)
                self.assertIn(f'data-label="Cinema">{screen}</td>', output)

    def test_added_theaters_fallback_notices_on_fetch_failure(self):
        with patch.object(builder, "fetch_ctc", return_value=None), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        for _, name, _, _ in self.expected_theaters:
            with self.subTest(name=name):
                self.assertIn(f'theater-error" data-theater="{name}" data-city="metro-manila"', output)
                self.assertIn(f"Could not load schedule for <strong>{name}</strong> today", output)


class OperatorFallbackTests(unittest.TestCase):
    date = "2026-12-29"

    def test_fallback_not_called_when_clickthecity_has_schedules(self):
        theaters = [{
            "ctc_slug": "uptown-place-mall",
            "fallback_name": "Uptown Mall",
            "fallback_address": "BGC",
            "fallback": {"provider": "megaworld", "branch_key": 2},
            "city": "metro-manila",
        }]
        ctc_payload = {
            "theater": {"name": "Uptown Mall", "address": "BGC"},
            "now_showing": [{"movieId": 1, "title": "Amir", "mtrcb_rating": "PG", "running_time": "1 hr 50 min"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "Cinema 2", "showtimes": ["10:45 AM"]}],
        }
        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=ctc_payload), \
                patch.object(builder, "fetch_fallback") as mock_fb, \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)
        mock_fb.assert_not_called()
        self.assertNotIn("fallback-note", output)
        self.assertIn('data-label="Showtimes">10:45 AM</td>', output)

    def test_megaworld_fallback_shares_single_fetch_across_branches(self):
        theaters = [
            {
                "ctc_slug": "uptown-place-mall",
                "fallback_name": "Uptown Mall",
                "fallback_address": "Uptown BGC",
                "fallback": {"provider": "megaworld", "branch_key": 2},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "festive-walk-iloilo",
                "fallback_name": "Festive Walk Iloilo",
                "fallback_address": "Iloilo Business Park",
                "fallback": {"provider": "megaworld", "branch_key": 7},
                "city": "iloilo",
            },
        ]
        # 2026-12-29 10:45 AM PHT = 2026-12-29 02:45 UTC = 1798512300000 ms
        # 2026-12-29 12:35 PM PHT = 2026-12-29 04:35 UTC = 1798518900000 ms (110 min = 1 hr 50 min)
        # 2026-12-30 10:45 AM PHT = 2026-12-30 02:45 UTC = 1798598700000 ms (wrong date, must be filtered)
        mw_payload = [{
            "MovieName": "AMIR",
            "MtrcbRating": "PG",
            "BranchList": [
                {
                    "BranchKey": 2,
                    "CinemaList": [{
                        "Cinema": "Cinema 2",
                        "ScheduleList": [
                            {"StartTime": "/Date(1798512300000)/", "EndTime": "/Date(1798518900000)/"},
                            {"StartTime": "/Date(1798598700000)/", "EndTime": "/Date(1798605300000)/"},
                        ],
                    }],
                },
                {
                    "BranchKey": 7,
                    "CinemaList": [{
                        "Cinema": "Cinema 4",
                        "ScheduleList": [
                            {"StartTime": "/Date(1798512300000)/", "EndTime": "/Date(1798518900000)/"},
                        ],
                    }],
                },
            ],
        }]
        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=None), \
                patch.object(builder, "fetch_megaworld_all", return_value=mw_payload) as mock_mw, \
                patch.object(builder, "imdb_lookup", return_value=("tt43652173", False)):
            output = builder.build(self.date)

        mock_mw.assert_called_once()
        self.assertIn("Schedule via Megaworld Cinemas (ClickTheCity unavailable).", output)
        self.assertIn('<p class="address">Uptown BGC</p>', output)
        self.assertIn('data-label="Rating / Runtime">PG &middot; 1 hr 50 min</td>', output)
        self.assertIn('data-label="Showtimes">10:45 AM</td>', output)
        self.assertIn("https://www.imdb.com/title/tt43652173/", output)
        self.assertNotIn("Could not load schedule", output)

    def test_robinsons_fallback_triggers_on_empty_clickthecity_schedule(self):
        theaters = [{
            "ctc_slug": "opus-mall",
            "fallback_name": "Opus Mall",
            "fallback_address": "Bridgetowne QC",
            "fallback": {"provider": "robinsons", "branch_key": 42},
            "city": "metro-manila",
        }]
        empty_ctc = {"theater": {"name": "Opus Mall", "address": "Bridgetowne QC"}, "now_showing": [], "schedules": []}

        def fake_rmw(path):
            if path.startswith("webservice/getmovieswithdetailsbybranch"):
                return [{"Movie_Name": "A PERFECT MARRIAGE", "Mtrcb_Rating": "PG", "RunningTime": 118}]
            if path.startswith("webservice/GetScreeningDetailsList"):
                return {"Data": [{"ScreeningDate": "/Date(1798473600000)/", "MovieCode": "APFM2D"}]}
            if path.startswith("webservice/getschedulesbybranchandmovie"):
                # 11:30 AM PHT = 1798515000000 ms, 2:00 PM PHT = 1798524000000 ms
                return [
                    {"Cinema_Name": "Family Cinema 4", "Start_Time": "/Date(1798524000000)/"},
                    {"Cinema_Name": "Family Cinema 4", "Start_Time": "/Date(1798515000000)/"},
                ]
            return None

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=empty_ctc), \
                patch.object(builder, "_robinsons_post_json", side_effect=fake_rmw), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        self.assertIn("Schedule via Robinsons Movieworld (ClickTheCity had no schedule).", output)
        self.assertIn('data-label="Cinema">Family Cinema 4</td>', output)
        self.assertIn('data-label="Rating / Runtime">PG &middot; 1 hr 58 min</td>', output)
        self.assertIn('data-label="Showtimes">11:30 AM, 2:00 PM</td>', output)

    def test_vista_html_parser_handles_estancia_prefix_and_powerplant_attributes(self):
        vista_html = """
        <div class="film-item " data-cinema-id="0001">
          <div class="movie-image">
            <img class="rating-image" src="//tickets.powerplantcinema.com/CDN/media/entity/get/RatingIconGraphic/PG?width=22" />
          </div>
          <div class="film-showtimes">
            <div class="film-header"><h3 class="film-title">ESTANCIA_2ND MIRACLE IN CELL NO. 7</h3></div>
            <div class="session">
              <div class="session-times">
                <a class="session-time " href="#">
                  <img src="//host/CDN/media/entity/get/AttributeIconGraphic/Blckbuster?x=1" alt="Blockbuster"/>
                  <img src="//host/CDN/media/entity/get/AttributeIconGraphic/Premiere?x=1" alt="Premiere"/>
                  <time datetime="2026-12-29T20:00:00">08:00 PM</time>
                </a>
                <a class="session-time " href="#">
                  <img src="//host/CDN/media/entity/get/AttributeIconGraphic/Premiere?x=1" alt="Premiere"/>
                  <time datetime="2026-12-29T14:30:00">02:30 PM</time>
                </a>
                <a class="session-time " href="#">
                  <img src="//host/CDN/media/entity/get/AttributeIconGraphic/Premiere?x=1" alt="Premiere"/>
                  <time datetime="2026-12-30T12:30:00">12:30 PM</time>
                </a>
              </div>
            </div>
          </div>
        </div>
        """
        index = builder.parse_vista_cinema_html(vista_html, self.date)
        self.assertEqual(len(index), 1)
        entry = next(iter(index.values()))
        self.assertEqual(entry["raw_title"], "2ND MIRACLE IN CELL NO. 7")
        self.assertEqual(entry["rating"], "PG")
        self.assertEqual(entry["cinema_rows"], [("Premiere", ["2:30 PM", "8:00 PM"])])

    def test_robinsons_null_data_is_isolated_and_preserves_healthy_neighbor(self):
        theaters = [
            {
                "ctc_slug": "opus-mall",
                "fallback_name": "Opus Mall",
                "fallback_address": "Bridgetowne QC",
                "fallback": {"provider": "robinsons", "branch_key": 42},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "gateway-mall",
                "fallback_name": "Gateway Mall",
                "city": "metro-manila",
            },
        ]
        healthy = {
            "theater": {"name": "Gateway Mall", "address": "Araneta Center, Cubao"},
            "now_showing": [{"movieId": 1, "title": "Healthy Film", "mtrcb_rating": "PG", "running_time": "2 hrs"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["4:00 PM"]}],
        }

        def fake_ctc(slug, date):
            return healthy if slug == "gateway-mall" else None

        def fake_rmw(path):
            if path.startswith("webservice/getmovieswithdetailsbybranch"):
                return [{"Movie_Name": "A"}, {"Movie_Name": 123}]
            if path.startswith("webservice/GetScreeningDetailsList"):
                return {"Data": None}
            return None

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", side_effect=fake_ctc), \
                patch.object(builder, "_robinsons_post_json", side_effect=fake_rmw), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        self.assertIn('theater-error" data-theater="Opus Mall" data-city="metro-manila"', output)
        self.assertIn("Could not load schedule for <strong>Opus Mall</strong> today", output)
        self.assertIn('data-label="Movie">Healthy Film</td>', output)

    def test_fallback_exception_is_isolated_per_theater(self):
        theaters = [
            {
                "ctc_slug": "opus-mall",
                "fallback_name": "Opus Mall",
                "fallback": {"provider": "robinsons", "branch_key": 42},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "gateway-mall",
                "fallback_name": "Gateway Mall",
                "city": "metro-manila",
            },
        ]
        healthy = {
            "theater": {"name": "Gateway Mall", "address": "Cubao"},
            "now_showing": [{"movieId": 1, "title": "Neighbor Movie", "mtrcb_rating": "G", "running_time": "1 hr 30 min"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "Cinema 2", "showtimes": ["6:00 PM"]}],
        }

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", side_effect=lambda slug, date: healthy if slug == "gateway-mall" else None), \
                patch.object(builder, "fetch_fallback", side_effect=RuntimeError("unexpected parser error")), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        self.assertIn('theater-error" data-theater="Opus Mall" data-city="metro-manila"', output)
        self.assertIn("Could not load schedule for <strong>Opus Mall</strong> today", output)
        self.assertIn('data-label="Movie">Neighbor Movie</td>', output)

    def test_empty_clickthecity_with_failed_fallback_shows_error_while_non_fallback_stays_empty(self):
        theaters = [
            {
                "ctc_slug": "opus-mall",
                "fallback_name": "Opus Mall",
                "fallback_address": "Bridgetowne QC",
                "fallback": {"provider": "robinsons", "branch_key": 42},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "gateway-mall",
                "fallback_name": "Gateway Mall",
                "city": "metro-manila",
            },
        ]
        empty_by_slug = {
            "opus-mall": {"theater": {"name": "Opus Mall", "address": "QC"}, "now_showing": [], "schedules": []},
            "gateway-mall": {"theater": {"name": "Gateway Mall", "address": "Cubao"}, "now_showing": [], "schedules": []},
        }

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", side_effect=lambda slug, date: empty_by_slug[slug]), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        self.assertIn('theater-error" data-theater="Opus Mall" data-city="metro-manila"', output)
        self.assertIn(
            "Could not load schedule for <strong>Opus Mall</strong> today "
            "(ClickTheCity had no schedule and operator fallback unavailable).",
            output,
        )
        self.assertIn('data-theater="Gateway Mall" data-city="metro-manila"', output)
        self.assertIn('<tr><td colspan="4" class="empty">No schedule available today.</td></tr>', output)

    def test_megaworld_malformed_nested_fields_do_not_crash(self):
        malformed = [
            {"MovieName": 123, "BranchList": []},
            {"MovieName": "Bad Branches", "BranchList": {"BranchKey": 2}},
            {"MovieName": "Bad Cinemas", "BranchList": [{"BranchKey": 2, "CinemaList": "invalid"}]},
            {"MovieName": "Bad Schedules", "BranchList": [{"BranchKey": 2, "CinemaList": [{"Cinema": 7, "ScheduleList": None}]}]},
        ]
        self.assertEqual(builder.megaworld_index(malformed, 2, self.date), {})

    def test_empty_showtime_array_triggers_fallback_while_usable_row_keeps_primary(self):
        theaters = [{
            "ctc_slug": "opus-mall",
            "fallback_name": "Opus Mall",
            "fallback_address": "Bridgetowne QC",
            "fallback": {"provider": "robinsons", "branch_key": 42},
            "city": "metro-manila",
        }]
        blank_times_ctc = {
            "theater": {"name": "Opus Mall", "address": "Bridgetowne QC"},
            "now_showing": [{"movieId": 1, "title": "A"}],
            "schedules": [{"date": self.date, "movieId": 1, "theaterName": "Cinema 1", "showtimes": []}],
        }
        fb_payload = (
            "Robinsons Movieworld",
            {
                "rmw-0": {
                    "raw_title": "Fallback Movie",
                    "rating": "PG",
                    "runtime": "1 hr 45 min",
                    "cinema_rows": [("Cinema 3", ["3:15 PM"])],
                }
            },
        )
        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=blank_times_ctc), \
                patch.object(builder, "fetch_fallback", return_value=fb_payload) as mock_fb, \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        mock_fb.assert_called_once()
        self.assertIn("Schedule via Robinsons Movieworld (ClickTheCity had no schedule).", output)
        self.assertIn('data-label="Movie">Fallback Movie</td>', output)
        self.assertIn('data-label="Showtimes">3:15 PM</td>', output)

        mixed_times_ctc = {
            "theater": {"name": "Opus Mall", "address": "Bridgetowne QC"},
            "now_showing": [
                {"movieId": 1, "title": "Empty Row"},
                {"movieId": 2, "title": "Live Row"},
            ],
            "schedules": [
                {"date": self.date, "movieId": 1, "theaterName": "Cinema 1", "showtimes": []},
                {"date": self.date, "movieId": 2, "theaterName": "Cinema 2", "showtimes": ["5:00 PM"]},
            ],
        }
        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=mixed_times_ctc), \
                patch.object(builder, "fetch_fallback", return_value=fb_payload) as mock_fb_mixed, \
                patch.object(builder, "imdb_lookup", return_value=None):
            mixed_output = builder.build(self.date)

        mock_fb_mixed.assert_not_called()
        self.assertNotIn("fallback-note", mixed_output)
        self.assertIn('data-label="Showtimes">5:00 PM</td>', mixed_output)

    def test_incomplete_primary_without_theater_metadata_uses_configured_metadata_and_keeps_neighbor(self):
        theaters = [
            {
                "ctc_slug": "opus-mall",
                "fallback_name": "Opus Mall",
                "fallback_address": "Bridgetowne Blvd., QC",
                "fallback": {"provider": "robinsons", "branch_key": 42},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "gateway-mall",
                "fallback_name": "Gateway Mall",
                "city": "metro-manila",
            },
        ]
        incomplete_opus = {"status": True, "now_showing": [], "schedules": []}
        healthy_gateway = {
            "theater": {"name": "Gateway Mall", "address": "Araneta Center, Cubao"},
            "now_showing": [{"movieId": 1, "title": "Gateway Film", "mtrcb_rating": "PG", "running_time": "2 hrs"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["4:00 PM"]}],
        }
        fb_payload = (
            "Robinsons Movieworld",
            {
                "rmw-0": {
                    "raw_title": "Opus Fallback Film",
                    "rating": "PG",
                    "runtime": "2 hrs",
                    "cinema_rows": [("Cinema 2", ["7:00 PM"])],
                }
            },
        )

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(
                    builder,
                    "fetch_ctc",
                    side_effect=lambda slug, date: incomplete_opus if slug == "opus-mall" else healthy_gateway,
                ), \
                patch.object(builder, "fetch_fallback", return_value=fb_payload) as mock_fb, \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        mock_fb.assert_called_once()
        self.assertIn('data-theater="Opus Mall" data-city="metro-manila"', output)
        self.assertIn('<p class="address">Bridgetowne Blvd., QC</p>', output)
        self.assertIn('data-label="Movie">Opus Fallback Film</td>', output)
        self.assertIn('data-label="Movie">Gateway Film</td>', output)

    def test_malformed_primary_null_schedules_recovers_via_fallback_or_isolates_with_healthy_neighbor(self):
        theaters = [
            {
                "ctc_slug": "opus-mall",
                "fallback_name": "Opus Mall",
                "fallback_address": "Bridgetowne Blvd., QC",
                "fallback": {"provider": "robinsons", "branch_key": 42},
                "city": "metro-manila",
            },
            {
                "ctc_slug": "gateway-mall",
                "fallback_name": "Gateway Mall",
                "city": "metro-manila",
            },
        ]
        corrupt_opus = {
            "status": True,
            "theater": {"name": "Opus Mall", "address": "QC"},
            "now_showing": [],
            "schedules": None,
        }
        healthy_gateway = {
            "theater": {"name": "Gateway Mall", "address": "Cubao"},
            "now_showing": [{"movieId": 1, "title": "Gateway Film", "mtrcb_rating": "G", "running_time": "1 hr 30 min"}],
            "schedules": [{"movieId": 1, "date": self.date, "theaterName": "Cinema 1", "showtimes": ["2:00 PM"]}],
        }
        fb_payload = (
            "Robinsons Movieworld",
            {
                "rmw-0": {
                    "raw_title": "Recovered Film",
                    "rating": "PG",
                    "runtime": "1 hr 55 min",
                    "cinema_rows": [("Cinema 1", ["6:30 PM"])],
                }
            },
        )

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(
                    builder,
                    "fetch_ctc",
                    side_effect=lambda slug, date: corrupt_opus if slug == "opus-mall" else healthy_gateway,
                ), \
                patch.object(builder, "fetch_fallback", return_value=fb_payload) as mock_fb, \
                patch.object(builder, "imdb_lookup", return_value=None):
            recovered = builder.build(self.date)

        mock_fb.assert_called_once()
        self.assertIn("Schedule via Robinsons Movieworld (ClickTheCity unavailable).", recovered)
        self.assertIn('data-label="Movie">Recovered Film</td>', recovered)
        self.assertIn('data-label="Movie">Gateway Film</td>', recovered)

        with patch.object(builder, "THEATERS", theaters), \
                patch.object(
                    builder,
                    "fetch_ctc",
                    side_effect=lambda slug, date: corrupt_opus if slug == "opus-mall" else healthy_gateway,
                ), \
                patch.object(builder, "fetch_fallback", return_value=None), \
                patch.object(builder, "imdb_lookup", return_value=None):
            isolated = builder.build(self.date)

        self.assertIn('theater-error" data-theater="Opus Mall" data-city="metro-manila"', isolated)
        self.assertIn("Could not load schedule for <strong>Opus Mall</strong> today", isolated)
        self.assertIn('data-label="Movie">Gateway Film</td>', isolated)

    def test_null_now_showing_with_usable_schedule_keeps_primary_without_fallback(self):
        theaters = [{
            "ctc_slug": "opus-mall",
            "fallback_name": "Opus Mall",
            "fallback_address": "Bridgetowne QC",
            "fallback": {"provider": "robinsons", "branch_key": 42},
            "city": "metro-manila",
        }]
        null_movies_ctc = {
            "status": True,
            "theater": {"name": "Opus Mall", "address": "QC"},
            "now_showing": None,
            "schedules": [{
                "date": self.date,
                "movieId": 1,
                "theaterName": "Cinema 1",
                "showtimes": ["5:00 PM"],
            }],
        }
        with patch.object(builder, "THEATERS", theaters), \
                patch.object(builder, "fetch_ctc", return_value=null_movies_ctc), \
                patch.object(builder, "fetch_fallback", return_value=None) as mock_fb, \
                patch.object(builder, "imdb_lookup", return_value=None):
            output = builder.build(self.date)

        mock_fb.assert_not_called()
        self.assertNotIn("theater-error", output)
        self.assertNotIn("fallback-note", output)
        self.assertIn('data-label="Movie">Movie #1</td>', output)
        self.assertIn('data-label="Showtimes">5:00 PM</td>', output)


if __name__ == "__main__":
    unittest.main()
