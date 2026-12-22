from typing import List

from controllers.api.constants import (
    ERROR_BACKGROUND_COLOUR_MISSING,
    ERROR_COLOUR_MISSING,
    ERROR_ID_MISSING,
    ERROR_ID_NOT_ROW_ID,
    ERROR_TEXT_COLOUR_MISSING,
    ERROR_TEXT_FORMAT_INVALID,
)
from digi_server.logger import get_logger
from models.cue import CueType
from models.script import StageDirectionStyle
from models.user import UserOverrides
from registry.user_overrides import OverrideValidationError
from utils.web.base_controller import BaseAPIController
from utils.web.json_body import get_json_object
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import api_authenticated


VALID_TEXT_FORMATS = ("default", "upper", "lower")
# Matches the web client's new override form. Not empty, so that the background
# can later be enabled without also having to send a colour.
DEFAULT_BACKGROUND_COLOUR = "#000000"


def _is_row_id(value) -> bool:
    """
    Check that a value can be used to look up a database row.

    :param value: The value to check
    :returns: True if the value is a positive integer which SQLite can store.
    """
    return type(value) is int and 0 < value < 2**63


def _get_flag(data, key):
    """
    Read an optional boolean from a request body.

    :param data: The request body
    :param key: Name of the field
    :returns: False if the field is missing or null, otherwise the value as sent,
        so that other types are still rejected.
    """
    value = data.get(key)
    return False if value is None else value


def _default_style_nulls(changes, current):
    """
    Replace null flags, and a null colour for a disabled background, as on creation.

    Fields which were not sent are left out, so that they keep their stored value.
    A null background colour is only replaced if the background will be disabled,
    so that an enabled background without a colour is still rejected. Other nulls
    are left in place, to be rejected by the later checks.

    :param changes: Field values sent in the request
    :param current: Field values currently stored
    :returns: A copy of the changes with those defaults applied.
    """
    result = dict(changes)
    for field in ("bold", "italic", "underline", "enable_background_colour"):
        if field in result:
            result[field] = _get_flag(result, field)

    merged = current | result
    if (
        "background_colour" in result
        and result["background_colour"] is None
        and not merged.get("enable_background_colour")
    ):
        result["background_colour"] = DEFAULT_BACKGROUND_COLOUR
    return result


def _cue_type_error(changed):
    """
    Check the changed values of a cue colour override.

    :param changed: Field values which differ from the stored ones
    :returns: An error message, or None if the changes are acceptable.
    """
    if "colour" in changed and not changed["colour"]:
        return ERROR_COLOUR_MISSING
    return None


def _stage_direction_style_error(changed, current):
    """
    Check the changed values of a stage direction style override.

    :param changed: Field values which differ from the stored ones
    :param current: Field values currently stored
    :returns: An error message, or None if the changes are acceptable.
    """
    if "text_format" in changed and changed["text_format"] not in VALID_TEXT_FORMATS:
        return ERROR_TEXT_FORMAT_INVALID
    if "text_colour" in changed and not changed["text_colour"]:
        return ERROR_TEXT_COLOUR_MISSING
    if changed.keys() & {"enable_background_colour", "background_colour"}:
        merged = current | changed
        if merged.get("enable_background_colour") and not merged.get(
            "background_colour"
        ):
            return ERROR_BACKGROUND_COLOUR_MISSING
    return None


def _patch_value_error(settings_type, changes, current):
    """
    Apply the value checks made on creation to an update of a stored override.

    Only values which differ from the stored ones are checked, except that the
    two background fields are checked together if either differs. The client
    sends every field back on each edit, so these checks must not reject a value
    which is already stored.

    :param settings_type: Settings type of the stored override
    :param changes: Field values sent in the request, after any defaults for nulls
    :param current: Field values currently stored
    :returns: An error message, or None if the changes are acceptable.
    """
    changed = {
        field: value
        for field, value in changes.items()
        if field not in current or current[field] != value
    }

    if settings_type == CueType.__tablename__:
        return _cue_type_error(changed)
    if settings_type == StageDirectionStyle.__tablename__:
        return _stage_direction_style_error(changed, current)
    return None


async def handle_override_patch(
    controller, ws_action, success_message, not_found_message
):
    """
    Handle PATCH request for user override controllers.

    :param controller: The controller instance handling the request
    :param ws_action: WebSocket action to send on success
    :param success_message: Success message to return
    :param not_found_message: Not found error message
    """
    data = get_json_object(controller)
    settings_id = data.get("id", None)
    if not settings_id:
        controller.set_status(400)
        await controller.finish({"message": ERROR_ID_MISSING})
        return

    if not _is_row_id(settings_id):
        controller.set_status(400)
        await controller.finish({"message": ERROR_ID_NOT_ROW_ID})
        return

    with controller.make_session() as session:
        entry: UserOverrides = session.get(UserOverrides, settings_id)
        if entry:
            if entry.user_id != controller.current_user["id"]:
                controller.set_status(403)
                await controller.finish()
                return

            merge_settings = data.copy()
            del merge_settings["id"]
            if entry.settings_type == StageDirectionStyle.__tablename__:
                merge_settings = _default_style_nulls(
                    merge_settings, entry.settings_dict
                )
            error_message = _patch_value_error(
                entry.settings_type, merge_settings, entry.settings_dict
            )
            if not error_message:
                try:
                    entry.update_settings(merge_settings)
                except OverrideValidationError as error:
                    error_message = str(error)
            if error_message:
                get_logger().warning(
                    f"Rejected update to user override {settings_id} for user "
                    f"{controller.current_user['id']}: {error_message[:500]!r}"
                )
                controller.set_status(400)
                await controller.finish({"message": error_message})
                return
            session.commit()

            controller.set_status(200)
            await controller.finish({"message": success_message})

            await controller.application.ws_send_to_user(
                controller.current_user["id"],
                "NOOP",
                ws_action,
                {},
            )
        else:
            controller.set_status(404)
            await controller.finish({"message": not_found_message})


def _delete_duplicate_overrides(entry, model, session):
    """
    Delete the user's other overrides for the object that an override applies to.

    :param entry: The override whose duplicates should be deleted
    :param model: Model class that the override is expected to apply to
    :param session: Database session
    """
    if entry.settings_type != model.__tablename__:
        return

    target_id = entry.settings_dict.get("id")
    for other in UserOverrides.get_by_type(entry.user_id, model, session):
        if other is not entry and other.settings_dict.get("id") == target_id:
            session.delete(other)


async def handle_override_delete(
    controller, ws_action, success_message, not_found_message, duplicates_of=None
):
    """
    Handle DELETE request for user override controllers.

    :param controller: The controller instance handling the request
    :param ws_action: WebSocket action to send on success
    :param success_message: Success message to return
    :param not_found_message: Not found error message
    :param duplicates_of: Model class whose overrides may be duplicated. If given,
        the user's other overrides for the same object are deleted too
    """
    settings_id = controller.get_argument("id", None)
    if not settings_id:
        controller.set_status(400)
        await controller.finish({"message": ERROR_ID_MISSING})
        return

    try:
        settings_id = int(settings_id)
    except ValueError:
        settings_id = None
    if not _is_row_id(settings_id):
        controller.set_status(400)
        await controller.finish({"message": ERROR_ID_NOT_ROW_ID})
        return

    with controller.make_session() as session:
        entry: UserOverrides = session.get(UserOverrides, settings_id)
        if entry:
            if entry.user_id != controller.current_user["id"]:
                controller.set_status(403)
                await controller.finish()
                return

            if duplicates_of:
                _delete_duplicate_overrides(entry, duplicates_of, session)

            session.delete(entry)
            session.commit()

            controller.set_status(200)
            await controller.finish({"message": success_message})

            await controller.application.ws_send_to_user(
                controller.current_user["id"],
                "NOOP",
                ws_action,
                {},
            )
        else:
            controller.set_status(404)
            await controller.finish({"message": not_found_message})


@ApiRoute("user/settings/stage_direction_overrides", ApiVersion.V1)
class StageDirectionOverridesController(BaseAPIController):
    @api_authenticated
    def get(self):
        with self.make_session() as session:
            overrides: List[UserOverrides] = UserOverrides.get_by_type(
                self.current_user["id"], StageDirectionStyle, session
            )
            self.set_status(200)
            self.finish(
                {
                    "overrides": [
                        {"id": override.id, "settings": override.settings_dict}
                        for override in overrides
                    ]
                }
            )

    @api_authenticated
    async def post(self):
        data = get_json_object(self)
        style_id: int = data.get("styleId", None)
        if not style_id:
            self.set_status(400)
            await self.finish({"message": "Style ID missing"})
            return
        if not _is_row_id(style_id):
            self.set_status(400)
            await self.finish({"message": "Style ID must be a positive 64-bit integer"})
            return

        text_format: str = data.get("textFormat", None)
        if not text_format or text_format not in VALID_TEXT_FORMATS:
            self.set_status(400)
            await self.finish({"message": ERROR_TEXT_FORMAT_INVALID})
            return

        text_colour: str = data.get("textColour", None)
        if not text_colour:
            self.set_status(400)
            await self.finish({"message": ERROR_TEXT_COLOUR_MISSING})
            return

        enable_background_colour: bool = _get_flag(data, "enableBackgroundColour")
        background_colour: str = data.get("backgroundColour", None)
        if enable_background_colour and not background_colour:
            self.set_status(400)
            await self.finish({"message": ERROR_BACKGROUND_COLOUR_MISSING})
            return
        if background_colour in (None, ""):
            background_colour = DEFAULT_BACKGROUND_COLOUR

        with self.make_session() as session:
            style_to_override = session.get(StageDirectionStyle, style_id)
            if not style_to_override:
                self.set_status(404)
                await self.finish({"message": "Stage direction style not found"})
                return

            try:
                user_style = UserOverrides.create_for_user(
                    user_id=self.current_user["id"],
                    settings_type="stage_direction_styles",
                    settings_data={
                        "id": style_id,
                        "bold": _get_flag(data, "bold"),
                        "italic": _get_flag(data, "italic"),
                        "underline": _get_flag(data, "underline"),
                        "text_format": text_format,
                        "text_colour": text_colour,
                        "enable_background_colour": enable_background_colour,
                        "background_colour": background_colour,
                    },
                )
            except OverrideValidationError as error:
                get_logger().warning(
                    f"Rejected override of stage direction style {style_id} for user "
                    f"{self.current_user['id']}: {error}"
                )
                self.set_status(400)
                await self.finish({"message": str(error)})
                return
            session.add(user_style)
            session.commit()

            self.set_status(200)
            await self.finish(
                {
                    "id": user_style.id,
                    "message": "Successfully added stage direction style override",
                }
            )

            await self.application.ws_send_to_user(
                self.current_user["id"],
                "NOOP",
                "GET_STAGE_DIRECTION_STYLE_OVERRIDES",
                {},
            )

    @api_authenticated
    async def patch(self):
        await handle_override_patch(
            self,
            "GET_STAGE_DIRECTION_STYLE_OVERRIDES",
            "Successfully edited stage direction style override",
            "Stage direction style override not found",
        )

    @api_authenticated
    async def delete(self):
        await handle_override_delete(
            self,
            "GET_STAGE_DIRECTION_STYLE_OVERRIDES",
            "Successfully deleted stage direction style override",
            "Stage direction style override not found",
        )


@ApiRoute("user/settings/cue_colour_overrides", ApiVersion.V1)
class CueColourOverridesController(BaseAPIController):
    @api_authenticated
    def get(self):
        with self.make_session() as session:
            overrides: List[UserOverrides] = UserOverrides.get_by_type(
                self.current_user["id"], CueType, session
            )
            self.set_status(200)
            self.finish(
                {
                    "overrides": [
                        {"id": override.id, "settings": override.settings_dict}
                        for override in overrides
                    ]
                }
            )

    @api_authenticated
    async def post(self):
        data = get_json_object(self)
        cue_type_id: int = data.get("cueTypeId", None)
        if not cue_type_id:
            self.set_status(400)
            await self.finish({"message": "Cue type ID missing"})
            return
        if not _is_row_id(cue_type_id):
            self.set_status(400)
            await self.finish(
                {"message": "Cue type ID must be a positive 64-bit integer"}
            )
            return

        colour: str = data.get("colour", None)
        if not colour:
            self.set_status(400)
            await self.finish({"message": ERROR_COLOUR_MISSING})
            return

        with self.make_session() as session:
            cue_type_to_override = session.get(CueType, cue_type_id)
            if not cue_type_to_override:
                self.set_status(404)
                await self.finish({"message": "Cue type not found"})
                return

            try:
                user_override = UserOverrides.create_for_user(
                    user_id=self.current_user["id"],
                    settings_type="cuetypes",
                    settings_data={
                        "id": cue_type_id,
                        "colour": colour,
                    },
                )
            except OverrideValidationError as error:
                get_logger().warning(
                    f"Rejected override of cue type {cue_type_id} for user "
                    f"{self.current_user['id']}: {error}"
                )
                self.set_status(400)
                await self.finish({"message": str(error)})
                return
            existing = UserOverrides.get_by_type(
                self.current_user["id"], CueType, session
            )
            if any(
                o.settings_dict.get("id") == cue_type_to_override.id for o in existing
            ):
                self.set_status(409)
                await self.finish(
                    {"message": "An override already exists for this cue type"}
                )
                return

            session.add(user_override)
            session.commit()

            self.set_status(200)
            await self.finish(
                {
                    "id": user_override.id,
                    "message": "Successfully added cue colour override",
                }
            )

            await self.application.ws_send_to_user(
                self.current_user["id"],
                "NOOP",
                "GET_CUE_COLOUR_OVERRIDES",
                {},
            )

    @api_authenticated
    async def patch(self):
        await handle_override_patch(
            self,
            "GET_CUE_COLOUR_OVERRIDES",
            "Successfully edited cue colour override",
            "Cue colour override not found",
        )

    @api_authenticated
    async def delete(self):
        await handle_override_delete(
            self,
            "GET_CUE_COLOUR_OVERRIDES",
            "Successfully deleted cue colour override",
            "Cue colour override not found",
            # The client lists only the newest, so an older one would otherwise take its place
            duplicates_of=CueType,
        )
