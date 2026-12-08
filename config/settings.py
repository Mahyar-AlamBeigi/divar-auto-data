from copy import deepcopy
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

# Storage configuration ("postgres", "csv", or "both")
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "postgres").strip().lower()

# Reliability and monitoring settings
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RETRY_BACKOFF_SECONDS = float(os.getenv("RETRY_BACKOFF_SECONDS", "2.0"))
MONITOR_MAX_STALE_HOURS = int(os.getenv("MONITOR_MAX_STALE_HOURS", "24"))


def get_database_url() -> str:
    """Return PostgreSQL connection DSN from DATABASE_URL or PG* env vars."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url:
        return database_url

    host = os.getenv("PGHOST", "localhost")
    port = os.getenv("PGPORT", "5432")
    dbname = os.getenv("PGDATABASE", "divar_cars")
    user = os.getenv("PGUSER", "postgres")
    password = os.getenv("PGPASSWORD", "postgres")
    return f"postgresql://{user}:{password}@{host}:{port}/{dbname}"


# API endpoints
SEARCH_URL = "https://api.divar.ir/v8/postlist/w/search"
POST_URL = "https://api.divar.ir/v8/posts-v2/web/{}"

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0"
}

# Search configuration
CITY_IDS = ["1"]
CATEGORY = "light"
SOURCE_VIEW = "FILTER"

def _optional_int_env(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw or raw.lower() in {"none", "unlimited", "all"}:
        return None
    return int(raw)


# Crawl limits (None = fetch all available pages/listings)
MAX_PAGES = _optional_int_env("MAX_PAGES")
TARGET_POSTS = _optional_int_env("TARGET_POSTS")

# Live watch settings
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "60"))
WATCH_KNOWN_PAGE_STOP_THRESHOLD = int(os.getenv("WATCH_KNOWN_PAGE_STOP_THRESHOLD", "2"))

# Vehicle origins
VEHICLE_ORIGINS = {
    "domestic": "داخلی",
    "assembly": "مونتاژی",
    "foreign": "وارداتی"
}

# General passenger car search payload
SEARCH_PAYLOAD = {
    "city_ids": CITY_IDS,
    "source_view": SOURCE_VIEW,

    "pagination_data": {
        "@type": "type.googleapis.com/post_list.PaginationData",
        "page": 1,
        "layer_page": 1
    },

    "disable_recommendation": False,

    "map_state": {
        "camera_info": {
            "bbox": {}
        }
    },

    "search_data": {
        "form_data": {
            "data": {
                "category": {
                    "str": {
                        "value": CATEGORY
                    }
                }
            }
        }
    }
}


def build_search_payload(origin):
    if origin not in VEHICLE_ORIGINS:
        raise ValueError(f"Invalid vehicle origin: {origin}")

    payload = deepcopy(SEARCH_PAYLOAD)

    form_data = payload["search_data"]["form_data"]["data"]

    form_data["brand_model_manufacturer_origin"] = {
        "repeated_string": {
            "value": [origin]
        }
    }

    return payload