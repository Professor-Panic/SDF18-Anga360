from services import fast_flights_source, serpapi_source


def get_live_flights(origin, destination, outbound_date, return_date=None,
                     cabin="economy", currency="USD"):
    # SerpApi first: it runs the Google Flights lookup from its own infrastructure, so it
    # isn't hit by the IP-reputation blocking that makes fast_flights_source unreliable when
    # this backend is deployed (vs. running locally). Any failure here -- no/invalid key,
    # quota exceeded, no results, network error -- falls back to the free scraper below.
    try:
        return serpapi_source.search(origin, destination, outbound_date,
                                     return_date, cabin, currency)
    except Exception as e:
        print("SerpApi search failed, falling back to fast-flights:", e)

    return fast_flights_source.search(origin, destination, outbound_date,
                                      return_date, cabin, currency)
