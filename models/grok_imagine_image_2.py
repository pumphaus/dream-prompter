"""
Grok Imagine Image 2 model implementation
xAI's general-purpose image generation and editing model with support
for real-world entities, brands, places, and named objects.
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


class GrokImagineImage2Model(BaseModel):
    """xAI Grok Imagine Image 2 model implementation for OpenRouter"""

    @property
    def capabilities(self) -> ModelCapability:
        """Supports generation and editing"""
        return ModelCapability.BOTH

    @property
    def default_output_format(self) -> OutputFormat:
        """Default output format for generated images"""
        return OutputFormat.PNG

    @property
    def description(self) -> str:
        """Model description"""
        return _(
            "xAI's general-purpose image generation and editing model"
        )

    @property
    def display_name(self) -> str:
        """Human-readable model name"""
        return _("Grok Imagine Image 2")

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
        return "x-ai/grok-imagine-image-2.0"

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
                    "16:9",
                    "9:16",
                    "4:3",
                    "3:4",
                    "3:2",
                    "2:3",
                    "2:1",
                    "1:2",
                    "19.5:9",
                    "9:19.5",
                    "20:9",
                    "9:20",
                    "auto",
                ],
                supported_modes=[ParameterMode.GENERATE],
            ),
            ParameterDefinition(
                name="resolution",
                param_type=ParameterType.CHOICE,
                default_value="2K",
                label=_("Resolution"),
                description=_("Resolution of the generated image"),
                choices=["1K", "2K"],
                supported_modes=[ParameterMode.BOTH],
            ),
            ParameterDefinition(
                name="quality",
                param_type=ParameterType.CHOICE,
                default_value="medium",
                label=_("Quality"),
                description=_(
                    "Generation quality. Medium produces the best "
                    "results, low is faster and cheaper."
                ),
                choices=["low", "medium"],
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


grok_imagine_image_2 = GrokImagineImage2Model()
register_model(grok_imagine_image_2)