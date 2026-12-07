import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

import backoff
from facebook_business.api import Cursor, FacebookAdsApi
from facebook_business.exceptions import FacebookRequestError

# Setup backoff logging
logging.getLogger("backoff").addHandler(logging.StreamHandler())


INTERVAL = 5 * 60

# Bounded, not infinite: one Graph call stuck on a retryable error would
# otherwise hold its cron run open indefinitely, and -- with
# concurrencyPolicy: Forbid in the cronjob -- starve every later schedule of
# that run too. Five tries at the constant INTERVAL is ~20 minutes worst case:
# long enough to wait out a Meta blip or a short throttle, short enough that
# a persistently failing call surfaces as an error instead of a silent hang.
# Cron instructions are recomputed from scratch each run and audiences are
# full replaces, so giving up on a call mid-run is safe.
MAX_TRIES = 5

# Graph error code 17, "User request limit reached": Meta is throttling the
# whole ad account, and the only cure is to wait.
RATE_LIMIT_CODE = 17

# Errors Meta itself says are worth retrying:
#   2      - temporary issue on Meta's side
#   17     - request limit reached (see above)
#   368    - page blocked from sending messages (should be??)
#   80004  - ads-management call volume limit
RETRYABLE_CODES = {2, RATE_LIMIT_CODE, 368, 80004}

# When set, `call` gives up on the FIRST error instead of sleeping INTERVAL
# and retrying. The cron jobs leave it unset: they run unattended, and waiting
# five minutes for Meta to lift a rate limit is exactly right there. The
# dashboard's request handlers set it, because a browser click that sleeps
# five minutes is not a retry, it is a hang -- on 2026-09-05 that hang blocked
# a uvicorn worker's event loop, failed its /health probe, and got the pod
# SIGKILLed while researchers saw "something went wrong". Those handlers turn
# the error into a 429 the dashboard can explain instead.
#
# A ContextVar rather than a module flag so it scopes to one request: uvicorn
# serves many requests per process, and asyncio.to_thread copies the context
# into the worker thread, so the flag follows the request there.
FAIL_FAST: ContextVar[bool] = ContextVar("facebook_fail_fast", default=False)


@contextmanager
def fail_fast():
    """Within this block, `call` raises on the first Graph error, never sleeps."""
    token = FAIL_FAST.set(True)
    try:
        yield
    finally:
        FAIL_FAST.reset(token)


def is_rate_limit(e: FacebookRequestError) -> bool:
    return e.api_error_code() == RATE_LIMIT_CODE


def fatal_code(e):
    if FAIL_FAST.get():
        return True
    return e.api_error_code() not in RETRYABLE_CODES


usage_logger = logging.getLogger("adopt.facebook.usage")

# Meta reports how much of each rate limit a call used in these response
# headers, on errors as well as successes. X-Business-Use-Case-Usage is the
# per-ad-account budget whose exhaustion is code 17; its
# `estimated_time_to_regain_access` is minutes until the throttle lifts.
USAGE_HEADERS = {
    "x-business-use-case-usage": "buc",
    "x-ad-account-usage": "ad_account",
    "x-app-usage": "app",
}


def _usage_path(path) -> str:
    # Paging URLs carry the access token in their query string, so only the
    # path is ever logged.
    if isinstance(path, (tuple, list)):
        return "/" + "/".join(str(p) for p in path)
    return urlsplit(str(path)).path


def log_usage(method, path, get_headers, error_code=None) -> None:
    """One `meta_usage {...}` line per Graph call, for Loki."""
    try:
        headers = get_headers()
        record = {"method": method, "path": _usage_path(path)}
        if error_code is not None:
            record["error_code"] = error_code
        lowered = {k.lower(): v for k, v in (headers or {}).items()}
        for header, key in USAGE_HEADERS.items():
            if header in lowered:
                try:
                    record[key] = json.loads(lowered[header])
                except ValueError:
                    record[key] = lowered[header]
        usage_logger.info("meta_usage %s", json.dumps(record, separators=(",", ":")))
    except Exception:  # accounting must never break the call it describes
        usage_logger.exception("meta_usage: could not log usage")


class UsageLoggingApi(FacebookAdsApi):
    """A FacebookAdsApi that logs Meta's rate-limit usage for every call."""

    def call(self, method, path, *args, **kwargs):
        try:
            response = super().call(method, path, *args, **kwargs)
        except FacebookRequestError as e:
            log_usage(method, path, lambda: e.http_headers(), e.api_error_code())
            raise
        log_usage(method, path, lambda: response.headers())
        return response


@backoff.on_exception(
    backoff.constant,
    FacebookRequestError,
    interval=INTERVAL,
    max_tries=MAX_TRIES,
    giveup=fatal_code,
)
def call(fn, *args, **kwargs):
    res = fn(**kwargs)

    if isinstance(res, Cursor):
        return [r for r in res]
    return res
