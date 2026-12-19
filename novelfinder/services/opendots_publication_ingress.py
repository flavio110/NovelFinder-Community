"""Read all paginated OpenDots events into the durable publication queue."""
from __future__ import annotations
import json
import urllib.request
from novelfinder.services.opendots_publication_queue import PublicationQueue, enqueue_opendots_event

class _RejectRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_local_json(url: str) -> dict:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _RejectRedirectHandler,
    )
    with opener.open(url, timeout=5) as response:
        return json.load(response)


def sync_events(queue: PublicationQueue, *, url: str = "http://127.0.0.1:8765", fetch=None) -> dict:
    if url.rstrip("/") != "http://127.0.0.1:8765":
        raise ValueError("ONLY_LOCAL_OPENDOTS_ALLOWED")
    def read(path):
        return _read_local_json(url + path)
    fetch = fetch or read
    accepted, ignored = [], 0
    cursor = None
    seen = set()
    for _ in range(1000):
        endpoint = "/api/events" if cursor is None else "/api/events?before=" + str(cursor)
        stream = fetch(endpoint)
        if not isinstance(stream, dict) or not isinstance(stream.get("events"), list):
            raise ValueError("EVENT_PAGE_INVALID")
        for item in stream["events"]:
            if not isinstance(item, dict):
                raise ValueError("EVENT_ROW_INVALID")
            if item.get("type") != "input.publication_requested":
                ignored += 1
                continue
            event_id = item.get("id")
            if not isinstance(event_id, str) or not event_id or not all(
                c.isalnum() or c in "-_" for c in event_id
            ):
                raise ValueError("EVENT_ID_INVALID")
            detail = fetch("/api/events/" + event_id)
            envelope = detail.get("event") or {}
            if envelope.get("id") != event_id:
                raise ValueError("EVENT_ID_MISMATCH")
            accepted.append(enqueue_opendots_event(queue, envelope))
        next_cursor = stream.get("next_before")
        if next_cursor is None:
            return {"queued_or_duplicates": accepted, "ignored": ignored}
        if type(next_cursor) is not int or next_cursor <= 0 or next_cursor in seen:
            raise ValueError("EVENT_PAGINATION_INVALID")
        seen.add(next_cursor)
        cursor = next_cursor
    raise ValueError("EVENT_PAGINATION_LIMIT")
