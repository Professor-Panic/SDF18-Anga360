import requests


class UpstreamError(Exception):

    def __init__(self, message, status=502):
        super().__init__(message)
        self.message = message
        self.status = status


class HTTPError(Exception):
    """The remote server answered with a 4xx/5xx status."""

    def __init__(self, code, url):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.url = url.split("?")[0]


def request_json(url, *, data=None, params=None, headers=None, timeout=15):
    """GET `url`, or POST `data` (sent as a form) when given, and parse the JSON reply."""
    """HTTP error statuses raise HTTPError so callers can decide what each means; network failures
    and non-JSON replies raise UpstreamError."""
    try:
        if data is not None:
            res = requests.post(url, data=data, params=params, headers=headers, timeout=timeout)
        else:
            res = requests.get(url, params=params, headers=headers, timeout=timeout)
    except requests.RequestException as e:
        raise UpstreamError("Couldn't reach the server. Try again in a moment.") from e
    if res.status_code >= 400:
        raise HTTPError(res.status_code, res.url)
    try:
        return res.json()
    except ValueError as e:
        raise UpstreamError("Wrong data provided.") from e
