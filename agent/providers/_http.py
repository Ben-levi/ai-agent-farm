"""One POST helper for every provider: JSON in, JSON out, retry on rate limits.

Returns (json, quirks). Quirks are things worth counting in the model league, e.g. 'http429_retry'.
"""
import json
import time
import urllib.error
import urllib.request

RETRY_CODES = (429, 500, 502, 503, 529)


def post_json(url, headers, body, timeout=120, retries=4):
    data = json.dumps(body).encode()
    quirks = []
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r), quirks
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            if e.code in RETRY_CODES and attempt < retries:
                try:
                    wait = float(e.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = wait or 2 ** (attempt + 1)
                quirks.append(f"http{e.code}_retry")
                time.sleep(min(wait, 60))
                continue
            raise RuntimeError(f"API {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                quirks.append("network_retry")
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"network error: {e}") from None
