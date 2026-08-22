"""
GPT Image 1 model implementation
OpenAI's image generation model.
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


class GPTImageModel(BaseModel):
    """OpenAI GPT Image 1 model implementation for OpenRouter"""

    @property
    def capabilities(self) -> ModelCapability:
        """Supports generation only"""
        return ModelCapability.GENERATE

    @property
    def default_output_format(self) -> OutputFormat:
        """Default output format for generated images"""
        return OutputFormat.WEBP

    @property
    def description(self) -> str:
        """Model description"""
        return _("OpenAI's advanced image generation model")

    @property
    def display_name(self) -> str:
        """Human-readable model name"""
        return _("GPT Image 1")

    @property
    def max_file_size_mb(self) -> int:
        """Plugin size limit per reference file in MiB, not GIMP exports."""
        return 10

    @property
    def max_reference_images(self) -> int:
        """Maximum number of reference images for generation"""
        return 10

    @property
    def max_reference_images_edit(self) -> int:
        """Maximum number of reference images for editing"""
        return 0

    @property
    def name(self) -> str:
        """OpenRouter model name/identifier"""
        return "openai/gpt-image-1"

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
                description=_("The aspect ratio of the generated image"),
                choices=["1:1", "3:2", "2:3"],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="n",
                param_type=ParameterType.INTEGER,
                default_value=1,
                label=_("Number of Images"),
                description=_("Number of images to generate (1-10)"),
                min_value=1,
                max_value=10,
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="quality",
                param_type=ParameterType.CHOICE,
                default_value="auto",
                label=_("Quality"),
                description=_("The quality of the generated image"),
                choices=["low", "medium", "high", "auto"],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="background",
                param_type=ParameterType.CHOICE,
                default_value="auto",
                label=_("Background"),
                description=_(
                    "Set whether the background is transparent or opaque"
                ),
                choices=["auto", "transparent", "opaque"],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="output_compression",
                param_type=ParameterType.INTEGER,
                default_value=90,
                label=_("Output Compression"),
                description=_("Compression level (0-100%)"),
                min_value=0,
                max_value=100,
                supported_modes=[ParameterMode.GENERATE],
            ),
        ]


gpt_image = GPTImageModel()
register_model(gpt_image)