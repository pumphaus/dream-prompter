"""
Nano Banana Pro (Google Gemini 3 Pro) model implementation
Google's state-of-the-art image generation and editing model.
Served through the OpenRouter Images API.
"""


from i18n import _

from . import (
    BaseModel,
    ModelCapability,
    OutputFormat,
    ParameterDefinition,
    ParameterMode,
    ParameterType,
    register_model,
)


class NanoBananaProModel(BaseModel):
    """Google Gemini 3 Pro Image model implementation for OpenRouter"""

    @property
    def capabilities(self) -> ModelCapability:
        """Supports editing and generation"""
        return ModelCapability.BOTH

    @property
    def default_output_format(self) -> OutputFormat:
        """Default output format for generated images"""
        return OutputFormat.JPEG

    @property
    def description(self) -> str:
        """Model description"""
        return _(
            "Google's state of the art image generation and editing model"
        )

    @property
    def display_name(self) -> str:
        """Human-readable model name"""
        return _("Nano Banana Pro (Gemini 3 Pro)")

    @property
    def max_file_size_mb(self) -> int:
        """Plugin size limit per reference file in MiB, not GIMP exports."""
        return 10

    @property
    def max_reference_images(self) -> int:
        """Maximum number of reference images for generation"""
        return 14

    @property
    def max_reference_images_edit(self) -> int:
        """Maximum number of reference images for editing"""
        return 13

    @property
    def name(self) -> str:
        """OpenRouter model name/identifier"""
        return "google/gemini-3-pro-image"

    @property
    def supported_mime_types(self) -> list[str]:
        """Input formats accepted by the plugin for this model."""
        return ["image/png", "image/jpeg", "image/webp"]

    def get_parameter_definitions(self) -> list[ParameterDefinition]:
        """Get list of configurable parameters for this model"""
        return [
            ParameterDefinition(
                name="resolution",
                param_type=ParameterType.CHOICE,
                default_value="2K",
                label=_("Resolution"),
                description=_("Resolution of the generated image"),
                choices=["1K", "2K", "4K"],
                supported_modes=[ParameterMode.BOTH],
            ),
            ParameterDefinition(
                name="aspect_ratio",
                param_type=ParameterType.CHOICE,
                default_value="1:1",
                label=_("Aspect Ratio"),
                description=_("Aspect ratio of the generated image"),
                choices=[
                    "1:1",
                    "2:3",
                    "3:2",
                    "3:4",
                    "4:3",
                    "4:5",
                    "5:4",
                    "9:16",
                    "16:9",
                    "21:9",
                ],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="n",
                param_type=ParameterType.INTEGER,
                default_value=1,
                label=_("Number of Images"),
                description=_("Number of images to generate"),
                min_value=1,
                max_value=10,
                supported_modes=[ParameterMode.BOTH],
            ),
        ]


nano_banana_pro = NanoBananaProModel()
register_model(nano_banana_pro)