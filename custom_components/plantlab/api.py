import asyncio
import logging

import aiohttp

from .const import USER_AGENT

_LOGGER = logging.getLogger(__name__)

BUSY_MAX_ATTEMPTS = 3
BUSY_DEFAULT_WAIT = 5
BUSY_MAX_WAIT = 30


class PlantLabAuthError(Exception):
    pass


class PlantLabConnectionError(Exception):
    pass


class PlantLabRateLimitError(Exception):
    pass


def _wait_text(seconds: int | None) -> str:
    if seconds is None:
        return "Try again later."
    minutes = max(1, -(-seconds // 60))
    if minutes == 1:
        return "Try again in about 1 minute."
    if minutes < 120:
        return f"Try again in about {minutes} minutes."
    return f"Try again in about {-(-minutes // 60)} hours."


async def _rate_limit_error(resp: aiohttp.ClientResponse) -> PlantLabRateLimitError:
    """Build the error for a 429 from the API's `code`, `limit` and `retryAfter`."""
    try:
        body = await resp.json(content_type=None)
    except (aiohttp.ContentTypeError, ValueError):
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = body.get("code")
    limit = body.get("limit")
    retry_after = body.get("retryAfter")
    if not isinstance(retry_after, int):
        header = resp.headers.get("Retry-After", "")
        retry_after = int(header) if header.isdigit() else None
    wait = _wait_text(retry_after)
    if code == "DAILY_LIMIT_EXCEEDED":
        return PlantLabRateLimitError(f"Daily limit of {limit} diagnoses reached. {wait}")
    if code == "MONTHLY_LIMIT_EXCEEDED":
        return PlantLabRateLimitError(f"Monthly limit of {limit} diagnoses reached. {wait}")
    return PlantLabRateLimitError(f"Too many requests. {wait}")


class PlantLabBusyError(Exception):
    """Raised when every attempt got 503 SERVER_BUSY."""


class PlantLabFeedbackError(Exception):
    """Raised when the API refuses feedback: INVALID_FEEDBACK (400) or REQUEST_NOT_FOUND (404)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def _json_body(resp: aiohttp.ClientResponse) -> dict:
    try:
        body = await resp.json(content_type=None)
    except (aiohttp.ContentTypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _busy_wait(resp: aiohttp.ClientResponse) -> int:
    header = resp.headers.get("Retry-After", "")
    wait = int(header) if header.isdigit() else BUSY_DEFAULT_WAIT
    return min(wait, BUSY_MAX_WAIT)


class PlantLabTierError(Exception):
    """Raised when the API returns 403 (free tier or opt-in disabled)."""


class PlantLabInstallationTierError(Exception):
    """Raised when /diagnose refuses installation_id because the account has no history (403 INSTALLATION_ID_TIER_REQUIRED)."""


class PlantLabInstallationCapError(Exception):
    """Raised when the account already uses all installation IDs of its plan (403 INSTALLATION_ID_CAP_REACHED)."""


_CONTENT_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def _image_part(data: aiohttp.FormData, field: str, image_bytes: bytes, filename: str) -> None:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
    data.add_field(field, image_bytes, filename=filename, content_type=_CONTENT_TYPES.get(ext, "image/jpeg"))


class PlantLabApiClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        host: str,
        timeout: int = 30,
    ) -> None:
        self._session = session
        self._api_key = api_key
        self._host = host.rstrip("/")
        self._timeout = timeout

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self._api_key, "User-Agent": USER_AGENT}

    async def async_validate(self) -> bool:
        try:
            async with asyncio.timeout(10):
                resp = await self._session.get(
                    f"{self._host}/info",
                    headers=self._headers,
                )
                if resp.status == 401:
                    raise PlantLabAuthError("Invalid API key")
                resp.raise_for_status()
                return True
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PlantLabConnectionError(f"Unable to connect to PlantLab API at {self._host}") from err

    async def async_get_body_limit(self) -> int | None:
        """Bytes the host accepts for a whole multipart request, from /info capabilities, or None when unreadable."""
        try:
            async with asyncio.timeout(10):
                resp = await self._session.get(f"{self._host}/info", headers=self._headers)
                resp.raise_for_status()
                body = await resp.json(content_type=None)
            megabytes = body["capabilities"]["max_file_size_mb"]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            return None
        if isinstance(megabytes, bool) or not isinstance(megabytes, int) or megabytes <= 0:
            return None
        return megabytes * 1024 * 1024

    async def async_diagnose(
        self,
        image_bytes: bytes,
        filename: str = "snapshot.jpg",
        *,
        secondary: bytes | None = None,
        secondary_filename: str = "snapshot.jpg",
        installation_id: str | None = None,
    ) -> dict:
        for attempt in range(1, BUSY_MAX_ATTEMPTS + 1):
            result, wait = await self._diagnose_once(
                image_bytes, filename, secondary, secondary_filename, installation_id
            )
            if result is not None:
                return result
            if attempt == BUSY_MAX_ATTEMPTS:
                break
            _LOGGER.info(
                "PlantLab is busy (attempt %d of %d). Waiting %d seconds before the next try.",
                attempt,
                BUSY_MAX_ATTEMPTS,
                wait,
            )
            await asyncio.sleep(wait)
        raise PlantLabBusyError("PlantLab is busy")

    async def _diagnose_once(
        self,
        image_bytes: bytes,
        filename: str,
        secondary: bytes | None,
        secondary_filename: str,
        installation_id: str | None,
    ) -> tuple[dict | None, int]:
        """Return (result, 0), or (None, seconds to wait) when the API answers 503 SERVER_BUSY."""
        data = aiohttp.FormData()
        _image_part(data, "image", image_bytes, filename)
        if secondary is not None:
            _image_part(data, "image_secondary", secondary, secondary_filename)
        if installation_id:
            data.add_field("installation_id", installation_id)
        try:
            async with asyncio.timeout(self._timeout):
                resp = await self._session.post(
                    f"{self._host}/diagnose",
                    data=data,
                    headers=self._headers,
                )
                if resp.status == 401:
                    raise PlantLabAuthError("Invalid API key")
                if resp.status == 429:
                    raise await _rate_limit_error(resp)
                if resp.status == 403:
                    code = (await _json_body(resp)).get("code")
                    if code == "INSTALLATION_ID_TIER_REQUIRED":
                        raise PlantLabInstallationTierError("installation_id requires a paid plan")
                    if code == "INSTALLATION_ID_CAP_REACHED":
                        raise PlantLabInstallationCapError("installation ID cap reached")
                if resp.status == 503 and (await _json_body(resp)).get("code") == "SERVER_BUSY":
                    return None, _busy_wait(resp)
                resp.raise_for_status()
                return await resp.json(), 0
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PlantLabConnectionError(f"Error communicating with PlantLab API: {err}") from err

    async def async_send_feedback(self, request_id: str, is_accurate: bool, wrong_parts: list[dict]) -> None:
        payload: dict = {"request_id": request_id, "is_accurate": is_accurate}
        if wrong_parts:
            payload["wrong_parts"] = wrong_parts
        try:
            async with asyncio.timeout(10):
                resp = await self._session.post(
                    f"{self._host}/feedback",
                    json=payload,
                    headers=self._headers,
                )
                if resp.status == 401:
                    raise PlantLabAuthError("Invalid API key")
                if resp.status == 429:
                    raise await _rate_limit_error(resp)
                if resp.status in (400, 404):
                    body = await _json_body(resp)
                    raise PlantLabFeedbackError(
                        str(body.get("code", "")), str(body.get("error", "PlantLab refused the feedback"))
                    )
                resp.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PlantLabConnectionError(f"Error communicating with PlantLab API: {err}") from err

    async def async_get_history(
        self,
        since_iso: str,
        limit: int = 1000,
        installation_id: str | None = None,
        cursor: str | None = None,
    ) -> dict:
        """Fetch diagnosis history records.

        Returns the parsed JSON body on success.
        Raises PlantLabTierError on 403 (free tier or opt-in disabled).
        Raises PlantLabConnectionError on network/timeout errors.
        """
        params = {"since": since_iso, "limit": str(limit)}
        if installation_id:
            params["installation_id"] = installation_id
        if cursor:
            params["cursor"] = cursor
        try:
            async with asyncio.timeout(5):
                resp = await self._session.get(
                    f"{self._host}/history",
                    headers=self._headers,
                    params=params,
                )
                if resp.status == 403:
                    raise PlantLabTierError("History not available: free tier or training opt-in disabled")
                if resp.status == 401:
                    raise PlantLabAuthError("Invalid API key")
                resp.raise_for_status()
                return await resp.json()
        except PlantLabTierError:
            raise
        except PlantLabAuthError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PlantLabConnectionError(f"Error fetching history from PlantLab API: {err}") from err
