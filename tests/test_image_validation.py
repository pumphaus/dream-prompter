"""Offline input-policy and OpenRouter request tests; no codecs required."""

import base64
import io
import json
import mimetypes
import runpy
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gimp", "3.0")
gi.require_version("Gtk", "3.0")

from gi.repository import GdkPixbuf, Gtk, Pango  # noqa: E402

from api import OpenRouterImagesAPI  # noqa: E402
from dialog_events import DreamPrompterEventHandler  # noqa: E402
from dialog_gtk import DreamPrompterUI  # noqa: E402
from dialog_threads import DreamPrompterThreads  # noqa: E402
from image_validation import (  # noqa: E402
    InputValidationError,
    detect_image_mime_type,
    prepare_reference_image,
    validate_image,
    validate_request,
)
from models import (  # noqa: E402
    BaseModel,
    ModelCapability,
    OutputFormat,
    ParameterDefinition,
    ParameterType,
    register_model,
)
from models.discovery import (  # noqa: E402
    DEFAULT_MAX_REFERENCE_IMAGES,
    MAX_INPUT_REFERENCES,
    DiscoveredModel,
    build_model_from_record,
    discover_and_register,
    load_model_details,
    model_needs_details,
)
from models.factory import get_all_models  # noqa: E402


def make_record(model_id, limit=None, inputs=("text", "image"), **parameters):
    """Build a record shaped like one entry of GET /images/models."""
    if limit is not None:
        parameters["input_references"] = {
            "type": "range",
            "min": 0,
            "max": limit,
        }
    return {
        "id": model_id,
        "name": model_id,
        "architecture": {
            "input_modalities": list(inputs),
            "output_modalities": ["image"],
        },
        "supported_parameters": parameters,
    }


class CustomModel(DiscoveredModel):
    """A model whose policy differs from what discovery currently produces."""

    max_file_size_mb = 7
    supported_mime_types = ["image/gif", "image/png", "image/jpeg"]

    def __init__(self, model_id, capabilities, parameters=(), limit=10):
        super().__init__(
            model_id, model_id, "", capabilities, list(parameters), limit
        )


class EditOnlyModel(CustomModel):
    """Rejects generation but accepts additional edit references."""

    max_reference_images_edit = 9


class TransparentModel(CustomModel):
    """Requires PNG output while transparency is enabled."""

    transparent_output_format = OutputFormat.PNG


def make_models() -> dict[str, DiscoveredModel]:
    """Create fresh models, since loading details changes them in place."""
    return {
        model.name: model
        for model in (
            build_model_from_record(make_record("test/standard", 10), []),
            build_model_from_record(make_record("test/single", 1), []),
            build_model_from_record(
                make_record("test/text-only", inputs=["text"]), []
            ),
            CustomModel("test/gif", ModelCapability.BOTH),
            EditOnlyModel("test/edit-only", ModelCapability.EDIT, limit=0),
            TransparentModel(
                "test/transparent",
                ModelCapability.BOTH,
                [
                    ParameterDefinition(
                        "output_format",
                        ParameterType.CHOICE,
                        "jpg",
                        choices=["jpg", "png"],
                    ),
                    ParameterDefinition(
                        "transparent_background", ParameterType.BOOLEAN, False
                    ),
                ],
            ),
        )
    }


# Generation references, additional edit references, reference MiB.
EXPECTED = {
    "test/standard": (10, 9, 10),
    "test/single": (1, 0, 10),
    "test/text-only": (0, 0, 10),
    "test/gif": (10, 9, 7),
    "test/edit-only": (0, 9, 7),
    "test/transparent": (10, 9, 7),
}


class OfflineTestCase(unittest.TestCase):
    """Replace the registry and block the network for every test."""

    def setUp(self):
        registry = patch.dict(
            "models._model_registry", make_models(), clear=True
        )
        registry.start()
        self.addCleanup(registry.stop)
        network = patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("Tests must not access the network"),
        )
        self.urlopen = network.start()
        self.addCleanup(network.stop)


class ValidationTests(OfflineTestCase):
    @classmethod
    def setUpClass(cls):
        cls.png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
            "/x8AAwMCAO+aPd8AAAAASUVORK5CYII="
        )
        cls.formats = {
            "png": cls.png,
            "jpeg": base64.b64decode(
                "/9j/4AAQSkZJRgABAgAAAQABAAD/wAARCAADAAIDAREAAhEBAxEB/9sAQwAD"
                "AgIDAgIDAwMDBAMDBAUIBQUEBAUKBwcGCAwKDAwLCgsLDQ4SEA0OEQ4LCxAW"
                "EBETFBUVFQwPFxgWFBgSFBUU/9sAQwEDBAQFBAUJBQUJFA0LDRQUFBQUFBQU"
                "FBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQU"
                "/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIE"
                "AwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2Jy"
                "ggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlq"
                "c3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLD"
                "xMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEB"
                "AQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3"
                "AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcY"
                "GRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6"
                "goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK"
                "0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDxKvij"
                "+4D/2Q=="
            ),
            "webp": base64.b64decode(
                "UklGRpYAAABXRUJQVlA4TIoAAAAvAYAAAM1VICICHogEAAAAAIABAAAADAAA"
                "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAHggAQAAAAAA5x8AAAAAAAAA"
                "AAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAA4IEEAAAAAACcfwCAAAAAAAAAAAAA"
                "AAAAAAAAAAAAAAAAAAAAAAAAAABA5Ac="
            ),
            "gif": base64.b64decode(
                "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
            ),
        }

    def setUp(self):
        super().setUp()
        self.models = get_all_models()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "reference.png"
        self.path.write_bytes(self.png)
        self.model = self.models["test/standard"]

    def make_api(self, model) -> Any:
        """Return a client whose network calls succeed with one image."""
        api: Any = OpenRouterImagesAPI("offline-test", model.name)
        api._bytes_to_pixbuf = Mock(return_value=Mock())
        body = json.dumps(
            {"data": [{"b64_json": base64.b64encode(b"output").decode()}]}
        ).encode()
        response = Mock(headers={"Content-Type": "application/json"})
        response.read.return_value = body
        self.urlopen.reset_mock(side_effect=True)
        self.urlopen.return_value.__enter__ = Mock(return_value=response)
        self.urlopen.return_value.__exit__ = Mock(return_value=False)
        return api

    def sent_payload(self) -> dict[str, Any]:
        """Decode the body of the only request sent."""
        self.urlopen.assert_called_once()
        return json.loads(self.urlopen.call_args.args[0].data)

    def sent_images(self) -> list[tuple[str, bytes]]:
        """Decode (MIME type, bytes) for each image in the only request."""
        images = []
        for part in self.sent_payload().get("input_references", []):
            self.assertEqual(part["type"], "image_url")
            header, data = part["image_url"]["url"].split(",", 1)
            self.assertTrue(header.startswith("data:"))
            self.assertTrue(header.endswith(";base64"))
            mime = header.removeprefix("data:").removesuffix(";base64")
            images.append((mime, base64.b64decode(data, validate=True)))
        return images

    def make_references(self, count):
        paths = []
        expected = []
        for index in range(count):
            path = Path(self.directory.name) / f"reference-{index}.png"
            data = self.png + f"reference-{index}".encode("ascii")
            path.write_bytes(data)
            paths.append(str(path))
            expected.append(("image/png", data))
        return paths, expected

    def test_registry_limits_and_modes(self):
        self.assertEqual(set(self.models), set(EXPECTED))
        for name, model in self.models.items():
            generation, editing, size = EXPECTED[name]
            with self.subTest(model=name):
                self.assertEqual(model.max_reference_images, generation)
                self.assertEqual(model.max_reference_images_edit, editing)
                self.assertEqual(model.max_file_size_mb, size)
                for mode, limit in (
                    ("generate", generation),
                    ("edit", editing),
                ):
                    if model.is_mode_supported(mode):
                        validate_request(model, mode, limit)
                        with self.assertRaises(InputValidationError):
                            validate_request(model, mode, limit + 1)
                    else:
                        with self.assertRaises(InputValidationError):
                            validate_request(model, mode, 0)

    def test_zero_limit_translations_preserve_literal_braces(self):
        for name, mode in (
            ("test/text-only", "generate"),
            ("test/single", "edit"),
        ):
            for message in ("Translated {literal} text", "Translated { text"):
                with self.subTest(model=name, message=message):
                    with (
                        patch("image_validation._", return_value=message),
                        self.assertRaises(InputValidationError) as error,
                    ):
                        validate_request(self.models[name], mode, 1)
                    self.assertEqual(str(error.exception), message)

    def test_detected_formats_for_every_model(self):
        for name, model in self.models.items():
            for format_name, data in self.formats.items():
                mime = "image/" + format_name
                with self.subTest(model=name, format=format_name):
                    if mime in model.supported_mime_types:
                        self.assertEqual(
                            validate_image(model, data, "reference"), mime
                        )
                    else:
                        with self.assertRaisesRegex(
                            InputValidationError, "unsupported file format"
                        ):
                            validate_image(model, data, "reference")

    def test_exact_file_size_limits_for_every_input_model(self):
        for name, model in self.models.items():
            if not model.supported_mime_types:
                continue
            with self.subTest(model=name):
                maximum = model.max_file_size_mb * 1024 * 1024
                data = self.png.ljust(maximum, b"\0")
                self.assertTrue(model.validate_file_size(maximum))
                self.path.write_bytes(data)
                with prepare_reference_image(model, str(self.path)) as image:
                    self.assertEqual(image.read(), data)
                self.path.write_bytes(data + b"x")
                with self.assertRaisesRegex(InputValidationError, "MiB"):
                    prepare_reference_image(model, str(self.path))
                self.assertFalse(model.validate_file_size(0))
                self.assertFalse(model.validate_file_size(-1))

    def test_reference_read_is_bounded(self):
        source = Mock()
        maximum = self.model.max_file_size_mb * 1024 * 1024
        source.read.return_value = self.png.ljust(maximum + 1, b"\0")
        with patch("image_validation.Path.open") as opened:
            opened.return_value.__enter__.return_value = source
            with self.assertRaisesRegex(InputValidationError, "MiB"):
                prepare_reference_image(self.model, str(self.path))
        source.read.assert_called_once_with(maximum + 1)
        opened.return_value.__exit__.assert_called_once()

    def test_reference_uses_model_size_validation_after_empty_check(self):
        for data in (b"", self.png):
            with self.subTest(empty=not data):
                self.path.write_bytes(data)
                message = "MiB" if data else "is empty"
                with (
                    patch.object(
                        self.model, "validate_file_size", return_value=False
                    ) as check,
                    self.assertRaisesRegex(InputValidationError, message),
                ):
                    prepare_reference_image(self.model, str(self.path))
                if data:
                    check.assert_called_once_with(len(data))
                else:
                    check.assert_not_called()

    def test_empty_and_unrecognized_files(self):
        for data, message in (
            (b"", "is empty"),
            (b"not an image", "unsupported file format"),
            (b"%PDF-1.7", "unsupported file format"),
            (b"RIFF\0\0\0\0WAVE", "unsupported file format"),
        ):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with self.assertRaisesRegex(InputValidationError, message):
                    prepare_reference_image(self.model, str(self.path))

    def test_complete_and_incomplete_signatures(self):
        for signature, mime in (
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff", "image/jpeg"),
            (b"GIF87a", "image/gif"),
            (b"GIF89a", "image/gif"),
            (b"RIFF\x20\0\0\0WEBP", "image/webp"),
        ):
            with self.subTest(signature=signature):
                self.assertEqual(detect_image_mime_type(signature), mime)
                for length in range(len(signature)):
                    self.assertIsNone(
                        detect_image_mime_type(signature[:length])
                    )

    def test_filenames_do_not_determine_mime_or_change_local_files(self):
        model = CustomModel("test/all-formats", ModelCapability.BOTH)
        model.supported_mime_types = [
            "image/" + format_name for format_name in self.formats
        ]
        for format_name, data in self.formats.items():
            extension = ".jpg" if format_name == "jpeg" else "." + format_name
            for filename in (
                "reference.jpg",
                "reference.txt",
                "reference.PNG",
                "reference",
                ".reference",
                "reference.tar.gz",
            ):
                with self.subTest(format=format_name, filename=filename):
                    path = Path(self.directory.name) / filename
                    path.write_bytes(data)
                    with prepare_reference_image(model, str(path)) as image:
                        self.assertEqual(
                            image.name, path.with_suffix(extension).name
                        )
                        self.assertEqual(image.tell(), 0)
                        self.assertEqual(image.read(), data)
                    self.assertEqual(path.read_bytes(), data)

    def test_input_validation_does_not_decode_images(self):
        self.path.write_bytes(self.png[:8] + b"not decodable image data")
        with (
            patch.object(
                GdkPixbuf,
                "PixbufLoader",
                side_effect=AssertionError("Inputs must not be decoded"),
            ),
            prepare_reference_image(self.model, str(self.path)) as image,
        ):
            self.assertEqual(image.read(), self.path.read_bytes())

    def test_import_registers_missing_and_incorrect_upload_mime_types(self):
        expected = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }
        module_path = (
            Path(__file__).resolve().parents[1] / "image_validation.py"
        )
        # Initialize the lazy database before replacing the host mappings.
        mimetypes.guess_type("initialize.png")
        for incorrect in (False, True):
            initial = (
                dict.fromkeys(expected, "application/octet-stream")
                if incorrect
                else {}
            )
            with (
                self.subTest(incorrect=incorrect),
                patch.dict(mimetypes.types_map, initial, clear=True),
            ):
                for extension, mime in expected.items():
                    self.assertNotEqual(
                        mimetypes.guess_type("upload" + extension)[0], mime
                    )
                # Keep the API's imported exception class intact.
                runpy.run_path(str(module_path))
                for extension, mime in expected.items():
                    self.assertEqual(
                        mimetypes.guess_type("upload" + extension)[0], mime
                    )

    @patch("api.get_model_settings", return_value={})
    def test_data_uris_use_detected_mime(self, _settings):
        for model in self.models.values():
            if not model.max_reference_images:
                continue
            for format_name, data in self.formats.items():
                mime = "image/" + format_name
                if mime not in model.supported_mime_types:
                    continue
                with self.subTest(model=model.name, format=format_name):
                    # The .png extension is wrong for every other format.
                    self.path.write_bytes(data)
                    api = self.make_api(model)
                    _result, error = api.generate_image("p", [str(self.path)])
                    self.assertIsNone(error)
                    self.assertEqual(self.sent_images(), [(mime, data)])

    def test_missing_directory_and_unreadable_paths(self):
        for path in (self.path.parent / "missing.png", self.path.parent):
            with self.assertRaisesRegex(InputValidationError, "Could not read"):
                prepare_reference_image(self.model, str(path))
        with (
            patch.object(Path, "open", side_effect=PermissionError),
            self.assertRaisesRegex(InputValidationError, "Could not read"),
        ):
            prepare_reference_image(self.model, str(self.path))

    def test_reference_is_an_unchanged_rewound_snapshot(self):
        with prepare_reference_image(self.model, str(self.path)) as image:
            self.path.write_bytes(b"changed after validation")
            self.assertEqual(image.tell(), 0)
            self.assertEqual(image.name, "reference.png")
            self.assertEqual(image.read(), self.png)

    def test_gif_bytes_are_preserved(self):
        gif = self.formats["gif"]
        # Two frames sharing the fixture's logical screen and color table.
        animated = gif[:19] + gif[19:-1] * 2 + gif[-1:]
        path = self.path.with_suffix(".gif")
        path.write_bytes(animated)
        model = self.models["test/gif"]
        with prepare_reference_image(model, str(path)) as image:
            self.assertEqual(image.read(), animated)

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_all_model_payloads_preserve_inputs(self, export, _settings):
        export.return_value = self.png
        for name, model in self.models.items():
            for mode in ("generate", "edit"):
                if not model.is_mode_supported(mode):
                    continue
                with self.subTest(model=name, mode=mode):
                    api = self.make_api(model)
                    limit = (
                        model.max_reference_images_edit
                        if mode == "edit"
                        else model.max_reference_images
                    )
                    references, expected = self.make_references(limit)
                    if mode == "edit":
                        expected.insert(0, ("image/png", self.png))
                        _result, error = api.edit_image(
                            Mock(), "prompt", references
                        )
                    else:
                        _result, error = api.generate_image(
                            "prompt", references
                        )
                    self.assertIsNone(error)
                    payload = self.sent_payload()
                    self.assertEqual(payload["model"], name)
                    self.assertEqual(payload["prompt"], "prompt")
                    self.assertEqual(self.sent_images(), expected)

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_request_snapshots_references_before_validation(
        self, export, _settings
    ):
        export.return_value = self.png
        for mode in ("generate", "edit"):
            for mutation_point in ("count", "reference"):
                with self.subTest(mode=mode, mutation_point=mutation_point):
                    api = self.make_api(self.model)
                    references, expected = self.make_references(3)
                    original_paths = references.copy()
                    if mode == "edit":
                        expected.insert(0, ("image/png", self.png))

                    def check_count(
                        model,
                        operation,
                        count,
                        mutation_point=mutation_point,
                        references=references,
                    ):
                        validate_request(model, operation, count)
                        if mutation_point == "count":
                            references.pop(0)

                    def prepare(
                        model,
                        path,
                        mutation_point=mutation_point,
                        references=references,
                        first_path=original_paths[0],
                    ):
                        snapshot = prepare_reference_image(model, path)
                        if mutation_point == "reference" and path == first_path:
                            references.pop(0)
                        return snapshot

                    with (
                        patch("api.validate_request", side_effect=check_count),
                        patch(
                            "api.prepare_reference_image", side_effect=prepare
                        ) as preparation,
                    ):
                        if mode == "edit":
                            _result, error = api.edit_image(
                                Mock(), "edit", references
                            )
                        else:
                            _result, error = api.generate_image(
                                "new", references
                            )
                    self.assertIsNone(error)
                    self.assertEqual(references, original_paths[1:])
                    self.assertEqual(
                        [args[0][1] for args in preparation.call_args_list],
                        original_paths,
                    )
                    self.assertEqual(self.sent_images(), expected)

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_invalid_requests_never_reach_openrouter(self, export, _settings):
        export.return_value = self.png
        for name, model in self.models.items():
            for mode in ("generate", "edit"):
                limit = (
                    model.max_reference_images_edit
                    if mode == "edit"
                    else model.max_reference_images
                )
                cases = [[str(self.path)] * (limit + 1), ["/missing.png"]]
                if not model.is_mode_supported(mode):
                    cases.append([])
                for references in cases:
                    with self.subTest(model=name, mode=mode, refs=references):
                        api = self.make_api(model)
                        if mode == "edit":
                            result, error = api.edit_image(
                                Mock(), "p", references
                            )
                        else:
                            result, error = api.generate_image("p", references)
                        self.assertIsNone(result)
                        self.assertTrue(error)
                        self.assertNotIn("Unexpected error", error)
                        self.urlopen.assert_not_called()

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_edit_checks_export_without_reference_size_cap(
        self, export, _settings
    ):
        canvas = Mock()
        canvas.get_width.return_value = 10000
        canvas.get_height.return_value = 10000
        for name, model in self.models.items():
            if not model.supports_editing():
                continue
            over_limit = model.max_file_size_mb * 1024 * 1024 + 1
            for data, valid in (
                (self.png, True),
                (b"invalid PNG", False),
                (self.png.ljust(over_limit, b"\0"), True),
            ):
                with self.subTest(model=name, size=len(data)):
                    export.return_value = data
                    api = self.make_api(model)
                    _result, error = api.edit_image(canvas, "edit selection")
                    export.assert_called_with(canvas)
                    self.assertEqual(error is None, valid)
                    if valid:
                        self.assertEqual(
                            self.sent_images(), [("image/png", data)]
                        )
                    else:
                        self.assertIn("unsupported file format", error)
                        self.urlopen.assert_not_called()
        canvas.get_width.assert_not_called()
        canvas.get_height.assert_not_called()

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_cancellation_at_every_progress_step(self, export, _settings):
        export.return_value = self.png
        for mode in ("generate", "edit"):
            for step in range(10):
                api = self.make_api(self.model)
                callback = Mock(side_effect=[True] * step + [False])
                references = [str(self.path)]
                if mode == "edit":
                    result, error = api.edit_image(
                        Mock(), "edit", references, callback
                    )
                else:
                    result, error = api.generate_image(
                        "new", references, callback
                    )
                if error is None:
                    # Only the final "complete" update cannot cancel.
                    self.assertEqual(callback.call_args.args[1], 1.0)
                    self.assertGreater(step, 0)
                    break
                with self.subTest(mode=mode, step=step):
                    self.assertIsNone(result)
                    self.assertEqual(error, "Operation cancelled")
                    # Requests are only sent once uploads are confirmed.
                    if callback.call_args.args[1] < 0.9:
                        self.urlopen.assert_not_called()
                    else:
                        self.urlopen.assert_called_once()
            else:
                self.fail("The operation never completed")

    @patch("api.get_model_settings", return_value={})
    @patch("api.integrator.export_current_region_to_bytes")
    def test_api_failures_are_reported(self, export, _settings):
        export.return_value = self.png
        for mode in ("generate", "edit"):
            for failure, message in (
                (
                    urllib.error.HTTPError(
                        "https://example.invalid",
                        400,
                        "Bad Request",
                        Mock(),
                        io.BytesIO(b'{"error": {"message": "bad input"}}'),
                    ),
                    "OpenRouter API error: bad input",
                ),
                (
                    urllib.error.HTTPError(
                        "https://example.invalid",
                        502,
                        "Bad Gateway",
                        Mock(),
                        io.BytesIO(b"<html>"),
                    ),
                    "OpenRouter API error: HTTP error 502",
                ),
                (urllib.error.URLError("offline"), "Network error: offline"),
                (RuntimeError("API failed"), "Unexpected error: API failed"),
            ):
                with self.subTest(mode=mode, message=message):
                    api = self.make_api(self.model)
                    self.urlopen.side_effect = failure
                    if mode == "edit":
                        result, error = api.edit_image(Mock(), "edit")
                    else:
                        result, error = api.generate_image("new")
                    self.assertIsNone(result)
                    self.assertEqual(error, message)

    def test_snapshots_close_after_encoding_or_failure(self):
        api = self.make_api(self.model)
        for fails in (False, True):
            with self.subTest(fails=fails):
                first, second = io.BytesIO(self.png), io.BytesIO(self.png)
                error = InputValidationError("bad reference")
                with patch(
                    "api.prepare_reference_image",
                    side_effect=[first, error if fails else second],
                ):
                    if fails:
                        with self.assertRaises(InputValidationError):
                            api._prepare_reference_parts(["1.png", "2.png"])
                    else:
                        parts = api._prepare_reference_parts(
                            ["1.png", "2.png"]
                        )
                        self.assertEqual(len(parts), 2)
                        self.assertTrue(second.closed)
                self.assertTrue(first.closed)

    @patch("api.get_model_settings", return_value={})
    def test_generation_without_references(self, _settings):
        for name, model in self.models.items():
            if model.supports_generation():
                with self.subTest(model=name):
                    api = self.make_api(model)
                    _result, error = api.generate_image("text only")
                    self.assertIsNone(error)
                    self.assertNotIn("input_references", self.sent_payload())

    def test_default_edit_count_reserves_main_image(self):
        model_type = type(self.model)
        for count in (0, 1, 2, 10):
            with (
                self.subTest(count=count),
                patch.object(
                    model_type,
                    "max_reference_images",
                    property(lambda _, count=count: count),
                ),
                patch.object(
                    model_type,
                    "max_reference_images_edit",
                    BaseModel.max_reference_images_edit,
                ),
            ):
                self.assertEqual(
                    self.model.max_reference_images_edit, max(0, count - 1)
                )


class DiscoveryTests(OfflineTestCase):
    def build(self, record, endpoints=()) -> DiscoveredModel:
        model = build_model_from_record(record, list(endpoints))
        assert model is not None
        return model

    def test_reference_limit_comes_from_strictest_endpoint(self):
        def endpoint(limit):
            return make_record("endpoint", limit)

        for limit, endpoints, expected in (
            (3, [], 3),
            (14, [endpoint(14), endpoint(5)], 5),
            (3, [endpoint(None)], 3),
            (None, [], DEFAULT_MAX_REFERENCE_IMAGES),
            (0, [], 0),
            (20, [], MAX_INPUT_REFERENCES),
        ):
            with self.subTest(limit=limit, expected=expected):
                model = self.build(make_record("test/m", limit), endpoints)
                self.assertEqual(model.max_reference_images, expected)
                self.assertEqual(
                    model.max_reference_images_edit, max(0, expected - 1)
                )

    def test_text_only_models_accept_no_images(self):
        # A published limit must not override missing image input support.
        for limit in (None, 10):
            with self.subTest(limit=limit):
                model = self.build(make_record("test/m", limit, ["text"]))
                self.assertTrue(model.supports_generation())
                self.assertFalse(model.supports_editing())
                self.assertEqual(model.max_reference_images, 0)
                self.assertEqual(model.max_reference_images_edit, 0)

    def test_records_without_image_output_are_ignored(self):
        record = make_record("test/m")
        record["architecture"]["output_modalities"] = ["text"]
        self.assertIsNone(build_model_from_record(record, []))
        self.assertIsNone(build_model_from_record({}, []))

    def test_parameters_are_supported_by_every_endpoint(self):
        ratio = {"type": "enum", "values": ["1:1", "16:9"]}
        count = {"type": "range", "min": 1, "max": 4}
        model = self.build(
            make_record("test/m", aspect_ratio=ratio, n=count, unknown=count),
            [
                make_record("a", 4, aspect_ratio=ratio, n=count),
                make_record("b", 4, n=count),
            ],
        )
        (parameter,) = model.get_parameter_definitions()
        self.assertEqual(parameter.name, "n")
        self.assertEqual(parameter.param_type, ParameterType.INTEGER)
        self.assertEqual((parameter.min_value, parameter.max_value), (1, 4))

        model = self.build(
            make_record("test/m", 4, aspect_ratio=ratio, unknown=count)
        )
        (parameter,) = model.get_parameter_definitions()
        self.assertEqual(parameter.param_type, ParameterType.CHOICE)
        self.assertEqual(parameter.choices, ["1:1", "16:9"])

    def test_optional_numbers_are_sent_only_when_set(self):
        # Descriptors as published by OpenRouter for these parameters.
        model = self.build(
            make_record(
                "test/numbers",
                seed={"type": "boolean"},
                output_compression={"type": "range", "min": 0, "max": 100},
                output_format={
                    "type": "enum",
                    "values": ["png", "jpeg", "webp"],
                },
            )
        )
        register_model(model)
        api = OpenRouterImagesAPI("offline-test", "test/numbers")
        for settings, expected in (
            ({}, {}),
            ({"seed": -1, "output_compression": -1}, {}),
            ({"seed": 0}, {"seed": 0}),
            ({"seed": 42}, {"seed": 42}),
            # Saved by versions that showed the seed as a checkbox.
            ({"seed": False}, {}),
            ({"seed": True}, {}),
            ({"output_compression": 80}, {}),
            (
                {"output_compression": 80, "output_format": "jpeg"},
                {"output_compression": 80},
            ),
            (
                {"output_compression": 0, "output_format": "webp"},
                {"output_compression": 0},
            ),
            ({"output_format": "jpeg"}, {}),
        ):
            with self.subTest(settings=settings):
                payload = api._build_request("p", None, settings)
                sent = {
                    key: payload[key]
                    for key in ("seed", "output_compression")
                    if key in payload
                }
                self.assertEqual(sent, expected)
                self.assertNotIsInstance(sent.get("seed"), bool)

    def test_discovery_lists_models_with_one_request(self):
        records = [make_record("vendor/a", 14), make_record("vendor/b", 3)]
        with patch(
            "models.discovery._request_json", return_value={"data": records}
        ) as request:
            self.assertEqual(discover_and_register("offline-test"), 2)
        request.assert_called_once()
        self.assertEqual(
            get_all_models()["vendor/a"].max_reference_images, 14
        )
        self.assertTrue(model_needs_details("vendor/a"))

        before = get_all_models()
        self.urlopen.side_effect = urllib.error.URLError("offline")
        self.assertEqual(discover_and_register("offline-test"), 0)
        self.assertEqual(discover_and_register(" "), 0)
        self.assertEqual(get_all_models(), before)

    def test_details_refine_a_model_once(self):
        ratio = {"type": "enum", "values": ["1:1", "16:9"]}
        count = {"type": "range", "min": 1, "max": 4}
        for endpoint, changed, limit, names in (
            (make_record("e", 9, n=count), True, 9, ["n"]),
            (
                make_record("e", 5, aspect_ratio=ratio, n=count),
                True,
                5,
                ["aspect_ratio", "n"],
            ),
            (
                make_record("e", 9, aspect_ratio=ratio, n=count),
                False,
                9,
                ["aspect_ratio", "n"],
            ),
        ):
            with self.subTest(limit=limit, names=names):
                model = self.build(
                    make_record("test/m", 9, aspect_ratio=ratio, n=count)
                )
                register_model(model)
                with patch(
                    "models.discovery._request_json",
                    return_value={"endpoints": [endpoint]},
                ) as request:
                    self.assertEqual(
                        load_model_details("offline-test", "test/m"), changed
                    )
                    self.assertFalse(load_model_details("k", "test/m"))
                request.assert_called_once()
                self.assertFalse(model_needs_details("test/m"))
                self.assertEqual(model.max_reference_images, limit)
                self.assertEqual(
                    [p.name for p in model.get_parameter_definitions()], names
                )

    def test_price_labels(self):
        def price(cost, unit="image", billable="output_image", **extra):
            return {
                "billable": billable,
                "unit": unit,
                "cost_usd": cost,
                **extra,
            }

        # Prices as published by OpenRouter, one list per endpoint.
        for endpoints, expected in (
            ([[price(0.04)]], "$0.04/image"),
            ([[price(0.0184, variant="1k")]], "$0.0184/image"),
            ([[price(0.13), price(0.17, variant="4k")]], "$0.13–0.17/image"),
            ([[price(0.2)], [price(0.05)]], "$0.05–0.20/image"),
            ([[price(0.01125)]], "$0.0113/image"),
            ([[price(0.00001)]], "<$0.0001/image"),
            ([[price(0)]], "$0.00/image"),
            ([[price(0.07, "megapixel")]], "$0.07/megapixel"),
            (
                [[price(0.014), price(0.001, "megapixel")]],
                "$0.014/image",
            ),
            (
                [[price(3e-07, "token", "input_image"), price(3e-05, "token")]],
                "$30.00/M tokens",
            ),
            # Reference images and surcharges are not the output price.
            (
                [[price(0.2, billable="input_reference"), price(0.15)]],
                "$0.15/image",
            ),
            ([[price(0.02, "request")]], ""),
            ([[price(None), price("0.1"), "unexpected"]], ""),
            ([[]], ""),
        ):
            with self.subTest(expected=expected):
                records = [
                    {**make_record("endpoint"), "pricing": pricing}
                    for pricing in endpoints
                ]
                model = self.build(make_record("test/m"))
                self.assertEqual(model.price_label, "")
                register_model(model)
                with patch(
                    "models.discovery._request_json",
                    return_value={"endpoints": records},
                ):
                    # A price alone does not require rebuilding the settings.
                    self.assertFalse(load_model_details("k", "test/m"))
                self.assertEqual(model.price_label, expected)

    def test_failed_details_keep_the_model_usable_and_retry(self):
        model = get_all_models()["test/standard"]
        for failure in (
            urllib.error.URLError("offline"),
            TimeoutError("read timed out"),
            RuntimeError("unexpected"),
        ):
            with self.subTest(failure=failure):
                self.urlopen.side_effect = failure
                self.assertFalse(load_model_details("k", model.name))
                self.assertEqual(model.max_reference_images, 10)
                self.assertTrue(model_needs_details(model.name))
        self.assertFalse(load_model_details("k", "test/unknown"))
        self.assertFalse(load_model_details("k", None))
        self.assertFalse(model_needs_details(None))

    def test_generation_waits_for_details(self):
        for mode in ("generate", "edit"):
            for cancelled in (False, True):
                with self.subTest(mode=mode, cancelled=cancelled):
                    threads: Any = DreamPrompterThreads(Mock(), Mock(), Mock())
                    calls = []

                    def details(
                        *args,
                        threads=threads,
                        calls=calls,
                        cancelled=cancelled,
                    ):
                        calls.append(("details", *args))
                        threads._cancel_requested = cancelled

                    def client(*args, calls=calls):
                        calls.append(("client", *args))
                        return Mock(
                            edit_image=Mock(return_value=(None, "stop")),
                            generate_image=Mock(return_value=(None, "stop")),
                        )

                    worker = (
                        threads._edit_image_worker
                        if mode == "edit"
                        else threads._generate_image_worker
                    )
                    with (
                        patch(
                            "dialog_threads.load_model_details",
                            side_effect=details,
                        ),
                        patch(
                            "dialog_threads.OpenRouterImagesAPI",
                            side_effect=client,
                        ),
                        patch("dialog_threads.GLib.idle_add"),
                    ):
                        worker("key", "prompt", [], "test/standard")
                    expected = [("details", "key", "test/standard")]
                    if not cancelled:
                        expected.append(("client", "key", "test/standard"))
                    self.assertEqual(calls, expected)


class DialogValidationTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        settings_patcher = patch("dialog_events.store_settings")
        self.store_settings = settings_patcher.start()
        self.addCleanup(settings_patcher.stop)
        self.handler: Any = DreamPrompterEventHandler.__new__(
            DreamPrompterEventHandler
        )
        self.handler.model = get_all_models()["test/standard"]
        self.handler.ui = Mock()
        self.handler.ui.selected_files = [f"{i}.png" for i in range(10)]
        self.handler.dialog = Mock()
        self.handler.dialog.get_current_mode.return_value = "edit"
        self.handler.show_error = Mock()
        self.handler.threads = Mock()
        self.handler.drawable = Mock()
        self.handler.dialog.get_api_key.return_value = "key"
        self.handler._discovery_timeout_id = None
        self.handler._discovery_in_flight = False
        self.handler._details_pending = set()
        # Background work only runs when a test calls run_background().
        self.background: list[Any] = []
        for target, replacement in (
            (
                "dialog_events.threading.Thread",
                lambda target, **_: Mock(
                    start=lambda: self.background.append(target)
                ),
            ),
            (
                "dialog_events.GLib.idle_add",
                lambda function, *args: function(*args),
            ),
        ):
            patcher = patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_background(self, index=0):
        self.background.pop(index)()

    def select(self, name):
        self.handler.ui.get_selected_model.return_value = name
        self.handler.on_model_changed(
            Mock(get_active_id=Mock(return_value=name))
        )

    def assert_loading(self, loading):
        self.handler.ui.set_model_loading.assert_called_with(loading)

    def test_selecting_a_model_loads_its_details(self):
        ui = self.handler.ui
        for changed in (True, False):
            with (
                self.subTest(changed=changed),
                patch(
                    "dialog_events.load_model_details", return_value=changed
                ) as load,
            ):
                self.select("test/standard")
                self.assert_loading(True)
                # Selecting it again must not start a second request.
                self.select("test/standard")
                self.assertEqual(len(self.background), 1)
                ui.update_model_settings_ui.reset_mock()
                self.run_background()
                load.assert_called_once_with("key", "test/standard")
                self.assertEqual(
                    ui.update_model_settings_ui.called, changed
                )
                self.assert_loading(False)

        with patch("dialog_events.model_needs_details", return_value=False):
            self.select("test/standard")
        self.assertEqual(self.background, [])
        self.assert_loading(False)

    def test_late_details_do_not_affect_another_model(self):
        ui = self.handler.ui
        with patch("dialog_events.load_model_details", return_value=True):
            self.select("test/standard")
            self.select("test/single")
            ui.update_model_settings_ui.reset_mock()
            self.run_background(0)
            ui.update_model_settings_ui.assert_not_called()
            self.assertEqual(self.handler.model.name, "test/single")
            # The selected model is still loading.
            self.assert_loading(True)
            self.run_background(0)
            ui.update_model_settings_ui.assert_called_once_with(
                self.handler.model
            )
            self.assert_loading(False)

    def test_discovery_shows_progress_and_result(self):
        ui = self.handler.ui
        ui.get_selected_model.return_value = None
        for registered in (2, 0):
            with (
                self.subTest(registered=registered),
                patch(
                    "dialog_events.discover_and_register",
                    return_value=registered,
                ),
            ):
                self.handler.model = None
                ui.refresh_model_dropdown.reset_mock()
                self.handler.discover_now()
                ui.set_model_message.assert_called_with("Loading models...")
                self.assert_loading(True)
                self.handler.on_generate(Mock())
                message = self.handler.show_error.call_args.args[0]
                self.assertIn("still loading", message)

                self.run_background()
                self.assert_loading(False)
                if registered:
                    ui.refresh_model_dropdown.assert_called_once()
                    # Prices are covered separately.
                    self.background.clear()
                else:
                    ui.refresh_model_dropdown.assert_not_called()
                    message = ui.set_model_message.call_args.args[0]
                    self.assertIn("Could not load models", message)

    def test_prices_load_for_every_model_after_the_list(self):
        ui = self.handler.ui
        ui.get_selected_model.return_value = "test/single"
        with (
            patch("dialog_events.discover_and_register", return_value=6),
            patch(
                "dialog_events.load_model_details",
                side_effect=lambda _key, name: name != "test/gif",
            ) as load,
        ):
            self.handler.discover_now()
            self.run_background()
            ui.refresh_model_dropdown.assert_called_once()
            load.assert_not_called()
            while self.background:
                self.run_background()
        names = {n for n in get_all_models() if model_needs_details(n)}
        self.assertGreater(len(names), 1)
        self.assertEqual({c.args[1] for c in load.call_args_list}, names)
        self.assertEqual(load.call_count, len(names))
        self.assertEqual(
            {c.args[0] for c in ui.update_model_price.call_args_list}, names
        )
        # Only the selected model's settings are visible.
        ui.update_model_settings_ui.assert_called_once_with(
            get_all_models()["test/single"]
        )

    def test_key_edited_during_discovery_is_not_ignored(self):
        self.handler.ui.get_selected_model.return_value = None
        with (
            patch("dialog_events.discover_and_register", return_value=2),
            patch("dialog_events.GLib.timeout_add") as schedule,
        ):
            self.handler.discover_now()
            self.handler.dialog.get_api_key.return_value = "new key"
            self.handler.on_api_key_changed(Mock())
            schedule.assert_not_called()
            self.run_background()
            schedule.assert_called_once()
        self.handler.ui.refresh_model_dropdown.assert_not_called()

    def test_refresh_restores_the_preferred_model(self):
        for current, preferred, expected in (
            ("test/gif", "test/single", "test/gif"),
            (None, "test/single", "test/single"),
            ("test/removed", "test/single", "test/single"),
            # The fallback is the default model, here the first registered.
            (None, "test/removed", "test/standard"),
            (None, None, "test/standard"),
        ):
            with self.subTest(current=current, preferred=preferred):
                ui: Any = DreamPrompterUI()
                ui.has_image = True
                ui.model_dropdown = Mock()
                ui.model_dropdown.get_active_id.return_value = current
                ui.preferred_model = preferred
                ui.refresh_model_dropdown()
                ui.model_dropdown.set_active_id.assert_called_once_with(
                    expected
                )

    def test_mode_and_model_changes_preserve_all_references(self):
        files = self.handler.ui.selected_files.copy()
        self.handler.on_mode_changed(Mock())
        self.assertEqual(self.handler.ui.selected_files, files)
        self.handler.on_model_changed(
            Mock(get_active_id=Mock(return_value="test/text-only"))
        )
        self.assertEqual(self.handler.ui.selected_files, files)
        self.handler.ui.update_files_display.assert_called()

    def test_events_before_discovery_are_safe(self):
        self.handler.model = None
        for mode in ("generate", "edit"):
            with self.subTest(mode=mode):
                self.handler.dialog.get_current_mode.return_value = mode
                self.handler.show_error.reset_mock()
                edit_radio = self.handler.ui.edit_mode_radio
                edit_radio.get_active.return_value = mode == "edit"
                self.handler.on_mode_changed(Mock())
                self.handler.ui.generate_btn.set_label.assert_called_with(
                    "Generate Edit" if mode == "edit" else "Generate Image"
                )
                self.handler.update_ui_limits()
                self.handler.on_generate(Mock())
                self.handler.show_error.assert_called_once()
                message = self.handler.show_error.call_args.args[0]
                self.assertIn("No models available", message)
        self.assertEqual(self.handler.threads.mock_calls, [])
        self.store_settings.assert_not_called()

    def test_excess_references_block_submission(self):
        self.handler.on_generate(Mock())
        self.handler.show_error.assert_called_once()
        self.handler.threads.start_edit_thread.assert_not_called()
        self.store_settings.assert_not_called()

    def test_settings_remain_mocked_when_validation_is_bypassed(self):
        self.handler.ui.selected_files = [f"{i}.png" for i in range(11)]
        for mode in ("generate", "edit"):
            with self.subTest(mode=mode):
                self.handler.dialog.get_current_mode.return_value = mode
                self.store_settings.reset_mock()
                with (
                    patch("dialog_events.validate_request") as validate,
                    patch(
                        "settings.get_config_file",
                        side_effect=AssertionError(
                            "Tests must not access the real settings path"
                        ),
                    ) as config_path,
                ):
                    self.handler.on_generate(Mock())
                validate.assert_called_once_with(self.handler.model, mode, 11)
                self.store_settings.assert_called_once()
                config_path.assert_not_called()
                self.handler.show_error.assert_not_called()
                start = getattr(self.handler.threads, f"start_{mode}_thread")
                start.assert_called_once()

    def test_submission_snapshots_references(self):
        for mode in ("generate", "edit"):
            with self.subTest(mode=mode):
                self.handler.dialog.get_current_mode.return_value = mode
                self.handler.ui.selected_files = ["first.png", "second.png"]
                expected = self.handler.ui.selected_files.copy()
                self.handler.on_generate(Mock())
                start = getattr(self.handler.threads, f"start_{mode}_thread")
                start.assert_called_once()
                submitted = start.call_args.args[2]
                self.assertIsNot(submitted, self.handler.ui.selected_files)
                self.handler.ui.selected_files.pop(0)
                self.assertEqual(submitted, expected)

    def test_processing_disables_reference_removal(self):
        ui = DreamPrompterUI()
        files_listbox = Mock()
        ui.files_listbox = files_listbox
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                ui.set_ui_enabled(enabled)
                files_listbox.set_sensitive.assert_called_once_with(enabled)
                files_listbox.reset_mock()

    def test_status_label_fills_available_width_and_wraps(self):
        ui = DreamPrompterUI()
        with (
            patch("dialog_gtk.Gtk.Box"),
            patch("dialog_gtk.Gtk.Label") as create_label,
            patch("dialog_gtk.Gtk.ProgressBar"),
        ):
            ui._create_status_section()

        label = create_label.return_value
        label.set_halign.assert_called_once_with(Gtk.Align.FILL)
        label.set_xalign.assert_called_once_with(0)
        label.set_line_wrap.assert_called_once_with(True)
        label.set_line_wrap_mode.assert_called_once_with(
            Pango.WrapMode.WORD_CHAR
        )
        label.set_max_width_chars.assert_called_once_with(70)

    def test_translated_choice_labels_keep_api_ids(self):
        ui = DreamPrompterUI()
        parameter = ParameterDefinition(
            "quality",
            ParameterType.CHOICE,
            "medium",
            choices=["medium", "high"],
            choice_labels={"medium": "T-Medium"},
        )
        for value, label in (("medium", "T-Medium"), ("high", "high")):
            with (
                self.subTest(value=value),
                patch("dialog_gtk.Gtk.Box"),
                patch("dialog_gtk.Gtk.Label"),
                patch("dialog_gtk.Gtk.ComboBoxText") as combo,
            ):
                ui._create_parameter_widget(parameter, value)
                combo.return_value.append.assert_any_call(value, label)
                combo.return_value.set_active_id.assert_called_once_with(value)

    @patch("dialog_gtk.ModelParameterManager")
    def test_transparency_preserves_output_format_preference(self, manager):
        if not Gtk.init_check()[0]:
            self.skipTest("GTK display required for dropdown signals")

        model = get_all_models()["test/transparent"]
        ui = DreamPrompterUI()
        ui.model_settings_section = Gtk.Box()
        ui.model_dropdown = Mock(get_active_id=Mock(return_value=model.name))
        settings = {"output_format": "jpg", "transparent_background": True}
        values = manager.return_value
        values.get_all_parameter_values.return_value = settings
        values.set_parameter_value.side_effect = settings.__setitem__

        for mode in ("generate", "edit"):
            with self.subTest(mode=mode):
                ui.update_model_settings_ui(model, mode)
                output = ui.model_settings_widgets["output_format"]
                toggle = ui.model_settings_widgets["transparent_background"]
                self.assertFalse(output.get_sensitive())
                self.assertEqual(output.get_active_id(), "png")
                self.assertEqual(settings["output_format"], "jpg")

                toggle.set_active(False)
                self.assertTrue(output.get_sensitive())
                self.assertEqual(output.get_active_id(), "jpg")
                output.set_active_id("png")
                toggle.set_active(True)
                toggle.set_active(False)
                self.assertEqual(output.get_active_id(), "png")

                output.set_active_id("jpg")
                toggle.set_active(True)
                self.assertFalse(output.get_sensitive())
                self.assertEqual(output.get_active_id(), "png")
                self.assertEqual(settings["output_format"], "jpg")
                self.assertTrue(settings["transparent_background"])

    def test_chooser_rejects_entire_excess_batch(self):
        self.handler.ui.selected_files = ["existing.png"]
        chooser = Mock()
        chooser.run.return_value = Gtk.ResponseType.OK
        chooser.get_filenames.return_value = [f"{i}.png" for i in range(9)]
        with patch("dialog_events.Gtk.FileChooserDialog", return_value=chooser):
            self.handler.on_select_files(Mock())
        self.assertEqual(self.handler.ui.selected_files, ["existing.png"])
        self.handler.show_error.assert_called_once()
        message = self.handler.show_error.call_args.args[0]
        self.assertIn("No files were added", message)
        self.assertIn(
            "Already selected: 1; requested: 9; available slots: 8", message
        )
        chooser.destroy.assert_called_once()

    def test_chooser_accepts_exact_capacity_and_cancel_preserves_selection(
        self,
    ):
        for response in (Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL):
            with self.subTest(response=response):
                self.handler.ui.selected_files = ["existing.png"]
                chooser = Mock()
                chooser.run.return_value = response
                files = [f"{i}.png" for i in range(8)]
                chooser.get_filenames.return_value = files
                supported_filter, all_files = Mock(), Mock()
                with (
                    patch(
                        "dialog_events.Gtk.FileChooserDialog",
                        return_value=chooser,
                    ),
                    patch(
                        "dialog_events.Gtk.FileFilter",
                        side_effect=[supported_filter, all_files],
                    ),
                ):
                    self.handler.on_select_files(Mock())
                expected = ["existing.png"]
                if response == Gtk.ResponseType.OK:
                    expected += files
                else:
                    chooser.get_filenames.assert_not_called()
                self.assertEqual(self.handler.ui.selected_files, expected)
                self.handler.show_error.assert_not_called()
                all_files.set_name.assert_called_once_with("All Files")
                all_files.add_pattern.assert_called_once_with("*")
                chooser.add_filter.assert_any_call(all_files)
                chooser.destroy.assert_called_once()

    def test_zero_references_have_mode_specific_errors_and_help(self):
        edit_message = "This model accepts no additional images in edit mode."
        for name, mode, error_message in (
            ("test/single", "edit", edit_message),
            (
                "test/text-only",
                "generate",
                "This model does not support reference images",
            ),
        ):
            with self.subTest(model=name):
                self.handler.model = get_all_models()[name]
                self.handler.dialog.get_current_mode.return_value = mode
                self.handler.ui.selected_files = ["reference"]
                self.handler.update_ui_limits()
                message = (
                    self.handler.ui.images_help_label.set_markup.call_args.args[
                        0
                    ]
                )
                self.assertIn(error_message, message)
                self.assertIn("Remove the selected reference images", message)
                self.assertNotIn("Maximum 0", message)
                with self.assertRaises(InputValidationError) as error:
                    validate_request(self.handler.model, mode, 1)
                self.assertEqual(str(error.exception), error_message)
                validate_request(self.handler.model, mode, 0)
                self.handler.show_error.reset_mock()
                self.handler.on_generate(Mock())
                self.handler.show_error.assert_called_once_with(error_message)
                self.handler.threads.start_generate_thread.assert_not_called()
                self.handler.threads.start_edit_thread.assert_not_called()
                self.store_settings.assert_not_called()
                if mode == "edit":
                    validate_request(self.handler.model, "generate", 1)

    def test_help_escapes_errors(self):
        with patch(
            "dialog_events.validate_request",
            side_effect=InputValidationError("<bad> & invalid"),
        ):
            self.handler.update_ui_limits()
        message = self.handler.ui.images_help_label.set_markup.call_args.args[0]
        self.assertIn("&lt;bad&gt; &amp; invalid", message)
        self.assertNotIn("<bad>", message)

    def test_clear_and_remove_refresh_limits(self):
        self.handler.ui.selected_files = ["first", "second"]
        with patch.object(self.handler, "update_ui_limits") as update:
            self.handler.on_remove_file(Mock(), "first")
            self.assertEqual(self.handler.ui.selected_files, ["second"])
            update.assert_called_once()
            update.reset_mock()
            self.handler.on_clear_files(Mock())
            self.assertEqual(self.handler.ui.selected_files, [])
            update.assert_called_once()

    def test_size_warning_uses_selected_model(self):
        ui = DreamPrompterUI.__new__(DreamPrompterUI)
        with (
            patch("dialog_gtk.os.path.getsize", return_value=8 * 1024 * 1024),
            patch.object(ui, "get_selected_model") as selected,
        ):
            selected.return_value = "test/gif"
            self.assertIn(
                "Max Size Exceeded", ui._get_display_filename("a.png")
            )
            selected.return_value = "test/standard"
            self.assertNotIn(
                "Max Size Exceeded", ui._get_display_filename("a.png")
            )


if __name__ == "__main__":
    unittest.main()
