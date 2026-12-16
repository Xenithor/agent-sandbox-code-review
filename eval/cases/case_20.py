"""带重试的 HTTP 拉取。"""
import time

MAX_RETRIES = 3


def fetch(client, url):
    attempt = 0
    while attempt < MAX_RETRIES:
        try:
            return client.get(url)
        except Exception:
            attempt += 1
            time.sleep(1)

    return None


def fetch_many(client, urls):
    results = {}
    for url in urls:
        results[url] = fetch(client, url)
    return results
