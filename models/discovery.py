"""
OpenRouter model auto-discovery for Dream Prompter.

Queries the dedicated Image Models API (GET /images/models), builds
:class:`~models.BaseModel` instances dynamically and registers them in the
global model registry. That single request is enough to list every model. The
per-endpoint records (GET /images/models/{id}/endpoints) only refine a model's
settings and limits and add its price, so they are loaded in the background,
or right away for a model that is selected.

Discovery is best-effort: any failure (bad/absent API key, network error)
leaves the static registry untouched so the plugin still ships with its
hand-written model definitions as a fallback.
"""

from __future__ import annotations

import http.client
import json
import threading
import urllib.request
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from i18n import _

from . import (
    BaseModel,
    ModelCapability,
    OutputFormat,
    ParameterDefinition,
    ParameterType,
    get_model,
    register_model,
)

# Discovery endpoints (relative to https://openrouter.ai/api/v1).
API_BASE_URL = "https://openrouter.ai/api/v1"
IMAGE_MODELS_PATH = "/images/models"
REQUEST_TIMEOUT_SECONDS = 15
DISCOVERY_TIMEOUT_SECONDS = 15
# Details are optional and generation waits for them, so give up sooner.
DETAILS_TIMEOUT_SECONDS = 5

# Most input images api.py sends in one request, including the edited image.
MAX_INPUT_REFERENCES = 16

# Used when a model accepts images but publishes no input_references limit.
DEFAULT_MAX_REFERENCE_IMAGES = 10

# Value of an optional number the user has not set; api.py never sends it.
UNSET_NUMBER = -1

# Largest seed offered; OpenRouter documents no maximum.
MAX_SEED = 999999999

# Parameters the OpenRouter Images API recognizes. Anything outside this set
# is rejected with a 400, and the request layer in ``api.py`` already drops
# unknown keys, so we only surface known-good fields from discovery.
KNOWN_IMAGE_FIELDS = {
    "n",
    "resolution",
    "aspect_ratio",
    "size",
    "quality",
    "output_format",
    "background",
    "output_compression",
    "seed",
    "stream",
}

# Fields that are meaningless to expose as user-tunable parameters in a GUI
# (handled elsewhere or not parameterizable).
_NON_PARAMETER_FIELDS = {"model", "prompt", "input_references"}

# Known parameters -> the plugin-side parameter name used in requests. Most
# discovery keys already match the request field names, so this is the
# identity mapping.
PARAMETER_TO_REQUEST = {
    "aspect_ratio": "aspect_ratio",
    "output_format": "output_format",
    "resolution": "resolution",
    "quality": "quality",
    "background": "background",
    "output_compression": "output_compression",
    "seed": "seed",
    "n": "n",
    "size": "size",
    "stream": "stream",
}

# Plugin-side output format values -> OpenRouter enum values.
OUTPUT_FORMAT_ALIASES = {"jpg": "jpeg"}

# Common default output formats per supported format enum.
_SUPPORTED_FORMAT_ENUMS = {
    "png": OutputFormat.PNG,
    "jpg": OutputFormat.JPEG,
    "jpeg": OutputFormat.JPEG,
    "webp": OutputFormat.WEBP,
}


def _request_json(
    url: str, api_key: str, timeout: int = DISCOVERY_TIMEOUT_SECONDS
) -> dict[str, Any] | None:
    """Authenticated GET returning parsed JSON (or None on error)."""
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except (OSError, http.client.HTTPException, ValueError) as e:
        print(f"Dream Prompter discovery request failed for {url}: {e}")
        return None


class Discoverer:
    """Thin client for the OpenRouter Image Models discovery endpoints."""

    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def list_models(self) -> list[dict[str, Any]]:
        """Return the raw ``data`` array of GET /images/models."""
        data = _request_json(
            f"{self.base_url}{IMAGE_MODELS_PATH}", self.api_key
        )
        if not data:
            return []
        items = data.get("data") or []
        return [item for item in items if isinstance(item, dict)]

    def list_endpoints(self, model_id: str) -> list[dict[str, Any]]:
        """Return the raw per-endpoint records for a model (empty on error)."""
        url = (
            f"{self.base_url}{IMAGE_MODELS_PATH}/{model_id}/endpoints"
        )
        data = _request_json(url, self.api_key, DETAILS_TIMEOUT_SECONDS)
        if not data:
            return []
        endpoints = data.get("endpoints") or []
        return [ep for ep in endpoints if isinstance(ep, dict)]


def _intersect_parameters(
    endpoints: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """
    Compute the set of parameters supported by *every* endpoint.

    ``supported_parameters`` on the model-level union lists parameters
    accepted by at least one endpoint. Because OpenRouter may route among any
    of a model's providers, we only expose parameters supported by all
    endpoints to avoid sending a field one provider rejects.
    """
    if not endpoints:
        return {}
    intersection: dict[str, dict[str, Any]] | None = None
    for ep in endpoints:
        params = ep.get("supported_parameters") or {}
        if not isinstance(params, dict):
            continue
        if intersection is None:
            intersection = dict(params)
        else:
            for key in list(intersection.keys()):
                if key not in params:
                    del intersection[key]
    return intersection or {}


def _descriptor_to_parameter(
    name: str,
    descriptor: dict[str, Any],
    request_name: str,
) -> ParameterDefinition | None:
    """
    Convert a OpenRouter capability descriptor to a ParameterDefinition.

    A descriptor is one of:
      * ``{type: "boolean"}``
      * ``{type: "enum", values: [...]}``
      * ``{type: "range", min, max}``
    """
    desc_type = descriptor.get("type")

    if name == "seed":
        # Discovery says "boolean" (accepted), but requests need an integer.
        return ParameterDefinition(
            name=request_name,
            param_type=ParameterType.INTEGER,
            default_value=UNSET_NUMBER,
            label=_("Seed"),
            description=_("Set a seed for reproducibility (-1 = random)"),
            min_value=UNSET_NUMBER,
            max_value=MAX_SEED,
            step=1,
        )

    if name == "output_compression":
        maximum = descriptor.get("max")
        return ParameterDefinition(
            name=request_name,
            param_type=ParameterType.INTEGER,
            default_value=UNSET_NUMBER,
            label=_("Output Compression"),
            description=_(
                "Compression level for JPEG and WebP output (-1 = default)"
            ),
            min_value=UNSET_NUMBER,
            max_value=maximum if isinstance(maximum, int) else 100,
            step=1,
        )

    if desc_type == "boolean":
        # "Present means the parameter is accepted."
        return ParameterDefinition(
            name=request_name,
            param_type=ParameterType.BOOLEAN,
            default_value=False,
            label=name,
        )

    if desc_type == "enum":
        values = descriptor.get("values") or []
        if not values or not all(
            isinstance(v, str) for v in values
        ):
            return None
        return ParameterDefinition(
            name=request_name,
            param_type=ParameterType.CHOICE,
            default_value=values[0],
            label=name,
            choices=list(values),
        )

    if desc_type == "range":
        min_value = descriptor.get("min")
        max_value = descriptor.get("max")
        if (
            not isinstance(min_value, (int, float))
            or not isinstance(max_value, (int, float))
        ):
            return None
        is_float = (
            isinstance(min_value, float) or isinstance(max_value, float)
        )
        return ParameterDefinition(
            name=request_name,
            param_type=(
                ParameterType.FLOAT if is_float else ParameterType.INTEGER
            ),
            default_value=min_value,
            label=name,
            min_value=min_value,
            max_value=max_value,
            step=1 if not is_float else None,
        )

    return None


def _format_price(value: Decimal) -> str:
    """Format dollars with two to four decimals, as needed."""
    rounded = value.quantize(Decimal("0.0001"), ROUND_HALF_UP)
    if not rounded and value:
        return "<$0.0001"
    text = f"{rounded:.4f}"
    while text.endswith("0") and len(text.split(".")[1]) > 2:
        text = text[:-1]
    return f"${text}"


def _derive_price_label(endpoints: list[dict[str, Any]]) -> str:
    """
    Summarize what one output image costs across all endpoints and variants.

    Input images and surcharges are not included. Models billed by token have
    no fixed price per image, so their token price is shown instead.
    """
    prices: dict[str, list[Decimal]] = {}
    for endpoint in endpoints:
        for entry in endpoint.get("pricing") or []:
            if not isinstance(entry, dict):
                continue
            cost = entry.get("cost_usd")
            if (
                entry.get("billable") != "output_image"
                or isinstance(cost, bool)
                or not isinstance(cost, (int, float))
            ):
                continue
            unit = str(entry.get("unit"))
            prices.setdefault(unit, []).append(Decimal(str(cost)))

    for unit, label, factor in (
        ("image", _("{price}/image"), 1),
        ("megapixel", _("{price}/megapixel"), 1),
        ("token", _("{price}/M tokens"), 1_000_000),
    ):
        if unit not in prices:
            continue
        low = _format_price(min(prices[unit]) * factor)
        high = _format_price(max(prices[unit]) * factor)
        price = low if low == high else f"{low}–{high.removeprefix('$')}"
        return label.format(price=price)
    return ""


def _derive_max_reference_images(
    model_data: dict[str, Any],
    endpoints: list[dict[str, Any]],
    capabilities: ModelCapability,
) -> int:
    """
    Read the input image limit published as ``input_references``.

    OpenRouter may route to any endpoint, so the strictest endpoint wins; the
    model-level record is only used when no endpoint publishes a limit.
    """
    if capabilities == ModelCapability.GENERATE:
        return 0

    def published_limits(records: list[dict[str, Any]]) -> list[int]:
        limits = []
        for record in records:
            params = record.get("supported_parameters")
            if not isinstance(params, dict):
                continue
            descriptor = params.get("input_references")
            if not isinstance(descriptor, dict):
                continue
            maximum = descriptor.get("max")
            if isinstance(maximum, (int, float)):
                limits.append(max(0, int(maximum)))
        return limits

    limits = published_limits(endpoints) or published_limits([model_data])
    if not limits:
        return DEFAULT_MAX_REFERENCE_IMAGES
    return min(*limits, MAX_INPUT_REFERENCES)


def _derive_capabilities(modalities: dict[str, Any]) -> ModelCapability:
    """Derive ModelCapability from input/output modalities."""
    inputs = modalities.get("input_modalities") or []
    outputs = modalities.get("output_modalities") or []
    can_generate = "image" in outputs
    can_edit = can_generate and "image" in inputs
    if can_edit:
        return ModelCapability.BOTH
    if can_generate:
        return ModelCapability.GENERATE
    return ModelCapability.GENERATE


class DiscoveredModel(BaseModel):
    """
    A BaseModel synthesized from OpenRouter discovery data.

    This is the dynamic analogue of the hand-written model modules. Request
    assembly (prompt/model/references) is centralized in :mod:`api`, so this
    class only supplies the metadata and parameter definitions that the rest
    of the plugin consumes.
    """

    def __init__(
        self,
        model_id: str,
        name: str,
        description: str,
        capabilities: ModelCapability,
        parameter_definitions: list[ParameterDefinition],
        max_reference_images: int = DEFAULT_MAX_REFERENCE_IMAGES,
        record: dict[str, Any] | None = None,
        price_label: str = "",
    ) -> None:
        self._id = model_id
        self._name = name or model_id
        self._description = description or ""
        self._capabilities = capabilities
        self._parameter_definitions = parameter_definitions
        self._max_reference_images = max_reference_images
        self._price_label = price_label
        # Kept until the endpoint records have been applied.
        self._record = record
        self._details_lock = threading.Lock()

    @property
    def capabilities(self) -> ModelCapability:
        return self._capabilities

    @property
    def default_output_format(self) -> OutputFormat:
        return OutputFormat.PNG

    @property
    def description(self) -> str:
        return self._description

    @property
    def display_name(self) -> str:
        return self._name

    @property
    def max_file_size_mb(self) -> int:
        return 10

    @property
    def max_reference_images(self) -> int:
        return self._max_reference_images

    @property
    def name(self) -> str:
        return self._id

    @property
    def supported_mime_types(self) -> list[str]:
        return ["image/png", "image/jpeg", "image/webp"]

    @property
    def price_label(self) -> str:
        return self._price_label

    @property
    def needs_details(self) -> bool:
        """Whether the per-endpoint records have not been applied yet."""
        return self._record is not None

    def get_parameter_definitions(self) -> list[ParameterDefinition]:
        return list(self._parameter_definitions)

    def load_details(self, discoverer: Discoverer) -> bool:
        """
        Refine settings and limits using this model's endpoint records.

        Blocks on the network. Concurrent callers share one request. When it
        fails, the model keeps working from its list record and the next call
        tries again.

        Returns:
            True if the settings or the reference limit changed.
        """
        with self._details_lock:
            if self._record is None:
                return False
            endpoints = discoverer.list_endpoints(self._id)
            if not endpoints:
                return False

            parameters = _build_parameters(self._record, endpoints)
            limit = _derive_max_reference_images(
                self._record, endpoints, self._capabilities
            )
            changed = limit != self._max_reference_images or [
                vars(p) for p in parameters
            ] != [vars(p) for p in self._parameter_definitions]
            self._parameter_definitions = parameters
            self._max_reference_images = limit
            self._price_label = _derive_price_label(endpoints)
            self._record = None
            return changed


def _build_parameters(
    model_data: dict[str, Any],
    endpoints: list[dict[str, Any]],
) -> list[ParameterDefinition]:
    """Build the user-tunable parameters for a model."""
    # Definitive per-endpoint parameter support: the intersection across all
    # endpoints, since OpenRouter may route among any of a model's providers.
    # Only fall back to the model-level union when no endpoint records are
    # available (e.g. endpoints fetch failed); the union is a coarse superset
    # and would otherwise re-add parameters some providers reject.
    discovered_params = _intersect_parameters(endpoints)
    if not discovered_params:
        model_level = model_data.get("supported_parameters") or {}
        if isinstance(model_level, dict):
            discovered_params = dict(model_level)

    parameters: list[ParameterDefinition] = []
    for key, descriptor in discovered_params.items():
        if not isinstance(descriptor, dict):
            continue
        if key in _NON_PARAMETER_FIELDS:
            continue
        if key not in KNOWN_IMAGE_FIELDS:
            continue
        request_name = PARAMETER_TO_REQUEST.get(key, key)
        param = _descriptor_to_parameter(key, descriptor, request_name)
        if param is not None:
            parameters.append(param)
    return parameters


def build_model_from_record(
    model_data: dict[str, Any],
    endpoints: list[dict[str, Any]],
) -> DiscoveredModel | None:
    """
    Build a DiscoveredModel from one discovery record + its endpoints.

    Without endpoints the model relies on its list record until
    :meth:`DiscoveredModel.load_details` is called.

    Returns None if the model cannot produce images (mismatched modalities).
    """
    model_id = model_data.get("id")
    if not model_id or not isinstance(model_id, str):
        return None

    architecture = model_data.get("architecture") or {}
    outputs = architecture.get("output_modalities") or []
    if "image" not in outputs:
        return None

    capabilities = _derive_capabilities(architecture)

    return DiscoveredModel(
        model_id=model_id,
        name=model_data.get("name") or model_id,
        description=model_data.get("description") or "",
        capabilities=capabilities,
        parameter_definitions=_build_parameters(model_data, endpoints),
        max_reference_images=_derive_max_reference_images(
            model_data, endpoints, capabilities
        ),
        record=None if endpoints else model_data,
        price_label=_derive_price_label(endpoints),
    )


def discover_and_register(
    api_key: str, base_url: str = API_BASE_URL
) -> int:
    """
    Discover OpenRouter image models and register them in the registry.

    Best-effort: any failure returns 0 and leaves existing (static) models
    untouched. Returns the number of newly registered image models.
    """
    if not api_key or not api_key.strip():
        return 0

    try:
        discoverer = Discoverer(api_key, base_url)
        models = discoverer.list_models()
        if not models:
            return 0

        registered = 0
        for model_data in models:
            model = build_model_from_record(model_data, [])
            if model is not None:
                register_model(model)
                registered += 1

        return registered
    except Exception as e:
        print(f"Dream Prompter model discovery failed: {e}")
        return 0


def model_needs_details(model_name: str | None) -> bool:
    """Whether selecting this model should load its endpoint records."""
    model = get_model(model_name) if model_name else None
    return isinstance(model, DiscoveredModel) and model.needs_details


def load_model_details(
    api_key: str, model_name: str | None, base_url: str = API_BASE_URL
) -> bool:
    """
    Load a model's endpoint records if that has not happened yet.

    Best-effort and blocking; call it off the main thread. Returns True if
    the model's settings or reference limit changed.
    """
    model = get_model(model_name) if model_name else None
    if not isinstance(model, DiscoveredModel) or not model.needs_details:
        return False
    try:
        return model.load_details(Discoverer(api_key, base_url))
    except Exception as e:
        print(f"Dream Prompter: loading details for {model_name} failed: {e}")
        return False
