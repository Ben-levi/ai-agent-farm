"""One POST helper for every provider: JSON in, JSON out, retry on rate limits and overload.

Returns (json, quirks). Quirks are things worth counting in the model league, e.g. 'http429_retry'.
Failures raise APIError, which keeps the HTTP status so adapters can react to it (a 400 on an optional field).
"""
import json
import time
import urllib.error
import urllib.request

RETRY_CODES = (429, 500, 502, 503, 529)


class APIError(RuntimeError):
    def __init__(self, status, body):
        self.status, self.body = status, body
        super().__init__(f"API {status}: {body[:500]}" if status else f"network error: {body[:500]}")

    def short(self, n=160):
        try:
            msg = json.loads(self.body).get("error", {})
            msg = msg.get("message", "") if isinstance(msg, dict) else str(msg)
        except (ValueError, AttributeError):
            msg = self.body
        return f"{self.status} {msg}"[:n]


def post_json(url, headers, body, timeout=180, retries=4):
    data = json.dumps(body).encode()
    quirks = []
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r), quirks
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:2000]
            if e.code in RETRY_CODES and attempt < retries:
                try:
                    wait = float(e.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = wait or 2 ** (attempt + 1)
                quirks.append(f"http{e.code}_retry")
                time.sleep(min(wait, 60))
                continue
            raise APIError(e.code, detail) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < retries:
                quirks.append("network_retry")
                time.sleep(2 ** (attempt + 1))
                continue
            raise APIError(None, str(e)) from None
