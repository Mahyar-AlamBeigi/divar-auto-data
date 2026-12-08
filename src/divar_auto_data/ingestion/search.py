from copy import deepcopy
import random
import time

import requests

from config.settings import (
    HEADERS,
    MAX_RETRIES,
    REQUEST_TIMEOUT,
    RETRY_BACKOFF_SECONDS,
    SEARCH_URL,
)
from src.divar_auto_data.extraction.post_extractor import extract_posts
from src.divar_auto_data.observability.logging_config import get_logger

logger = get_logger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def create_session() -> requests.Session:
    """Create and configure a requests session with default headers."""
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


def _compute_backoff(attempt: int, base_delay: float, status_code: int | None = None) -> float:
    multiplier = 2.0 if status_code == 429 else 1.0
    jitter = random.uniform(0.0, 0.5)
    return (base_delay * attempt * multiplier) + jitter


def get_page_with_retry(
    session: requests.Session | None = None,
    payload: dict | None = None,
    retries: int = MAX_RETRIES,
    backoff_seconds: float = RETRY_BACKOFF_SECONDS,
) -> dict | None:
    """Fetch a search page with retry and exponential backoff."""
    if payload is None and isinstance(session, dict):
        payload, session = session, None

    for attempt in range(1, retries + 1):
        try:
            req_func = session.post if session else requests.post
            headers = session.headers if session else HEADERS
            response = req_func(
                SEARCH_URL,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code == 200:
                return response.json()

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < retries:
                wait_time = _compute_backoff(attempt, backoff_seconds, response.status_code)
                logger.warning(
                    "Retryable search HTTP error; backing off",
                    extra={
                        "event": "search_retry",
                        "status_code": response.status_code,
                        "attempt": attempt,
                        "retries": retries,
                        "wait_seconds": round(wait_time, 2),
                    },
                )
                time.sleep(wait_time)
                continue

            logger.error(
                "Search request failed",
                extra={
                    "event": "search_http_error",
                    "status_code": response.status_code,
                    "attempt": attempt,
                    "response_preview": response.text[:300],
                },
            )
            return None
        except requests.RequestException as exc:
            if attempt < retries:
                wait_time = _compute_backoff(attempt, backoff_seconds)
                logger.warning(
                    "Search connection error; retrying",
                    extra={
                        "event": "search_connection_retry",
                        "attempt": attempt,
                        "retries": retries,
                        "wait_seconds": round(wait_time, 2),
                        "error": str(exc),
                    },
                )
                time.sleep(wait_time)
            else:
                logger.error(
                    "Search request exhausted retries",
                    extra={
                        "event": "search_failed",
                        "attempt": attempt,
                        "error": str(exc),
                    },
                )
    return None


def get_page(payload: dict, session: requests.Session | None = None) -> dict | None:
    """Fetch a single search page from Divar API using retry logic."""
    return get_page_with_retry(session=session, payload=payload)


def iter_all_posts(
    first_payload: dict,
    max_pages: int | None = None,
    target_posts: int | None = None,
    session: requests.Session | None = None,
    known_tokens: set[str] | None = None,
    stop_after_known_pages: int | None = None,
):
    """Generator that yields unique posts page by page (unlimited when max_pages/target_posts are None)."""
    payload = deepcopy(first_payload)
    seen_tokens = set()
    total_yielded = 0
    consecutive_known_pages = 0

    owns_session = session is None
    active_session = create_session() if owns_session else session

    try:
        page = 0
        while max_pages is None or page < max_pages:
            logger.info(
                "Fetching search page",
                extra={"event": "search_page_start", "page": page + 1},
            )
            data = get_page(payload, session=active_session)
            if data is None:
                logger.warning(
                    "Stopping pagination because page fetch returned None",
                    extra={"event": "search_page_empty", "page": page + 1},
                )
                break

            posts = extract_posts(data)
            if not posts:
                logger.info(
                    "No posts returned on search page; stopping pagination",
                    extra={"event": "search_page_no_posts", "page": page + 1},
                )
                break

            new_posts = []
            unseen_in_db_count = 0
            for post in posts:
                token = post["token"]
                if token not in seen_tokens:
                    seen_tokens.add(token)
                    new_posts.append(post)
                    if known_tokens is None or token not in known_tokens:
                        unseen_in_db_count += 1

            total_yielded += len(new_posts)
            logger.info(
                "Fetched search page",
                extra={
                    "event": "search_page_done",
                    "page": page + 1,
                    "posts_in_page": len(posts),
                    "new_posts": len(new_posts),
                    "unseen_in_db": unseen_in_db_count,
                    "total_unique_posts": total_yielded,
                },
            )

            for post in new_posts:
                yield post

            if known_tokens is not None and stop_after_known_pages is not None:
                if unseen_in_db_count == 0:
                    consecutive_known_pages += 1
                    if consecutive_known_pages >= stop_after_known_pages:
                        logger.info(
                            "Reached consecutive known pages threshold; stopping incremental scan",
                            extra={
                                "event": "search_known_threshold_reached",
                                "consecutive_known_pages": consecutive_known_pages,
                            },
                        )
                        break
                else:
                    consecutive_known_pages = 0

            if target_posts is not None and total_yielded >= target_posts:
                logger.info(
                    "Target post count reached",
                    extra={"event": "search_target_reached", "total_unique_posts": total_yielded},
                )
                break

            pagination = data.get("pagination")
            if not pagination or not pagination.get("has_next_page", False):
                logger.info("No more search pages", extra={"event": "search_completed"})
                break

            next_pagination = pagination.get("data")
            if not next_pagination:
                logger.warning(
                    "Pagination next data missing",
                    extra={"event": "search_pagination_missing", "page": page + 1},
                )
                break

            payload["pagination_data"] = next_pagination
            page += 1
            time.sleep(1)
    finally:
        if owns_session:
            active_session.close()


def get_all_posts(
    first_payload: dict,
    max_pages: int | None = None,
    target_posts: int | None = None,
    session: requests.Session | None = None,
    known_tokens: set[str] | None = None,
    stop_after_known_pages: int | None = None,
) -> list[dict]:
    """Collect all unique posts up to optional max_pages/target_posts limits."""
    return list(
        iter_all_posts(
            first_payload,
            max_pages=max_pages,
            target_posts=target_posts,
            session=session,
            known_tokens=known_tokens,
            stop_after_known_pages=stop_after_known_pages,
        )
    )
