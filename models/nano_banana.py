"""
Nano Banana (Google Gemini 2.5 Flash Image) model implementation
Google's image generation and editing model for fast conversational
workflows. Served through the OpenRouter Images API.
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


class NanaBananaModel(BaseModel):
    """Google Gemini 2.5 Flash Image model implementation for OpenRouter"""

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
            "Google's image generation model for fast, conversational "
            "workflows"
        )

    @property
    def display_name(self) -> str:
        """Human-readable model name"""
        return _("Nano Banana (Gemini 2.5 Flash Image)")

    @property
    def max_file_size_mb(self) -> int:
        """Plugin size limit per reference file in MiB, not GIMP exports."""
        return 7

    @property
    def max_reference_images(self) -> int:
        """Maximum number of reference images for generation"""
        return 10

    @property
    def max_reference_images_edit(self) -> int:
        """Maximum number of reference images for editing"""
        return 9

    @property
    def name(self) -> str:
        """OpenRouter model name/identifier"""
        return "google/gemini-2.5-flash-image"

    @property
    def supported_mime_types(self) -> list[str]:
        """Input formats accepted by the plugin for this model."""
        return ["image/png", "image/jpeg", "image/webp"]

    def get_parameter_definitions(self) -> list[ParameterDefinition]:
        """Get list of configurable parameters for this model"""
        return [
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


nano_banana = NanaBananaModel()
register_model(nano_banana)