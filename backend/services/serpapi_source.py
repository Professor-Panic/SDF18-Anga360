"""Primary source: SerpApi's Google Flights API (https://serpapi.com/google-flights-api).

SerpApi runs the Google Flights lookup from its own infrastructure, so it doesn't carry our
server's IP reputation the way scraping Google directly (fast_flights_source) does — that's
what makes it reliable to call from Render/Vercel. Its response is already almost exactly the
shape the frontend expects (src/api/flights.js: mapSerpFlights), so this module barely needs
to reshape anything; flight_service.py tries this first and falls back to fast_flights_source
on any failure (missing/invalid key, quota exceeded, no results, network error...).

Round trips: like fast_flights_source, we ask for the whole round trip priced up front
(type=1 with both dates), then run a plain one-way search for the way back so the frontend
has return-leg options to pair with each outbound (src/api/flights.js: mapSerpFlights).
"""
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlencode

from services.http_client import request_json

SERPAPI_URL = "https://serpapi.com/search.json"
TRAVEL_CLASS = {"economy": 1, "premium": 2, "business": 3, "first": 4}


class SerpApiUnavailable(Exception):
    """No key configured, or SerpApi didn't give us usable flights. flight_service.py
    catches this (and anything else this module raises) and falls back to fast-flights."""


def _booking_url(origin, destination, outbound_date, return_date, currency):
    text = f"Flights from {origin} to {destination} on {outbound_date}"
    if return_date:
        text += f" through {return_date}"
    return f"https://www.google.com/travel/flights?q={quote(text)}&curr={currency}"


def _call(params):
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        raise SerpApiUnavailable("SERPAPI_KEY is not set")
    query = urlencode({**params, "engine": "google_flights", "api_key": key})
    return request_json(f"{SERPAPI_URL}?{query}")


def _reshape(raw, currency):
    if raw.get("error"):
        raise SerpApiUnavailable(raw["error"])
    best = raw.get("best_flights") or []
    other = raw.get("other_flights") or []
    if not best and not other:
        raise SerpApiUnavailable("SerpApi returned no flights for this route")
    return {
        "search_parameters": {"currency": currency},
        "best_flights": best,
        "other_flights": other,
        "source": "serpapi",
    }


def search(origin, destination, outbound_date, return_date=None, cabin="economy", currency="USD"):
    o, d = origin.upper(), destination.upper()
    travel_class = TRAVEL_CLASS.get(cabin, 1)
    base = {
        "hl": "en",
        "adults": 1,
        "travel_class": travel_class,
        "currency": currency,
    }

    out_params = {**base, "departure_id": o, "arrival_id": d, "outbound_date": outbound_date}
    if return_date:
        out_params.update(type=1, return_date=return_date)
    else:
        out_params.update(type=2)

    if not return_date:
        data = _reshape(_call(out_params), currency)
    else:
        back_params = {
            **base, "departure_id": d, "arrival_id": o,
            "outbound_date": return_date, "type": 2,
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            out_job = pool.submit(_call, out_params)
            back_job = pool.submit(_call, back_params)
            data = _reshape(out_job.result(), currency)  # an outbound failure fails the whole search
            try:
                data["return_flights"] = _reshape(back_job.result(), currency)["other_flights"]
            except Exception as e:  # the outbound flights are still worth showing
                print("SerpApi return-leg search error:", e)
                data["return_flights"] = []

    data["booking_url"] = _booking_url(o, d, outbound_date, return_date, currency)
    return data
