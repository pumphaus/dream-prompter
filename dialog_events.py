"""
Event handlers for Dream Prompter dialog
Handles all user interactions and UI events
"""

import queue
import threading

from gi.repository import GLib, Gtk

from dialog_threads import DreamPrompterThreads
from i18n import _, ngettext
from image_validation import InputValidationError, validate_request
from models.factory import (
    discover_and_register,
    get_all_models,
    get_default_model,
    get_model_by_name,
    load_model_details,
    model_needs_details,
)
from settings import load_settings, store_settings

# Delay (ms) after the user stops typing an API key before triggering model
# discovery, so we don't fire an HTTP request on every keystroke.
API_KEY_DISCOVERY_DEBOUNCE_MS = 700

# Parallel requests used to load the prices of all models.
PRICE_WORKERS = 8

MIME_TYPE_LABELS = {
    "image/gif": "GIF",
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WebP",
}


class DreamPrompterEventHandler:
    """Handles all events for the Dream Prompter dialog"""

    def __init__(self, dialog, ui, image=None, drawable=None):
        """Initialize event handler"""
        self.dialog = dialog
        self.ui = ui
        self.image = image
        self.drawable = drawable
        self.ui.event_handler = self
        try:
            self.model = get_default_model()
        except RuntimeError:
            # Registry is empty until async discovery populates it.
            self.model = None
        self._discovery_timeout_id = None
        self._discovery_in_flight = False
        self._details_pending: set[str] = set()

        self.threads = DreamPrompterThreads(ui, image, drawable)
        self.threads.set_callbacks(
            {"on_success": self.close_on_success, "on_error": self.show_error}
        )

        settings = load_settings()
        if self.ui.toggle_visibility_btn and self.ui.api_key_entry:
            is_visible = settings.get("api_key_visible", False)
            self.ui.toggle_visibility_btn.set_active(is_visible)
            self.on_toggle_visibility(self.ui.toggle_visibility_btn)

        def after_init():
            if self.ui.api_key_entry:
                self.ui.api_key_entry.select_region(0, 0)
            if self.ui.prompt_textview:
                self.ui.prompt_textview.grab_focus()

            # Update self.model to match the selected model in the dropdown
            if self.ui.model_dropdown:
                selected_model_name = self.ui.model_dropdown.get_active_id()
                if selected_model_name:
                    selected_model = get_model_by_name(selected_model_name)
                    if selected_model:
                        self.model = selected_model

            self.update_ui_limits()
            self.update_generate_button_state()

        GLib.idle_add(after_init)

    def close_on_success(self):
        """Close dialog on successful completion"""
        self.dialog.response(Gtk.ResponseType.OK)

    def connect_all_signals(self):
        """Connect all UI signals to handlers"""
        if self.ui.model_dropdown:
            self.ui.model_dropdown.connect("changed", self.on_model_changed)

        if self.ui.edit_mode_radio:
            self.ui.edit_mode_radio.connect("toggled", self.on_mode_changed)
        if self.ui.generate_mode_radio:
            self.ui.generate_mode_radio.connect("toggled", self.on_mode_changed)

        if self.ui.toggle_visibility_btn:
            self.ui.toggle_visibility_btn.connect(
                "toggled", self.on_toggle_visibility
            )

        if self.ui.file_chooser_btn:
            self.ui.file_chooser_btn.connect("clicked", self.on_select_files)
        if self.ui.clear_files_btn:
            self.ui.clear_files_btn.connect("clicked", self.on_clear_files)

        if self.ui.cancel_btn:
            self.ui.cancel_btn.connect("clicked", self.on_cancel)
        if self.ui.generate_btn:
            self.ui.generate_btn.connect("clicked", self.on_generate)

        if self.ui.prompt_buffer:
            self.ui.prompt_buffer.connect("changed", self.on_prompt_changed)
        if self.ui.api_key_entry:
            self.ui.api_key_entry.connect("changed", self.on_api_key_changed)

    def on_api_key_changed(self, _entry):
        """Handle API key changes"""
        self.update_generate_button_state()
        self._schedule_discovery()

    def discover_now(self):
        """Load models immediately, without waiting for further typing."""
        self._cancel_scheduled_discovery()
        api_key = self.dialog.get_api_key()
        if api_key:
            self._run_discovery(api_key)

    def _cancel_scheduled_discovery(self):
        """Drop a pending debounced discovery, if any."""
        if self._discovery_timeout_id is not None:
            GLib.source_remove(self._discovery_timeout_id)
            self._discovery_timeout_id = None

    def _schedule_discovery(self):
        """Debounce-trigger model discovery from the typed API key."""
        # While a request is in flight, _finish_discovery notices the new key.
        if self._discovery_in_flight:
            return
        self._cancel_scheduled_discovery()
        if not self.dialog.get_api_key():
            return

        def on_timeout():
            self._discovery_timeout_id = None
            self.discover_now()
            return GLib.SOURCE_REMOVE

        self._discovery_timeout_id = GLib.timeout_add(
            API_KEY_DISCOVERY_DEBOUNCE_MS, on_timeout
        )

    def _run_discovery(self, api_key: str):
        """Run discovery off the main thread, then refresh the UI."""
        if self._discovery_in_flight:
            return
        self._discovery_in_flight = True
        if not self.model:
            self.ui.set_model_message(_("Loading models..."))
        self._update_loading_indicator()

        def worker():
            registered = 0
            try:
                registered = discover_and_register(api_key)
            except Exception as e:
                print(f"Dream Prompter: model discovery failed: {e}")
            GLib.idle_add(self._finish_discovery, api_key, registered)

        threading.Thread(
            target=worker, name="dream-prompter-discovery", daemon=True
        ).start()

    def _finish_discovery(self, api_key: str, registered: int):
        """Refresh the dropdown if this key is still the active one."""
        self._discovery_in_flight = False
        current_key = self.dialog.get_api_key()
        if current_key == api_key and registered > 0:
            self.ui.refresh_model_dropdown()
            self._load_prices(api_key)
        elif not self.model:
            self.ui.set_model_message(
                _(
                    "Could not load models. Check your API key and internet "
                    "connection."
                )
                if current_key == api_key
                else ""
            )
        if current_key != api_key:
            # The key was edited while the request was running.
            self._schedule_discovery()
        self._update_loading_indicator()
        return GLib.SOURCE_REMOVE

    def _load_model_details(self, model_name: str):
        """Refine the selected model's settings off the main thread."""
        api_key = self.dialog.get_api_key()
        if (
            not api_key
            or model_name in self._details_pending
            or not model_needs_details(model_name)
        ):
            return
        self._details_pending.add(model_name)

        def worker():
            changed = load_model_details(api_key, model_name)
            GLib.idle_add(self._finish_model_details, model_name, changed)

        threading.Thread(
            target=worker, name="dream-prompter-details", daemon=True
        ).start()

    def _load_prices(self, api_key: str):
        """Load the details of every model, which include its price."""
        names: queue.SimpleQueue[str] = queue.SimpleQueue()
        for name in get_all_models():
            if model_needs_details(name):
                names.put(name)

        def worker():
            while True:
                try:
                    name = names.get_nowait()
                except queue.Empty:
                    return
                changed = load_model_details(api_key, name)
                GLib.idle_add(self._finish_model_details, name, changed)

        # Daemon threads, so closing the dialog never waits for prices.
        for _index in range(min(PRICE_WORKERS, names.qsize())):
            threading.Thread(
                target=worker, name="dream-prompter-prices", daemon=True
            ).start()

    def _finish_model_details(self, model_name: str, changed: bool):
        """Show refined settings, unless another model is selected by now."""
        self._details_pending.discard(model_name)
        self.ui.update_model_price(model_name)
        if changed and self.ui.get_selected_model() == model_name:
            model = get_model_by_name(model_name)
            if model:
                self.model = model
                self.ui.update_model_settings_ui(model)
                self.update_ui_limits()
        self._update_loading_indicator()
        return GLib.SOURCE_REMOVE

    def _update_loading_indicator(self):
        """Spin while the list or the selected model's details are loading."""
        self.ui.set_model_loading(
            self._discovery_in_flight
            or self.ui.get_selected_model() in self._details_pending
        )

    def on_cancel(self, _button):
        """Handle cancel button click"""
        if self.threads.is_processing():
            self.threads.cancel_processing()
        else:
            self.dialog.response(Gtk.ResponseType.CANCEL)

    def on_clear_files(self, _button):
        """Clear selected files"""
        self.ui.selected_files.clear()
        self.ui.update_files_display()
        self.update_ui_limits()

    def on_generate(self, _button):
        """Handle generate button - main AI processing entry point"""
        api_key = self.dialog.get_api_key()
        prompt_text = self.dialog.get_prompt()

        if not api_key:
            self.show_error(_("Please enter your OpenRouter API key"))
            return

        if not prompt_text:
            self.show_error(_("Please enter a prompt"))
            return

        edit_radio = self.ui.edit_mode_radio
        edit_active = edit_radio and edit_radio.get_active()
        if edit_active and not self.drawable:
            self.show_error(_("Edit mode requires a selected layer"))
            return

        if not self.model:
            # Discovery is still pending or failed; nothing to run against.
            self.show_error(
                _("Models are still loading. Please try again in a moment.")
                if self._discovery_in_flight
                else _("No models available. Check your OpenRouter API key.")
            )
            return

        mode = self.dialog.get_current_mode()
        reference_images = self.ui.selected_files.copy()
        try:
            validate_request(self.model, mode, len(reference_images))
        except InputValidationError as error:
            self.show_error(str(error))
            return
        api_key_visible = self.dialog.get_api_key_visible()
        selected_model_name = self.ui.get_selected_model()
        store_settings(
            api_key, mode, prompt_text, api_key_visible, selected_model_name
        )

        if self.ui.status_label:
            self.ui.status_label.set_text(_("Initializing API request..."))

        if mode == "edit":
            self.threads.start_edit_thread(
                api_key,
                prompt_text,
                reference_images,
                selected_model_name,
            )
        else:
            self.threads.start_generate_thread(
                api_key,
                prompt_text,
                reference_images,
                selected_model_name,
            )

    def on_model_changed(self, combo_box):
        """Handle model selection changes"""
        selected_model_name = combo_box.get_active_id()
        if selected_model_name:
            new_model = get_model_by_name(selected_model_name)
            if new_model:
                self.model = new_model
                self.update_ui_limits()
                self.ui.update_model_description(new_model)
                self.ui.update_model_settings_ui(new_model)

                current_mode = self.dialog.get_current_mode()
                self.ui.update_mode_sensitivity(new_model, current_mode)
                self.ui.update_files_display()
                self.update_ui_limits()
                self.update_generate_button_state()
                self._load_model_details(selected_model_name)
                self._update_loading_indicator()

    def on_mode_changed(self, _radio_button):
        """Handle mode selection changes"""
        if not self.ui.edit_mode_radio:
            return

        if self.ui.edit_mode_radio.get_active():
            if self.ui.generate_btn:
                self.ui.generate_btn.set_label(_("Generate Edit"))
        else:
            if self.ui.generate_btn:
                self.ui.generate_btn.set_label(_("Generate Image"))

        self.update_ui_limits()
        self.update_generate_button_state()

        if self.model:
            current_mode = self.dialog.get_current_mode()
            self.ui.update_model_settings_ui(self.model, current_mode)

    def on_prompt_changed(self, _buffer):
        """Handle prompt text changes"""
        self.update_generate_button_state()

    def on_remove_file(self, _button, file_path):
        """Remove a specific file from selection"""
        if file_path in self.ui.selected_files:
            self.ui.selected_files.remove(file_path)
            self.ui.update_files_display()
            self.update_ui_limits()

    def on_select_files(self, _button):
        """Open file chooser for reference images"""
        dialog = Gtk.FileChooserDialog(
            title=_("Select Reference Images"),
            parent=self.dialog,
            action=Gtk.FileChooserAction.OPEN,
        )

        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Select"), Gtk.ResponseType.OK)

        if not self.model:
            dialog.destroy()
            return

        mime_types = self.model.supported_mime_types
        if mime_types:
            image_filter = Gtk.FileFilter()
            labels = ", ".join(
                MIME_TYPE_LABELS.get(m, m.split("/")[-1].upper())
                for m in mime_types
            )
            image_filter.set_name(
                _("Supported Images ({formats})").format(formats=labels)
            )
            for mime_type in mime_types:
                image_filter.add_mime_type(mime_type)
            dialog.add_filter(image_filter)

        all_files = Gtk.FileFilter()
        all_files.set_name(_("All Files"))
        all_files.add_pattern("*")
        dialog.add_filter(all_files)

        dialog.set_select_multiple(True)

        response = dialog.run()
        files = (
            dialog.get_filenames() if response == Gtk.ResponseType.OK else []
        )
        dialog.destroy()

        if files:
            try:
                validate_request(
                    self.model,
                    self.dialog.get_current_mode(),
                    len(self.ui.selected_files) + len(files),
                )
            except InputValidationError as error:
                maximum = (
                    self.model.max_reference_images_edit
                    if self.dialog.get_current_mode() == "edit"
                    else self.model.max_reference_images
                )
                details = _(
                    "No files were added. Already selected: {selected}; "
                    "requested: {requested}; available slots: {remaining}."
                ).format(
                    selected=len(self.ui.selected_files),
                    requested=len(files),
                    remaining=max(0, maximum - len(self.ui.selected_files)),
                )
                self.show_error(f"{error}\n{details}")
                return
            self.ui.selected_files.extend(files)
            self.ui.update_files_display()
            self.update_ui_limits()

    def on_toggle_visibility(self, button):
        """Handle API key visibility toggle"""
        if not self.ui.api_key_entry:
            return

        if button.get_active():
            self.ui.api_key_entry.set_visibility(True)
            icon = Gtk.Image.new_from_icon_name(
                "view-reveal-symbolic", Gtk.IconSize.BUTTON
            )
            button.set_image(icon)
            button.set_tooltip_text(_("Hide API key"))
        else:
            self.ui.api_key_entry.set_visibility(False)
            icon = Gtk.Image.new_from_icon_name(
                "view-conceal-symbolic", Gtk.IconSize.BUTTON
            )
            button.set_image(icon)
            button.set_tooltip_text(_("Show API key"))

    def show_error(self, message):
        """Show error message and enable interface"""
        if self.ui.status_label:
            self.ui.status_label.set_text(message)

        dialog = Gtk.MessageDialog(
            parent=self.dialog,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=message,
        )
        dialog.run()
        dialog.destroy()

    def update_generate_button_state(self):
        """Update generate button sensitivity based on input state"""
        required_widgets = [
            self.ui.prompt_buffer,
            self.ui.api_key_entry,
            self.ui.generate_btn,
        ]
        if not all(required_widgets):
            return

        prompt_text = self.dialog.get_prompt()
        api_key = self.dialog.get_api_key()
        current_mode = self.dialog.get_current_mode()

        has_text = bool(prompt_text)
        has_api_key = bool(api_key)

        if current_mode == "edit":
            has_drawable = self.drawable is not None
            enabled = has_text and has_api_key and has_drawable
            self.ui.generate_btn.set_sensitive(enabled)
        else:
            sensitive = has_text and has_api_key
            self.ui.generate_btn.set_sensitive(sensitive)

    def update_ui_limits(self):
        """Update UI text to reflect current model limits"""
        if not self.model or not self.ui.images_help_label:
            return

        current_mode = self.dialog.get_current_mode()
        if current_mode == "edit":
            max_imgs = self.model.max_reference_images_edit
        else:
            max_imgs = self.model.max_reference_images

        if max_imgs > 0:
            text = ngettext(
                "Select up to {max} additional image",
                "Select up to {max} additional images",
                max_imgs,
            ).format(max=max_imgs)
        elif current_mode == "edit":
            text = _("This model accepts no additional images in edit mode.")
        else:
            text = _("This model does not support reference images")

        try:
            validate_request(
                self.model, current_mode, len(self.ui.selected_files)
            )
        except InputValidationError as error:
            if max_imgs == 0:
                text += "\n" + _(
                    "Remove the selected reference images to continue."
                )
            else:
                text += "\n" + str(error)

        markup = f"<small>{GLib.markup_escape_text(text)}</small>"
        self.ui.images_help_label.set_markup(markup)
