import random
import time

import requests

from config.settings import (
    HEADERS,
    MAX_RETRIES,
    POST_URL,
    REQUEST_TIMEOUT,
    RETRY_BACKOFF_SECONDS,
)
from src.divar_auto_data.extraction.detail_extractor import extract_details
from src.divar_auto_data.ingestion.search import create_session
from src.divar_auto_data.observability.logging_config import get_logger

logger = get_logger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def get_post_details_with_retry(
    session: requests.Session | None,
    token: str,
    retries: int = MAX_RETRIES,
    backoff_seconds: float = RETRY_BACKOFF_SECONDS,
) -> dict | None:
    """Fetch post details using an active session with retry and backoff."""
    url = POST_URL.format(token)
    for attempt in range(1, retries + 1):
        try:
            if session is not None:
                response = session.get(url, timeout=REQUEST_TIMEOUT)
            else:
                response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)

            if response.status_code == 200:
                return response.json()

            if response.status_code in {404, 410}:
                logger.info(
                    "Listing no longer available",
                    extra={
                        "event": "detail_not_found",
                        "token": token,
                        "status_code": response.status_code,
                    },
                )
                return None

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < retries:
                multiplier = 2.0 if response.status_code == 429 else 1.0
                wait_time = (backoff_seconds * attempt * multiplier) + random.uniform(0.0, 0.5)
                logger.warning(
                    "Retryable detail HTTP error; backing off",
                    extra={
                        "event": "detail_retry",
                        "token": token,
                        "status_code": response.status_code,
                        "attempt": attempt,
                        "wait_seconds": round(wait_time, 2),
                    },
                )
                time.sleep(wait_time)
                continue

            logger.error(
                "Post detail HTTP error",
                extra={
                    "event": "detail_http_error",
                    "token": token,
                    "status_code": response.status_code,
                    "attempt": attempt,
                },
            )
            return None
        except requests.RequestException as exc:
            if attempt < retries:
                wait_time = (backoff_seconds * attempt) + random.uniform(0.0, 0.5)
                logger.warning(
                    "Detail request connection error; retrying",
                    extra={
                        "event": "detail_connection_retry",
                        "token": token,
                        "attempt": attempt,
                        "wait_seconds": round(wait_time, 2),
                        "error": str(exc),
                    },
                )
                time.sleep(wait_time)
            else:
                logger.error(
                    "Post detail request exhausted retries",
                    extra={
                        "event": "detail_failed",
                        "token": token,
                        "attempt": attempt,
                        "error": str(exc),
                    },
                )
    return None


def get_post_details(token: str, session: requests.Session | None = None) -> dict | None:
    """Fetch post details by token from Divar API with retry handling."""
    return get_post_details_with_retry(session=session, token=token)


def get_all_details(
    posts,
    origin=None,
    session: requests.Session | None = None,
    stats: dict | None = None,
):
    """Extract details for all posts with error isolation per listing."""
    results = []
    failed_tokens = []

    owns_session = session is None
    active_session = create_session() if owns_session else session

    try:
        for post in posts:
            token = post["token"]
            try:
                data = get_post_details(token, session=active_session)
                if data is None:
                    failed_tokens.append(token)
                    continue

                details = extract_details(data)

                price_val = details.get("price_detail") or post.get("price_search")
                mileage_val = details.get("mileage") or post.get("mileage_search")

                row = {
                    "token": token,
                    "origin": origin,
                    "title": post.get("title"),
                    "price": price_val,
                    "location": post.get("location"),
                    "image_count": post.get("image_count"),
                    "brand": details.get("brand"),
                    "model": details.get("model"),
                    "variant": details.get("variant"),
                    "breadcrumb": details.get("breadcrumb"),
                    "mileage": mileage_val,
                    "production_year": details.get("production_year"),
                    "color": details.get("color"),
                    "engine": details.get("engine"),
                    "chassis": details.get("chassis"),
                    "body": details.get("body"),
                    "gearbox": details.get("gearbox"),
                }

                results.append(row)
            except Exception as exc:
                failed_tokens.append(token)
                logger.exception(
                    "Unexpected error processing post details",
                    extra={"event": "detail_processing_error", "token": token, "error": str(exc)},
                )
            finally:
                time.sleep(0.1)
    finally:
        if owns_session:
            active_session.close()

    if stats is not None:
        stats["requested"] = stats.get("requested", 0) + len(posts)
        stats["succeeded"] = stats.get("succeeded", 0) + len(results)
        stats["failed"] = stats.get("failed", 0) + len(failed_tokens)

    logger.info(
        "Completed detail extraction",
        extra={
            "event": "detail_batch_done",
            "origin": origin,
            "requested": len(posts),
            "succeeded": len(results),
            "failed": len(failed_tokens),
        },
    )
    return results
