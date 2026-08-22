"""
Qwen Image 3 Pro model implementation
Qwen's next-generation image generation and editing model with enhanced
text rendering, realism, and semantic adherence.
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


class QwenImageModel(BaseModel):
    """Qwen Image 3 Pro model implementation for OpenRouter"""

    @property
    def capabilities(self) -> ModelCapability:
        """Supports generation and editing"""
        return ModelCapability.BOTH

    @property
    def default_output_format(self) -> OutputFormat:
        """Default output format for generated images"""
        return OutputFormat.WEBP

    @property
    def description(self) -> str:
        """Model description"""
        return _(
            "Qwen's next-generation model with enhanced text rendering"
        )

    @property
    def display_name(self) -> str:
        """Human-readable model name"""
        return _("Qwen Image 3 Pro")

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
        return 9

    @property
    def name(self) -> str:
        """OpenRouter model name/identifier"""
        return "qwen/qwen-image-3-pro"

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
                description=_("Aspect ratio for the generated image"),
                choices=[
                    "1:1",
                    "16:9",
                    "9:16",
                    "4:3",
                    "3:4",
                    "3:2",
                    "2:3",
                    "2:1",
                    "1:2",
                ],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="resolution",
                param_type=ParameterType.CHOICE,
                default_value="1K",
                label=_("Resolution"),
                description=_("Resolution of the generated image"),
                choices=["1K", "2K"],
                supported_modes=[ParameterMode.BOTH],
            ),
            ParameterDefinition(
                name="seed",
                param_type=ParameterType.INTEGER,
                default_value=-1,
                label=_("Seed"),
                description=_("Set a seed for reproducibility (-1 = random)"),
                step=1,
                min_value=-1,
                max_value=2147483647,
                supported_modes=[ParameterMode.BOTH],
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


qwen_image = QwenImageModel()
register_model(qwen_image)