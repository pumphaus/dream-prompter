"""
Model factory for Dream Prompter plugin
Provides easy access to model instances and management
"""

# Import discovery to register models at runtime (no static model files)
from . import (
    BaseModel,
    get_all_models,
    get_model,
)
from .discovery import (
    DiscoveredModel,  # noqa: F401
    discover_and_register,  # noqa: F401
    load_model_details,  # noqa: F401
    model_needs_details,  # noqa: F401
)


class ModelFactory:
    """Factory class for creating and managing model instances"""

    def __init__(self):
        """Initialize the model factory"""
        self._default_model = "google/gemini-2.5-flash-image"

    def get_available_models(self) -> dict[str, BaseModel]:
        """
        Get all available model instances

        Returns:
            Dictionary of model name -> model instance
        """
        return get_all_models()

    def get_compatible_models(self, mode: str) -> dict[str, BaseModel]:
        """
        Get models compatible with a specific mode

        Args:
            mode: Operation mode ("generate" or "edit")

        Returns:
            Dictionary of compatible models
        """
        all_models = self.get_available_models()
        return {
            name: model
            for name, model in all_models.items()
            if model.is_mode_supported(mode)
        }

    def get_default_model(self) -> BaseModel:
        """
        Get the default model instance.

        Falls back to the first available model when the named default is
        not in the registry (e.g. before discovery has completed).

        Returns:
            Default model instance

        Raises:
            RuntimeError: If no models are registered at all
        """
        model = get_model(self._default_model)
        if model:
            return model
        models = get_all_models()
        if models:
            return next(iter(models.values()))
        raise RuntimeError(
            f"Default model '{self._default_model}' not found"
        )

    def get_models_for_context(
        self, has_image: bool = False
    ) -> dict[str, BaseModel]:
        """
        Get models appropriate for the current context

        Args:
            has_image: Whether an image is currently open in GIMP

        Returns:
            Dictionary of model name -> model instance filtered by context
        """
        all_models = self.get_available_models()
        filtered_models = {}

        for name, model in all_models.items():
            if has_image:
                if model.supports_editing() or model.supports_generation():
                    filtered_models[name] = model
            else:
                if model.supports_generation():
                    filtered_models[name] = model

        return filtered_models

    def get_model_by_name(self, name: str) -> BaseModel | None:
        """
        Get a model instance by name

        Args:
            name: Model name (e.g., 'google/gemini-2.5-flash-image')

        Returns:
            Model instance or None if not found
        """
        return get_model(name)


model_factory = ModelFactory()


def get_compatible_models(mode: str) -> dict[str, BaseModel]:
    """Convenience function to get compatible models"""
    return model_factory.get_compatible_models(mode)


def get_default_model() -> BaseModel:
    """Convenience function to get the default model"""
    return model_factory.get_default_model()


def get_models_for_context(has_image: bool = False) -> dict[str, BaseModel]:
    """Convenience function to get models for context"""
    return model_factory.get_models_for_context(has_image)


def get_model_by_name(name: str) -> BaseModel | None:
    """Convenience function to get a model by name"""
    return model_factory.get_model_by_name(name)
