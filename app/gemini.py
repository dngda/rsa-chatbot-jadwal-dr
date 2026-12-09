import logging
import re
from typing import Any, Iterable

from google import genai
from google.genai import errors

from app.config import get_gemini_api_key

logger = logging.getLogger(__name__)

AUTO_MODEL = "auto"

FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
)

_PLACEHOLDER_API_KEYS = {
    "",
    "YOUR_GEMINI_API_KEY",
    "your_gemini_api_key",
}

_EXCLUDED_MODEL_TOKENS: tuple[str, ...] = (
    "embedding",
    "tts",
    "image",
    "audio",
    "live",
    "robotics",
    "computer-use",
    "deep-research",
    "vision",
    "aqa",
    "lyria",
    "imagen",
    "veo",
    "transcribe",
    "customtools",
    "moderation",
    "thinking",
)


def resolve_api_key(api_key: str | None = None) -> str:
    return (api_key or "").strip() or get_gemini_api_key().strip()


def get_client(api_key: str | None = None) -> genai.Client:
    resolved_api_key = resolve_api_key(api_key)

    return genai.Client(
        api_key=resolved_api_key
    )


def _normalize_model_name(raw_name: str) -> str:
    return raw_name.strip().removeprefix("models/").strip()


def is_supported_chat_model(model: Any) -> str | None:
    raw_name = getattr(model, "name", None)
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None

    name = _normalize_model_name(raw_name)
    lower_name = name.lower()

    if not lower_name.startswith("gemini-"):
        return None

    if any(token in lower_name for token in _EXCLUDED_MODEL_TOKENS):
        return None

    supported_actions = getattr(model, "supported_actions", None)
    if supported_actions is not None:
        normalized_actions = {str(action).lower() for action in supported_actions}
        if "generatecontent" not in normalized_actions:
            return None

    return name


def _model_sort_key(model_name: str) -> tuple[int, tuple[int, int], int, str]:
    lower = model_name.lower()

    version_match = re.match(r"^gemini-(\d+)(?:\.(\d+))?(?:-|$)", lower)
    if version_match:
        major = int(version_match.group(1))
        minor = int(version_match.group(2) or 0)
    else:
        major, minor = 0, 0

    is_exp = "-exp" in lower or lower.endswith("-exp") or "experimental" in lower
    is_preview = "-preview" in lower or lower.endswith("-preview")
    is_dated = bool(re.search(r"-\d{3,}$|-\d{2}-\d{2}$|-\d{2}-\d{4}$", lower))
    is_latest = lower.endswith("-latest")

    if is_exp:
        stability = 3
    elif is_preview:
        stability = 2
    elif is_dated or is_latest:
        stability = 1
    else:
        stability = 0

    if "flash-lite" in lower:
        variant = 1
    elif "flash" in lower:
        variant = 0
    elif "pro" in lower:
        variant = 2
    else:
        variant = 3

    return (stability, (-major, -minor), variant, lower)


def filter_and_sort_models(models: Iterable[Any]) -> list[str]:
    unique_models: dict[str, str] = {}

    for model in models:
        name = is_supported_chat_model(model)
        if name is not None:
            unique_models.setdefault(name.lower(), name)

    return sorted(unique_models.values(), key=_model_sort_key)


def discover_available_models(api_key: str | None = None) -> tuple[list[str], bool]:
    resolved_api_key = resolve_api_key(api_key)
    if resolved_api_key in _PLACEHOLDER_API_KEYS:
        return list(FALLBACK_MODELS), False

    try:
        client = get_client(resolved_api_key)
        discovered = filter_and_sort_models(client.models.list())
        if discovered:
            return discovered, True

        logger.warning("Gemini models.list() returned no compatible chat models; using fallback list.")
    except Exception as exc:
        logger.warning("Failed to fetch available Gemini models: %s", exc)

    return list(FALLBACK_MODELS), False


def list_available_models(api_key: str | None = None) -> list[str]:
    models, _ = discover_available_models(api_key)
    return models


def is_auth_error(error: Exception) -> bool:
    if isinstance(error, errors.APIError) and error.code == 401:
        return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "api_key_invalid",
            "api key not valid",
            "invalid api key",
            "unauthenticated",
        )
    )


def is_quota_error(error: Exception) -> bool:
    if isinstance(error, errors.APIError):
        if error.code == 429:
            return True
        if (error.status or "").upper() == "RESOURCE_EXHAUSTED":
            return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "429",
            "quota",
            "resource exhausted",
            "resource_exhausted",
            "too many requests",
        )
    )


def is_recoverable_model_error(error: Exception) -> bool:
    if is_auth_error(error):
        return False

    if is_quota_error(error):
        return True

    if isinstance(error, errors.APIError):
        if error.code in {404, 408, 500, 503, 504}:
            return True
        if (error.status or "").upper() in {
            "NOT_FOUND",
            "UNAVAILABLE",
            "INTERNAL",
            "DEADLINE_EXCEEDED",
        }:
            return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "404",
            "not found",
            "not supported for generatecontent",
            "model is overloaded",
            "overloaded",
            "503",
            "unavailable",
            "high demand",
        )
    )



def _normalize_model_name(raw_name: str) -> str:
    return raw_name.strip().removeprefix("models/").strip()


def is_supported_chat_model(model: Any) -> str | None:
    raw_name = getattr(model, "name", None)
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None

    name = _normalize_model_name(raw_name)
    lower_name = name.lower()

    if not lower_name.startswith("gemini-"):
        return None

    if any(token in lower_name for token in _EXCLUDED_MODEL_TOKENS):
        return None

    supported_actions = getattr(model, "supported_actions", None)
    if supported_actions is not None:
        normalized_actions = {str(action).lower() for action in supported_actions}
        if "generatecontent" not in normalized_actions:
            return None

    return name


def _model_sort_key(model_name: str) -> tuple[int, tuple[int, int], int, str]:
    lower = model_name.lower()

    version_match = re.match(r"^gemini-(\d+)(?:\.(\d+))?(?:-|$)", lower)
    if version_match:
        major = int(version_match.group(1))
        minor = int(version_match.group(2) or 0)
    else:
        major, minor = 0, 0

    is_exp = "-exp" in lower or lower.endswith("-exp") or "experimental" in lower
    is_preview = "-preview" in lower or lower.endswith("-preview")
    is_dated = bool(re.search(r"-\d{3,}$|-\d{2}-\d{2}$|-\d{2}-\d{4}$", lower))
    is_latest = lower.endswith("-latest")

    if is_exp:
        stability = 3
    elif is_preview:
        stability = 2
    elif is_dated or is_latest:
        stability = 1
    else:
        stability = 0

    if "flash-lite" in lower:
        variant = 1
    elif "flash" in lower:
        variant = 0
    elif "pro" in lower:
        variant = 2
    else:
        variant = 3

    return (stability, (-major, -minor), variant, lower)


def filter_and_sort_models(models: Iterable[Any]) -> list[str]:
    unique_models: dict[str, str] = {}

    for model in models:
        name = is_supported_chat_model(model)
        if name is not None:
            unique_models.setdefault(name.lower(), name)

    return sorted(unique_models.values(), key=_model_sort_key)


def discover_available_models(api_key: str | None = None) -> tuple[list[str], bool]:
    resolved_api_key = resolve_api_key(api_key)
    if resolved_api_key in _PLACEHOLDER_API_KEYS:
        return list(FALLBACK_MODELS), False

    try:
        client = get_client(resolved_api_key)
        discovered = filter_and_sort_models(client.models.list())
        if discovered:
            return discovered, True

        logger.warning("Gemini models.list() returned no compatible chat models; using fallback list.")
    except Exception as exc:
        logger.warning("Failed to fetch available Gemini models: %s", exc)

    return list(FALLBACK_MODELS), False


def list_available_models(api_key: str | None = None) -> list[str]:
    models, _ = discover_available_models(api_key)
    return models


def is_auth_error(error: Exception) -> bool:
    if isinstance(error, errors.APIError) and error.code == 401:
        return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "api_key_invalid",
            "api key not valid",
            "invalid api key",
            "unauthenticated",
        )
    )


def is_quota_error(error: Exception) -> bool:
    if isinstance(error, errors.APIError):
        if error.code == 429:
            return True
        if (error.status or "").upper() == "RESOURCE_EXHAUSTED":
            return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "429",
            "quota",
            "resource exhausted",
            "resource_exhausted",
            "too many requests",
        )
    )


def is_recoverable_model_error(error: Exception) -> bool:
    if is_auth_error(error):
        return False

    if is_quota_error(error):
        return True

    if isinstance(error, errors.APIError):
        if error.code in {404, 408, 500, 503, 504}:
            return True
        if (error.status or "").upper() in {
            "NOT_FOUND",
            "UNAVAILABLE",
            "INTERNAL",
            "DEADLINE_EXCEEDED",
        }:
            return True

    error_text = str(error).lower()
    return any(
        hint in error_text
        for hint in (
            "404",
            "not found",
            "not supported for generatecontent",
            "model is overloaded",
            "overloaded",
            "503",
            "unavailable",
            "high demand",
        )
    )