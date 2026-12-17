#!/usr/bin/env python3
"""Generate recorded-shape fixtures for every source. Stdlib only, deterministic (fixed seed).

The JSON is SYNTHETIC but follows each provider's documented response format:
  SerpApi Google Flights ......... https://serpapi.com/google-flights-api
  SerpApi price insights .......... https://serpapi.com/google-flights-price-insights
  SerpApi Google Flights Calendar . https://serpapi.com/google-flights-calendar-api
  Travelpayouts Data API v3 ....... https://support.travelpayouts.com/hc/en-us/articles/203956163
  Duffel offer requests (v2) ...... https://duffel.com/docs/api/offer-requests

Each fixture file is {"meta": {...request...}, "payload": {...provider response...}}.
scripts/replay_fixtures.py wraps it into a fares.raw event. Files under
tests/fixtures/malformed/ are deliberately broken and must end up in fares.dlq.

Usage: python3 scripts/make_fixtures.py [--days N]   (default 30 daily SerpApi fetches per watch)
"""
from __future__ import annotations

import argparse
import json
import math
import random
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
BASE_CURRENCY = "BRL"
FETCH_START = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)  # 09:00 in São Paulo

TZ = {
    "GRU": "America/Sao_Paulo", "CNF": "America/Sao_Paulo", "GIG": "America/Sao_Paulo",
    "LIS": "Europe/Lisbon", "MAD": "Europe/Madrid", "FCO": "Europe/Rome", "CDG": "Europe/Paris",
    "PVG": "Asia/Shanghai", "DOH": "Asia/Qatar", "DXB": "Asia/Dubai", "ADD": "Africa/Addis_Ababa",
    "FRA": "Europe/Berlin", "IST": "Europe/Istanbul", "AMS": "Europe/Amsterdam",
}
NAMES = {
    "GRU": "São Paulo/Guarulhos International Airport", "CNF": "Belo Horizonte International Airport",
    "GIG": "Rio de Janeiro/Galeão International Airport", "LIS": "Humberto Delgado Airport",
    "MAD": "Adolfo Suárez Madrid–Barajas Airport", "FCO": "Leonardo da Vinci International Airport",
    "CDG": "Paris Charles de Gaulle Airport", "PVG": "Shanghai Pudong International Airport",
    "DOH": "Hamad International Airport", "DXB": "Dubai International Airport",
    "ADD": "Addis Ababa Bole International Airport", "FRA": "Frankfurt Airport",
    "IST": "Istanbul Airport", "AMS": "Amsterdam Airport Schiphol",
}
AIRLINES = {"TP": "TAP Air Portugal", "LA": "LATAM", "IB": "Iberia", "UX": "Air Europa", "AZ": "ITA Airways",
            "AF": "Air France", "KL": "KLM", "QR": "Qatar Airways", "EK": "Emirates", "ET": "Ethiopian",
            "LH": "Lufthansa", "TK": "Turkish Airlines", "G3": "GOL", "AD": "Azul"}

# watch_id -> destination, base one-way price (BRL), candidate day, trend shape
WATCHES = {
    1: ("LIS", 3900, date(2027, 8, 18), "drop"),     # sharp drop mid-period -> BUY
    2: ("MAD", 4100, date(2027, 8, 24), "flat"),
    3: ("FCO", 4400, date(2027, 9, 8), "flat"),
    4: ("CDG", 4300, date(2027, 8, 31), "falling"),
    5: ("PVG", 6600, date(2027, 9, 14), "rising"),   # rising, above typical -> WAIT
}
ORIGIN_FACTOR = {"GRU": 1.00, "GIG": 1.06, "CNF": 1.12}
# Itinerary templates per destination: (origin, [(carrier, flight_no, from, to, dep_hhmm, minutes)], layover minutes)
ITINERARIES = {
    "LIS": [("GRU", [("TP", "82", "GRU", "LIS", "16:05", 610)]),
            ("GRU", [("LA", "8146", "GRU", "LIS", "23:30", 600)]),
            ("GIG", [("TP", "74", "GIG", "LIS", "21:35", 580)]),
            ("CNF", [("TP", "102", "CNF", "LIS", "18:40", 590)]),
            ("CNF", [("AD", "4402", "CNF", "GRU", "10:10", 75), ("TP", "82", "GRU", "LIS", "16:05", 610)]),
            ("GIG", [("LA", "3311", "GIG", "GRU", "06:00", 65), ("LA", "8146", "GRU", "LIS", "23:30", 600)])],
    "MAD": [("GRU", [("IB", "6826", "GRU", "MAD", "15:20", 640)]),
            ("GRU", [("UX", "58", "GRU", "MAD", "23:55", 645)]),
            ("GIG", [("TP", "74", "GIG", "LIS", "21:35", 580), ("TP", "1026", "LIS", "MAD", "13:30", 75)]),
            ("CNF", [("TP", "102", "CNF", "LIS", "18:40", 590), ("TP", "1026", "LIS", "MAD", "13:30", 75)]),
            ("GIG", [("LA", "3311", "GIG", "GRU", "06:00", 65), ("IB", "6826", "GRU", "MAD", "15:20", 640)])],
    "FCO": [("GRU", [("AZ", "675", "GRU", "FCO", "17:55", 705)]),
            ("GRU", [("LA", "8072", "GRU", "FCO", "22:40", 700)]),
            ("GIG", [("AF", "443", "GIG", "CDG", "23:15", 655), ("AF", "1004", "CDG", "FCO", "13:45", 125)]),
            ("CNF", [("TP", "102", "CNF", "LIS", "18:40", 590), ("TP", "838", "LIS", "FCO", "12:05", 190)]),
            ("GIG", [("TP", "74", "GIG", "LIS", "21:35", 580), ("TP", "838", "LIS", "FCO", "12:05", 190)])],
    "CDG": [("GRU", [("AF", "457", "GRU", "CDG", "18:30", 690)]),
            ("GIG", [("AF", "443", "GIG", "CDG", "23:15", 655)]),
            ("GRU", [("LA", "8112", "GRU", "CDG", "23:50", 685)]),
            ("CNF", [("AD", "4402", "CNF", "GRU", "10:10", 75), ("AF", "457", "GRU", "CDG", "18:30", 690)]),
            ("CNF", [("TP", "102", "CNF", "LIS", "18:40", 590), ("TP", "432", "LIS", "CDG", "12:40", 150)])],
    "PVG": [("GRU", [("QR", "774", "GRU", "DOH", "01:35", 840), ("QR", "870", "DOH", "PVG", "02:10", 545)]),
            ("GRU", [("EK", "262", "GRU", "DXB", "01:25", 870), ("EK", "304", "DXB", "PVG", "03:20", 520)]),
            ("GRU", [("ET", "507", "GRU", "ADD", "22:50", 755), ("ET", "684", "ADD", "PVG", "23:55", 640)]),
            ("GIG", [("LH", "501", "GIG", "FRA", "17:15", 690), ("LH", "728", "FRA", "PVG", "13:40", 715)]),
            ("CNF", [("AD", "4402", "CNF", "GRU", "10:10", 75), ("QR", "774", "GRU", "DOH", "01:35", 840), ("QR", "870", "DOH", "PVG", "02:10", 545)]),
            ("GRU", [("TK", "16", "GRU", "IST", "18:55", 790), ("TK", "26", "IST", "PVG", "01:50", 620)])],
}
AIRLINE_FACTOR = {"TP": 0.98, "LA": 1.0, "IB": 1.03, "UX": 0.96, "AZ": 1.04, "AF": 1.06, "QR": 1.02,
                  "EK": 1.05, "ET": 0.92, "LH": 1.08, "TK": 0.95, "AD": 1.0, "G3": 1.0}


def hour_factor(h: int) -> float:
    # Red-eye and late-night departures are cheaper; mid-afternoon is priciest.
    return {0: 0.93, 1: 0.92, 2: 0.93, 6: 0.97, 10: 1.0, 15: 1.05, 16: 1.06, 17: 1.05, 18: 1.04,
            21: 0.98, 22: 0.96, 23: 0.95}.get(h, 1.0)


def dow_factor(d: date) -> float:
    return {0: 1.02, 1: 0.94, 2: 0.95, 3: 1.0, 4: 1.08, 5: 1.03, 6: 1.06}[d.weekday()]


def trend(shape: str, day: int) -> float:
    if shape == "drop":
        return 1.06 if day < 26 else 0.88   # sharp drop in the last days of the fixture period
    if shape == "falling":
        return min(1.30, 1.04 - 0.008 * day)
    if shape == "rising":
        return max(0.75, 1.00 + 0.022 * day)   # floor: history reaches 60 days back, a price stays positive
    return 1.0 + 0.01 * math.sin(day)


def money(x: float) -> int:
    return int(round(x / 10.0) * 10)


def leg_times(dep_day: date, legs, day_shift_on_connection=True):
    """Return [(leg, dep_dt_local, arr_dt_local)] with real time zones."""
    out = []
    cur_day = dep_day
    prev_arr_utc = None
    for carrier, fno, frm, to, hhmm, minutes in legs:
        h, m = map(int, hhmm.split(":"))
        dep_local = datetime(cur_day.year, cur_day.month, cur_day.day, h, m, tzinfo=ZoneInfo(TZ[frm]))
        if prev_arr_utc is not None:
            while dep_local.astimezone(timezone.utc) < prev_arr_utc + timedelta(minutes=60):
                dep_local += timedelta(days=1)
        arr_utc = dep_local.astimezone(timezone.utc) + timedelta(minutes=minutes)
        out.append(((carrier, fno, frm, to, hhmm, minutes), dep_local, arr_utc.astimezone(ZoneInfo(TZ[to]))))
        prev_arr_utc = arr_utc
        cur_day = arr_utc.astimezone(ZoneInfo(TZ[to])).date()
    return out


def itinerary_price(rng, base, shape, day, origin, legs_t, dep_day) -> int:
    first = legs_t[0]
    dep_hour = first[1].hour
    stops = len(legs_t) - 1
    carriers = [leg[0][0] for leg in legs_t]
    main = max(carriers, key=lambda c: AIRLINE_FACTOR.get(c, 1.0))
    p = (base * ORIGIN_FACTOR[origin] * hour_factor(dep_hour) * dow_factor(dep_day)
         * AIRLINE_FACTOR.get(main, 1.0) * (1 - 0.06 * stops) * trend(shape, day) * rng.uniform(0.98, 1.02))
    return money(p)


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def serpapi_flights(rng, watch_id, day, fetched_at):
    dest, base, dep_day, shape = WATCHES[watch_id]
    results = []
    for origin, legs in ITINERARIES[dest]:
        lt = leg_times(dep_day, legs)
        price = itinerary_price(rng, base, shape, day, origin, lt, dep_day)
        flights, layovers = [], []
        for i, ((carrier, fno, frm, to, _, minutes), dep, arr) in enumerate(lt):
            flights.append({
                "departure_airport": {"name": NAMES[frm], "id": frm, "time": fmt(dep)},
                "arrival_airport": {"name": NAMES[to], "id": to, "time": fmt(arr)},
                "duration": minutes, "airplane": rng.choice(["Airbus A330neo", "Boeing 787-9", "Airbus A350-900", "Boeing 777-300ER", "Airbus A321neo"]),
                "airline": AIRLINES[carrier], "airline_logo": f"https://www.gstatic.com/flights/airline_logos/70px/{carrier}.png",
                "travel_class": "Economy", "flight_number": f"{carrier} {fno}", "legroom": "31 in",
                "extensions": ["Average legroom (31 in)", "In-seat USB outlet", "Carbon emissions estimate: 512 kg"],
                **({"overnight": True} if arr.date() > dep.date() else {}),
            })
            if i > 0:
                prev_arr = lt[i - 1][2]
                lay = int((dep.astimezone(timezone.utc) - prev_arr.astimezone(timezone.utc)).total_seconds() // 60)
                layovers.append({"duration": lay, "name": NAMES[frm], "id": frm, **({"overnight": True} if lay > 480 else {})})
        total = int((lt[-1][2].astimezone(timezone.utc) - lt[0][1].astimezone(timezone.utc)).total_seconds() // 60)
        item = {"flights": flights, "total_duration": total,
                "carbon_emissions": {"this_flight": 512000, "typical_for_this_route": 540000, "difference_percent": -5},
                "price": price, "type": "One way", "airline_logo": flights[0]["airline_logo"],
                "booking_token": f"WyJDalJJ{watch_id}{day}{len(results)}"}
        if layovers:
            item["layovers"] = layovers
        results.append(item)
    results.sort(key=lambda r: r["price"])
    best, other = results[:2], results[2:]
    lowest = best[0]["price"]
    typical = [money(base * 0.90), money(base * 1.12)]
    level = "low" if lowest < typical[0] else ("high" if lowest > typical[1] else "typical")
    history = []
    for back in range(60, 0, -1):
        t = fetched_at - timedelta(days=back)
        hist_day = day - back
        hp = money(base * 0.97 * trend(shape, max(hist_day, -60)) * (1 + 0.03 * math.sin(back / 5.0)))
        history.append([int(t.replace(hour=0, minute=0, second=0).timestamp()), hp])
    history.append([int(fetched_at.replace(hour=0, minute=0, second=0).timestamp()), lowest])
    created = fetched_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    sid = f"6750{watch_id:02d}{day:03d}f1e2d3c4b5a6"
    origins = "GRU,CNF,GIG"
    return {
        "search_metadata": {"id": sid, "status": "Success",
                            "json_endpoint": f"https://serpapi.com/searches/{sid[:12]}/{sid}.json",
                            "created_at": created, "processed_at": created,
                            "google_flights_url": f"https://www.google.com/travel/flights?hl=en&gl=br&curr={BASE_CURRENCY}",
                            "raw_html_file": f"https://serpapi.com/searches/{sid[:12]}/{sid}.html",
                            "prettify_html_file": f"https://serpapi.com/searches/{sid[:12]}/{sid}.prettify",
                            "total_time_taken": round(rng.uniform(2.1, 4.8), 2)},
        "search_parameters": {"engine": "google_flights", "hl": "en", "gl": "br", "type": "2",
                              "departure_id": origins, "arrival_id": dest,
                              "outbound_date": dep_day.isoformat(), "currency": BASE_CURRENCY},
        "best_flights": best, "other_flights": other,
        "price_insights": {"lowest_price": lowest, "price_level": level,
                           "typical_price_range": typical, "price_history": history},
        "airports": [{"departure": [{"airport": {"id": o, "name": NAMES[o]}, "city": NAMES[o].split("/")[0], "country": "Brazil", "country_code": "BR"} for o in origins.split(",")],
                      "arrival": [{"airport": {"id": dest, "name": NAMES[dest]}}]}],
    }


def serpapi_calendar(rng, watch_id, fetched_at):
    dest, base, best_day, _ = WATCHES[watch_id]
    start, end = date(2027, 8, 1), date(2027, 11, 28)
    prices = []
    d = start
    while d <= end:
        season = 1.10 if d.month == 8 and d.day < 15 else (0.97 if d.month in (9, 10) else 1.0)
        p = money(base * season * dow_factor(d) * rng.uniform(0.99, 1.06))
        if d == best_day:
            p = money(base * 0.86)
        prices.append({"outbound_date": d.isoformat(), "price": p})
        d += timedelta(days=1)
    low = min(x["price"] for x in prices)
    for x in prices:
        x["low_price"] = x["price"] <= low * 1.05
    sid = f"6750c{watch_id:02d}a1b2c3d4e5f6a7b8"
    return {"search_metadata": {"id": sid, "status": "Success",
                                "created_at": fetched_at.strftime("%Y-%m-%d %H:%M:%S UTC")},
            "search_parameters": {"engine": "google_flights_calendar", "departure_id": "GRU", "arrival_id": dest,
                                  "type": "2", "date_range_start": start.isoformat(), "date_range_end": end.isoformat(),
                                  "currency": BASE_CURRENCY},
            "prices": prices}


def tp_offer(rng, origin, dest, dep_dt: datetime, price, carrier, fno, transfers, duration):
    return {"origin": {"GRU": "SAO", "CNF": "BHZ", "GIG": "RIO"}[origin], "destination": {"LIS": "LIS", "MAD": "MAD", "FCO": "ROM", "CDG": "PAR", "PVG": "SHA"}[dest],
            "origin_airport": origin, "destination_airport": dest, "price": price, "airline": carrier,
            "flight_number": fno, "departure_at": dep_dt.isoformat(timespec="seconds"), "return_at": "",
            "transfers": transfers, "return_transfers": 0, "duration": duration, "duration_to": duration, "duration_back": 0,
            "link": f"/search/{origin}{dep_dt:%d%m}{dest}1?t={carrier}{int(dep_dt.timestamp())}"}


def tp_payloads(rng, watch_id, origin):
    dest, base, best_day, _ = WATCHES[watch_id]
    month = best_day.strftime("%Y-%m")
    grouped = {}
    d = best_day.replace(day=1)
    while d.strftime("%Y-%m") == month:
        if rng.random() < 0.55 or d == best_day:  # cached data is sparse
            legs = rng.choice([t for t in ITINERARIES[dest] if t[0] == origin] or ITINERARIES[dest])[1]
            lt = leg_times(d, legs)
            p = itinerary_price(rng, base, "flat", 0, origin, lt, d)
            if d == best_day:
                p = money(p * 0.9)
            carrier, fno = legs[0][0], legs[0][1]
            grouped[d.isoformat()] = tp_offer(rng, origin, dest, lt[0][1], p, carrier, fno, len(lt) - 1,
                                              int((lt[-1][2] - lt[0][1]).total_seconds() // 60))
        d += timedelta(days=1)
    offers = []
    for _ in range(5):
        dd = best_day + timedelta(days=rng.randint(-6, 6))
        legs = rng.choice(ITINERARIES[dest])[1]
        if legs[0][2] != origin:
            continue
        lt = leg_times(dd, legs)
        p = itinerary_price(rng, base, "flat", 0, origin, lt, dd)
        offers.append(tp_offer(rng, origin, dest, lt[0][1], p, legs[0][0], legs[0][1], len(lt) - 1,
                               int((lt[-1][2] - lt[0][1]).total_seconds() // 60)))
    offers.sort(key=lambda o: o["price"])
    return month, {"success": True, "data": grouped, "currency": "brl"}, {"success": True, "data": offers, "currency": "brl"}


def duffel_payload(currency="USD", amount="812.40"):
    # Test-mode shape: Duffel's sandbox airline "Duffel Airways" (ZZ), live_mode false.
    return {"data": {"id": "orq_0000AxFixtureTest", "live_mode": False, "cabin_class": "economy",
                     "slices": [{"origin": {"iata_code": "GRU"}, "destination": {"iata_code": "LIS"}, "departure_date": "2027-08-18"}],
                     "passengers": [{"id": "pas_0000AxFixture", "type": "adult"}],
                     "offers": [{"id": "off_0000AxFixture1", "live_mode": False, "total_amount": amount, "total_currency": currency,
                                 "base_amount": "700.00", "tax_amount": "112.40",
                                 "owner": {"name": "Duffel Airways", "iata_code": "ZZ"},
                                 "slices": [{"duration": "PT10H25M", "origin": {"iata_code": "GRU"}, "destination": {"iata_code": "LIS"},
                                             "segments": [{"departing_at": "2027-08-18T21:30:00", "arriving_at": "2027-08-19T12:55:00",
                                                           "origin": {"iata_code": "GRU"}, "destination": {"iata_code": "LIS"},
                                                           "marketing_carrier": {"iata_code": "ZZ", "name": "Duffel Airways"},
                                                           "operating_carrier": {"iata_code": "ZZ", "name": "Duffel Airways"},
                                                           "marketing_carrier_flight_number": "1234"}]}]}]}}


def write(path: Path, meta: dict, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"meta": meta, "payload": payload}, ensure_ascii=False, indent=1) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    args = ap.parse_args()
    rng = random.Random(20261217)
    for sub in ("serpapi_google_flights", "serpapi_calendar", "travelpayouts", "duffel", "malformed"):
        if (ROOT / sub).exists():
            shutil.rmtree(ROOT / sub)

    discovery_days = sorted({0, max(args.days - 2, 0)})  # weekly discovery: first and latest week
    for watch_id, (dest, *_rest) in WATCHES.items():
      for dday in discovery_days:
        fetched = FETCH_START + timedelta(days=dday)
        sfx = f"_d{dday:02d}"
        write(ROOT / "serpapi_calendar" / f"w{watch_id}_{dest}{sfx}.json",
              {"source": "serpapi_google_flights", "endpoint": "/search", "watch_id": watch_id, "http_status": 200,
               "fetched_at": fetched.isoformat(),
               "params": {"engine": "google_flights_calendar", "departure_id": "GRU", "arrival_id": dest, "type": "2",
                          "date_range_start": "2027-08-01", "date_range_end": "2027-11-28", "currency": BASE_CURRENCY, "hl": "en"}},
              serpapi_calendar(rng, watch_id, fetched))
        for origin in ("GRU", "CNF", "GIG"):
            month, grouped, pfd = tp_payloads(rng, watch_id, origin)
            base_meta = {"source": "travelpayouts", "watch_id": watch_id, "http_status": 200,
                         "fetched_at": (fetched + timedelta(minutes=5)).isoformat()}
            write(ROOT / "travelpayouts" / f"grouped_w{watch_id}_{origin}{dest}{sfx}.json",
                  {**base_meta, "endpoint": "/aviasales/v3/grouped_prices",
                   "params": {"origin": origin, "destination": dest, "departure_at": month, "group_by": "departure_at",
                              "currency": "brl", "market": "br", "direct": "false"}}, grouped)
            write(ROOT / "travelpayouts" / f"pfd_w{watch_id}_{origin}{dest}{sfx}.json",
                  {**base_meta, "endpoint": "/aviasales/v3/prices_for_dates",
                   "params": {"origin": origin, "destination": dest, "departure_at": month, "one_way": "true",
                              "sorting": "price", "currency": "brl", "market": "br", "limit": 30}}, pfd)
    for watch_id, (dest, *_rest) in WATCHES.items():
        for day in range(args.days):
            f_at = FETCH_START + timedelta(days=day, hours=1)
            dep_day = WATCHES[watch_id][2]
            write(ROOT / "serpapi_google_flights" / f"w{watch_id}_{dest}_d{day:02d}.json",
                  {"source": "serpapi_google_flights", "endpoint": "/search", "watch_id": watch_id, "http_status": 200,
                   "fetched_at": f_at.isoformat(),
                   "params": {"engine": "google_flights", "departure_id": "GRU,CNF,GIG", "arrival_id": dest, "type": "2",
                              "outbound_date": dep_day.isoformat(), "currency": BASE_CURRENCY, "hl": "en", "gl": "br",
                              "stops": "0", "travel_class": "1"}},
                  serpapi_flights(rng, watch_id, day, f_at))

    write(ROOT / "duffel" / "offer_request_w1_test.json",
          {"source": "duffel", "endpoint": "/air/offer_requests", "watch_id": 1, "http_status": 201,
           "fetched_at": (FETCH_START + timedelta(minutes=10)).isoformat(), "is_test": True,
           "params": {"origin": "GRU", "destination": "LIS", "departure_date": "2027-08-18", "cabin_class": "economy",
                      "passengers": 1, "max_connections": 1}}, duffel_payload())

    # ---- malformed: each must land in fares.dlq at a different stage ----
    bad = ROOT / "malformed"
    bad.mkdir(parents=True, exist_ok=True)
    # 1. not JSON at all -> stage json_parse
    (bad / "01_not_json.raw").write_text('{"schema_version": "fares.raw.v1", "source": "serpapi_google_flights", truncated...\n')
    # 2. envelope breaks the fares.raw schema (unknown source, bad hash) -> stage schema_validation
    (bad / "02_bad_envelope.raw").write_text(json.dumps({
        "schema_version": "fares.raw.v1", "event_id": "00000000-0000-4000-8000-000000000002", "source": "kayak",
        "endpoint": "/search", "params": {}, "request_hash": "not-a-hash", "fetched_at": "2026-12-01T12:00:00+00:00",
        "watch_id": 1, "http_status": 200, "is_test": True, "payload": {},
        "producer": {"workflow": "fixture", "run_id": "00000000-0000-4000-8000-000000000000"}}) + "\n")
    # 3. valid envelope, but a SerpApi itinerary has a non-numeric price -> stage payload_shape
    p = serpapi_flights(random.Random(3), 1, 0, FETCH_START)
    p["best_flights"][0]["price"] = "cheap"
    write(bad / "03_serpapi_bad_price.json",
          {"source": "serpapi_google_flights", "endpoint": "/search", "watch_id": 1, "http_status": 200,
           "fetched_at": (FETCH_START + timedelta(hours=7)).isoformat(),
           "params": {"engine": "google_flights", "departure_id": "GRU,CNF,GIG", "arrival_id": "LIS", "type": "2",
                      "outbound_date": "2027-08-18", "currency": BASE_CURRENCY, "hl": "en", "note": "malformed"}}, p)
    # 4. Duffel offer in a currency with no fx_rate row -> stage currency
    write(bad / "04_duffel_unknown_currency.json",
          {"source": "duffel", "endpoint": "/air/offer_requests", "watch_id": 1, "http_status": 201,
           "fetched_at": (FETCH_START + timedelta(hours=8)).isoformat(), "is_test": True,
           "params": {"origin": "GRU", "destination": "LIS", "departure_date": "2027-08-18", "note": "malformed"}},
          duffel_payload(currency="XAF", amount="480000"))
    n = sum(1 for _ in ROOT.rglob("*") if _.is_file())
    print(f"wrote {n} fixture files under {ROOT}")


if __name__ == "__main__":
    main()
