"""
OpenRouter Images API integration for Dream Prompter plugin.

This module provides the OpenRouterImagesAPI class for communicating with
OpenRouter's image generation endpoint to perform image generation and
editing operations using various AI models.

Endpoint: POST https://openrouter.ai/api/v1/images
Reference: https://openrouter.ai/docs/api/api-reference/images/generate-an-image

Unlike the previous Replicate-based backend, OpenRouter returns images
inline as base64 data (``data[].b64_json``) rather than a list of remote
URLs, and expects image inputs as base64 data-URIs inside a single
``input_references`` array. This module uses only the Python standard
library (``urllib`` + ``base64`` + ``json``), so no extra PyPI package is
required to talk to OpenRouter.

NOTE: callers in ``dialog_threads.py`` still import the legacy
``ReplicateAPI`` name. A backward-compatible alias is defined at the bottom
of this module; remove it once all callers are migrated to
``OpenRouterImagesAPI``.
"""

import base64
import json
import urllib.error
import urllib.request
from collections.abc import Callable

from gi.repository import GdkPixbuf, Gimp

import integrator
from i18n import _
from image_validation import (
    InputValidationError,
    detect_image_mime_type,
    prepare_reference_image,
    validate_image,
    validate_request,
)
from models.factory import get_default_model, get_model_by_name
from settings import get_model_settings

API_BASE_URL = "https://openrouter.ai/api/v1"
IMAGES_ENDPOINT = f"{API_BASE_URL}/images"

# Generation is a single (potentially slow) HTTP request rather than an
# async job, so use a generous read timeout.
REQUEST_TIMEOUT_SECONDS = 300

# Fallback timeout used when a returned image payload is a URL.
URL_DOWNLOAD_TIMEOUT_SECONDS = 60

PROGRESS_COMPLETE = 1.0
PROGRESS_DOWNLOAD = 0.9
PROGRESS_PREPARE = 0.1
PROGRESS_PROCESS = 0.7
PROGRESS_UPLOAD = 0.5

# Map the plugin's model-level parameter names (from
# ``get_parameter_definitions``) to the OpenRouter image request fields.
# These are the recognized, standard fields of POST /images; anything else
# is dropped (OpenRouter rejects unknown top-level keys with a 400).
PARAMETER_TO_REQUEST = {
    "aspect_ratio": "aspect_ratio",
    "output_format": "output_format",
    "resolution": "resolution",
    "quality": "quality",
    "background": "background",
    "output_compression": "output_compression",
    "seed": "seed",
    # Plugin calls it "number_of_images"; OpenRouter uses "n".
    "n": "n",
    "number_of_images": "n",
}

# Plugin-side output format values -> OpenRouter enum values.
OUTPUT_FORMAT_ALIASES = {"jpg": "jpeg"}


class OpenRouterImagesAPI:
    """Handles OpenRouter image API communication for generation/editing."""

    def __init__(self, api_key: str, model_name: str | None = None) -> None:
        """
        Initialize the OpenRouter API client.

        Args:
            api_key: OpenRouter API key from user settings
            model_name: Model to use (defaults to default model)

        Raises:
            ValueError: If API key is invalid or model not found
        """
        if not api_key or not api_key.strip():
            raise ValueError(_("API key is required"))

        self.api_key = api_key.strip()
        self.base_url = IMAGES_ENDPOINT

        if model_name:
            model = get_model_by_name(model_name)
            if not model:
                raise ValueError(f"Model '{model_name}' not found")
            self.model = model
        else:
            self.model = get_default_model()

    # ------------------------------------------------------------------
    # Public operations
    # ------------------------------------------------------------------
    def edit_image(
        self,
        image: Gimp.Image,
        prompt: str,
        reference_images: list[str] | None = None,
        progress_callback: Callable[[str, float | None], bool] | None = None,
    ) -> tuple[list[GdkPixbuf.Pixbuf] | None, str | None]:
        """
        Edit an image using an AI model based on a text prompt.

        Args:
            image: GIMP image to edit
            prompt: Text description of the edits to make
            reference_images: List of image file paths for reference
            progress_callback: Progress callback receiving
                (message, percentage) and returning True to continue /
                False to cancel.

        Returns:
            Tuple of (pixbufs, error_message).
        """
        if not image:
            return None, _("No GIMP image provided for editing")

        try:
            # Validate and prepare the same snapshot of the request.
            reference_images = list(reference_images or [])
            validate_request(self.model, "edit", len(reference_images))
            if progress_callback and not progress_callback(
                _("Preparing current image for OpenRouter..."), PROGRESS_PREPARE
            ):
                return None, _("Operation cancelled")

            current_image_data = integrator.export_current_region_to_bytes(
                image
            )
            if not current_image_data:
                return None, _("Failed to export current image")

            main_mime_type = validate_image(
                self.model,
                current_image_data,
                _("Current image or selection"),
            )

            if progress_callback and not progress_callback(
                _("Building OpenRouter edit request..."), PROGRESS_UPLOAD
            ):
                return None, _("Operation cancelled")

            # The current image is the primary subject being edited.
            main_image = self._bytes_to_reference(
                current_image_data, main_mime_type
            )

            refs = self._prepare_reference_parts(reference_images)

            payload = self._build_request(
                prompt=prompt,
                input_references=[main_image, *refs],
                user_settings=get_model_settings(self.model.name),
            )

            if progress_callback and not progress_callback(
                _("Sending edit request to OpenRouter..."), PROGRESS_PROCESS
            ):
                return None, _("Operation cancelled")

            return self._execute_and_process(
                payload, progress_callback, is_edit=True
            )

        except InputValidationError as e:
            return None, str(e)
        except Exception as e:
            return None, _("Unexpected error: {error}").format(error=str(e))

    def generate_image(
        self,
        prompt: str,
        reference_images: list[str] | None = None,
        progress_callback: Callable[[str, float | None], bool] | None = None,
    ) -> tuple[list[GdkPixbuf.Pixbuf] | None, str | None]:
        """
        Generate a new image using an AI model based on a text prompt.

        Args:
            prompt: Text description of the image to generate
            reference_images: Optional list of image file paths
            progress_callback: Progress callback receiving
                ``(message, percentage)`` and returning True to continue or
        Returns:
            Tuple of (pixbufs, error_message).
        """
        try:
            reference_images = list(reference_images or [])
            validate_request(self.model, "generate", len(reference_images))
            if progress_callback and not progress_callback(
                _("Generating image with OpenRouter..."), PROGRESS_PREPARE
            ):
                return None, _("Operation cancelled")

            refs = self._prepare_reference_parts(reference_images)

            if progress_callback and not progress_callback(
                _("Sending request to OpenRouter..."), PROGRESS_PROCESS
            ):
                return None, _("Operation cancelled")

            payload = self._build_request(
                prompt=prompt,
                input_references=refs,
                user_settings=get_model_settings(self.model.name),
            )

            return self._execute_and_process(
                payload, progress_callback, is_edit=False
            )

        except InputValidationError as e:
            return None, str(e)
        except Exception as e:
            return None, _("Unexpected error: {error}").format(error=str(e))

    # ------------------------------------------------------------------
    # Request building
    # ------------------------------------------------------------------
    def _build_request(
        self,
        prompt: str,
        input_references: list[dict] | None = None,
        user_settings: dict | None = None,
    ) -> dict:
        """
        Assemble the POST /images request body.

        Args:
            prompt: Text prompt
            input_references: ContentPartImage list (data URLs)
            image_settings: user settings for this model

        Returns:
            OpenRouter image request dict.
        """
        payload: dict = {
            "model": self.model.name,
            "prompt": prompt,
        }

        if input_references:
            payload["input_references"] = input_references[:16]

        params = self.model.build_parameters_dict(user_settings or {})

        for param_key, openrouter_key in PARAMETER_TO_REQUEST.items():
            if param_key not in params:
                continue
            value = params[param_key]
            if value is None:
                continue
            if openrouter_key == "seed" and value == -1:
                continue
            if openrouter_key == "n" and value <= 0:
                continue
            if openrouter_key == "output_format" and value:
                value = OUTPUT_FORMAT_ALIASES.get(value, value)
            payload[openrouter_key] = value

        # Flux-style custom dimensions (aspect_ratio=custom) -> size.
        if (
            params.get("aspect_ratio") == "custom"
            and params.get("width")
            and params.get("height")
        ):
            payload["size"] = f"{params['width']}x{params['height']}"
            payload.pop("aspect_ratio", None)

        # For editing, the main image already carries dimensions; drop the
        # aspect ratio so OpenRouter derives it from the input image.
        if input_references:
            payload.pop("aspect_ratio", None)
            payload.pop("size", None)
            payload.pop("resolution", None)

        return payload

    def _bytes_to_reference(self, image_bytes: bytes, mime_type: str) -> dict:
        """
        Encode raw image bytes as an OpenRouter image_url content part.

        Args:
            image_bytes: Raw image file bytes
            mime_type: MIME type of the image

        Returns:
            ContentPartImage dict: {"type": "image_url", "image_url": {...}}
        """
        b64 = base64.b64encode(image_bytes).decode("ascii")
        return {
            "type": "image_url",
            "image_url": {"url": f"data:{mime_type};base64,{b64}"},
        }

    # ------------------------------------------------------------------
    # Reference image preparation
    # ------------------------------------------------------------------
    def _prepare_reference_parts(
        self, reference_images: list[str]
    ) -> list[dict]:
        """
        Convert reference image file paths into base64 content parts.

        Args:
            reference_images: List of image file paths

        Returns:
            List of ContentPartImage dicts, one per input path.

        Raises:
            InputValidationError: If any image is invalid; inputs are never
                silently omitted.
        """
        parts: list[dict] = []
        for img_path in reference_images:
            with prepare_reference_image(self.model, img_path) as image:
                image_bytes = image.read()
            # Already validated, so the signature is known to be supported.
            mime_type = detect_image_mime_type(image_bytes)
            parts.append(self._bytes_to_reference(image_bytes, mime_type))
        return parts

    # ------------------------------------------------------------------
    # Execution and response handling
    # ------------------------------------------------------------------
    def _execute_and_process(
        self,
        payload: dict,
        progress_callback: Callable[[str, float | None], bool] | None = None,
        is_edit: bool = False,
    ) -> tuple[list[GdkPixbuf.Pixbuf] | None, str | None]:
        """
        Send the request to OpenRouter and convert the result to pixbufs.

        Args:
            payload: Request body
            progress_callback: Callback for progress updates
            is_edit: Whether this is an image edit (affects messages)

        Returns:
            Tuple of (pixbufs, error_message).
        """
        try:
            if progress_callback and not progress_callback(
                _("Waiting for OpenRouter..."), PROGRESS_PROCESS
            ):
                return None, _("Operation cancelled")

            data = json.dumps(payload).encode("utf-8")
            request = urllib.request.Request(
                self.base_url,
                data=data,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )

            try:
                with urllib.request.urlopen(
                    request, timeout=REQUEST_TIMEOUT_SECONDS
                ) as response:
                    response_body = response.read()
                    content_type = response.headers.get("Content-Type", "")
            except urllib.error.HTTPError as e:
                try:
                    error_body = e.read().decode("utf-8", errors="replace")
                    error_data = json.loads(error_body)
                except (ValueError, AttributeError):
                    error_data = {}
                message = (
                    error_data.get("error", {}).get("message")
                    if isinstance(error_data, dict)
                    else None
                ) or _("HTTP error {code}").format(code=e.code)
                return None, _("OpenRouter API error: {error}").format(
                    error=message
                )
            except urllib.error.URLError as e:
                return None, _("Network error: {error}").format(
                    error=str(e.reason)
                )

            if progress_callback and not progress_callback(
                _("Processing OpenRouter response..."), PROGRESS_DOWNLOAD
            ):
                return None, _("Operation cancelled")

            images = self._parse_images(response_body, content_type)
            if not images:
                return None, _("No valid image data in API response")

            pixbufs = []
            for image_bytes in images:
                pixbuf = self._bytes_to_pixbuf(image_bytes)
                if pixbuf:
                    pixbufs.append(pixbuf)

            if not pixbufs:
                return None, _("Failed to convert any images from response")

            if progress_callback:
                operation_complete_msg = (
                    _("Image editing complete!")
                    if is_edit
                    else _("Image generation complete!")
                )
                progress_callback(operation_complete_msg, PROGRESS_COMPLETE)

            return pixbufs, None

        except Exception as e:
            return None, _("Unexpected error: {error}").format(error=str(e))

    def _parse_images(
        self, response_body: bytes, content_type: str
    ) -> list[bytes]:
        """
        Parse image bytes out of the OpenRouter response.

        Handles both the buffered JSON response and the streaming
        (SSE text/event-stream) form transparently.

        Args:
            response_body: Raw response bytes
            content_type: Content-Type header of the response

        Returns:
            List of raw image bytes (decoded from base64 or downloaded).
        """
        text = response_body.decode("utf-8", "replace")

        # Streaming: pull final images out of SSE events.
        if "text/event-stream" in content_type or text.lstrip().startswith(
            "data:"
        ):
            return self._parse_sse_images(text)

        try:
            data = json.loads(text)
        except (ValueError, json.JSONDecodeError):
            return []

        # Error envelope.
        if isinstance(data, dict) and "error" in data:
            error = data.get("error", {})
            message = error.get("message", _("Unknown API error"))
            print(f"OpenRouter API error: {message}")
            return []

        generated = data.get("data", []) if isinstance(data, dict) else []
        images: list[bytes] = []
        for item in generated:
            if not isinstance(item, dict):
                continue

            b64_json = item.get("b64_json")
            if b64_json:
                try:
                    images.append(base64.b64decode(b64_json))
                    continue
                except (ValueError, TypeError) as e:
                    print(f"Error decoding base64 image: {e}")

            image_url = (
                item.get("url")
                or (item.get("image_url") or {}).get("url")
            )
            if image_url:
                downloaded = self._download_from_url(image_url)
                if downloaded:
                    images.append(downloaded)

        return images

    def _parse_sse_images(self, text: str) -> list[bytes]:
        """
        Extract image bytes from an SSE stream of image generation events.

        Streaming providers (e.g. OpenAI's gpt-image models) emit
        ``image_generation.partial_image`` events as the image is refined,
        then a final ``image_generation.completed`` event. The final image is
        what we want; if no ``completed`` event is present (e.g. a buffered
        provider wrapped in SSE), fall back to the last partial per image
        index.

        Args:
            text: Body of a text/event-stream response

        Returns:
            List of image bytes.
        """
        completed: dict[int, bytes] = {}
        last_partial: dict[int, bytes] = {}

        for chunk in text.split("\n\n") if text else []:
            for line in chunk.splitlines():
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    event = json.loads(data_str)
                except (ValueError, json.JSONDecodeError):
                    continue

                data_field = event.get("data", event)
                if not isinstance(data_field, dict):
                    continue
                b64 = data_field.get("b64_json")
                if not b64:
                    continue
                try:
                    image_bytes = base64.b64decode(b64)
                except (ValueError, TypeError):
                    continue

                event_type = data_field.get("type")
                index = data_field.get("partial_image_index", 0)
                if event_type == "image_generation.completed":
                    completed[index] = image_bytes
                else:
                    # Treat any other image-bearing event (partial or
                    # otherwise) as a candidate fallback.
                    last_partial[index] = image_bytes

        images = [completed[i] for i in sorted(completed)]
        if images:
            return images
        return [last_partial[i] for i in sorted(last_partial)]

    def _bytes_to_pixbuf(self, image_bytes: bytes) -> GdkPixbuf.Pixbuf | None:
        """
        Convert image bytes to a GdkPixbuf.

        Args:
            image_bytes: Image data as bytes

        Returns:
            GdkPixbuf object, or None if conversion failed
        """
        try:
            loader = GdkPixbuf.PixbufLoader()
            loader.write(image_bytes)
            loader.close()
            return loader.get_pixbuf()
        except Exception as e:
            print(f"Error converting bytes to pixbuf: {e}")
            return None

    def _download_from_url(self, url: str) -> bytes | None:
        """
        Download image data from a URL (defensive; OpenRouter normally
        returns base64 data rather than URLs).

        Args:
            url: Image URL to download

        Returns:
            Image data as bytes, or None if download failed
        """
        try:
            with urllib.request.urlopen(
                url, timeout=URL_DOWNLOAD_TIMEOUT_SECONDS
            ) as url_response:
                return url_response.read()
        except Exception as e:
            print(f"Error downloading from URL {url}: {e}")
            return None


# Backward-compatible alias for code (e.g. dialog_threads.py) that still
# references the legacy name. Remove once all callers are migrated.
ReplicateAPI = OpenRouterImagesAPI