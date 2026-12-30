import collections
import difflib
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func, select
from tornado import escape

from controllers.api.constants import (
    ERROR_COLOUR_MISSING,
    ERROR_CUE_GROUP_EMPTY,
    ERROR_CUE_GROUP_ID_MISSING,
    ERROR_CUE_GROUP_NOT_FOUND,
    ERROR_CUE_ID_MISSING,
    ERROR_CUE_NOT_FOUND,
    ERROR_CUE_TYPE_MISSING,
    ERROR_CUE_TYPE_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_IDENTIFIER_MISSING,
    ERROR_INVALID_ID,
    ERROR_LINE_ID_INVALID,
    ERROR_LINE_ID_MISSING,
    ERROR_PREFIX_MISSING,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from models.cue import Cue, CueAssociation, CueGroup, CueType
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.show import Show
from models.user import User
from rbac.role import Role
from schemas.schemas import CueGroupSchema, CueSchema, CueTypeSchema
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


#: Event-log channel for numbered ``LOAD_CUES`` broadcasts.
CUE_EVENT_CHANNEL = "cues"


async def _finish_with_cue_event(
    controller: BaseAPIController,
    revision_id: int,
    body: dict,
    data: Optional[dict] = None,
) -> None:
    """Number a committed cue change, answer the request and broadcast ``LOAD_CUES``.

    Must be awaited directly after ``session.commit()``: the event is recorded before
    the first ``await``.

    :param controller: The request handler.
    :param revision_id: Script revision the change belongs to (used as scope).
    :param body: Response body; the event's position and scope are added to it.
    :param data: Broadcast payload.
    """
    event = controller.application.event_log.record(
        CUE_EVENT_CHANNEL, "LOAD_CUES", data or {}, scope=str(revision_id)
    )
    controller.set_status(200)
    await controller.finish({**body, **controller.event_fields(event)})
    await controller.application.ws_send_event(event)


def _line_in_revision(session, revision_id: int, line_id: int) -> ScriptLine | None:
    """The line, if it is part of the revision."""
    association = session.get(ScriptLineRevisionAssociation, (revision_id, line_id))
    return association.line if association else None


@ApiRoute("show/cues/types", ApiVersion.V1)
class CueTypesController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]
        cue_type_schema = CueTypeSchema()

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                cue_types = [cue_type_schema.dump(c) for c in show.cue_type_list]
                self.set_status(200)
                self.finish({"cue_types": cue_types})
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def post(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                prefix: str = data.get("prefix", None)
                if not prefix:
                    self.set_status(400)
                    await self.finish({"message": ERROR_PREFIX_MISSING})
                    return

                description: str = data.get("description", None)

                colour: str = data.get("colour", None)
                if not colour:
                    self.set_status(400)
                    await self.finish({"message": ERROR_COLOUR_MISSING})
                    return

                new_cuetype = CueType(
                    show_id=show_id,
                    prefix=prefix,
                    description=description,
                    colour=colour,
                )
                session.add(new_cuetype)
                session.commit()

                user = session.get(User, self.current_user["id"])
                self.application.rbac.give_role(
                    user, new_cuetype, Role.READ | Role.WRITE | Role.EXECUTE
                )
                for socket in self.application.get_all_ws(user.id):
                    await socket.write_message(
                        {"OP": "NOOP", "DATA": {}, "ACTION": "GET_CURRENT_RBAC"}
                    )

                self.set_status(200)
                await self.finish(
                    {"id": new_cuetype.id, "message": "Successfully added cue type"}
                )

                await self.application.ws_send_to_all("NOOP", "GET_CUE_TYPES", {})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def patch(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                cue_type_id = data.get("id", None)
                if not cue_type_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                cue_type: CueType = session.get(CueType, cue_type_id)
                if not cue_type:
                    self.set_status(404)
                    await self.finish({"message": ERROR_CUE_TYPE_NOT_FOUND})
                    return

                prefix: str = data.get("prefix", None)
                if not prefix:
                    self.set_status(400)
                    await self.finish({"message": ERROR_PREFIX_MISSING})
                    return

                description: str = data.get("description", None)

                colour: str = data.get("colour", None)
                if not colour:
                    self.set_status(400)
                    await self.finish({"message": ERROR_COLOUR_MISSING})
                    return

                cue_type.prefix = prefix
                cue_type.description = description
                cue_type.colour = colour
                session.commit()

                self.set_status(200)
                await self.finish({"message": "Successfully added cue type"})

                await self.application.ws_send_to_all("NOOP", "GET_CUE_TYPES", {})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def delete(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)

                cue_type_id_str = self.get_argument("id", None)
                if not cue_type_id_str:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                try:
                    cue_type_id = int(cue_type_id_str)
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return

                entry: CueType = session.get(CueType, cue_type_id)
                if entry:
                    session.delete(entry)
                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully deleted cue type"})

                    await self.application.ws_send_to_all("NOOP", "GET_CUE_TYPES", {})
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_CUE_TYPE_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/cues/types/import", ApiVersion.V1)
class CueTypesImportController(BaseAPIController):
    @requires_show
    def get(self):
        """
        Return all cue types from all other shows, grouped by show.

        :returns: JSON with a ``cue_type_groups`` key containing a list of show
            objects, each with ``id``, ``name``, and ``cue_types`` fields.
        """
        current_show_id = self.get_current_show()["id"]
        schema = CueTypeSchema()

        with self.make_session() as session:
            rows = session.execute(
                select(Show, CueType)
                .join(CueType, CueType.show_id == Show.id)
                .where(Show.id != current_show_id)
                .order_by(Show.id)
            ).all()

            shows_map: dict = {}
            for show, cue_type in rows:
                if show.id not in shows_map:
                    shows_map[show.id] = {
                        "id": show.id,
                        "name": show.name,
                        "cue_types": [],
                    }
                shows_map[show.id]["cue_types"].append(schema.dump(cue_type))

        self.set_status(200)
        self.finish({"cue_type_groups": list(shows_map.values())})


# Cap on line ids written to a single log line, so corrupted data can't flood logs.
_LOG_ID_SAMPLE = 20


def _sample_ids(ids: Iterable[int]) -> str:
    """Format line ids for a log line, sorted and capped at ``_LOG_ID_SAMPLE``."""
    ordered = sorted(ids)
    if len(ordered) <= _LOG_ID_SAMPLE:
        return str(ordered)
    return f"{ordered[:_LOG_ID_SAMPLE]} (+{len(ordered) - _LOG_ID_SAMPLE} more)"


def get_line_positions(
    session, revision_id: int, line_ids: Iterable[int]
) -> dict[str, dict]:
    """Work out where each of the given lines sits in a revision's script.

    Not to be confused with ``CueAssociation.line_position``, which orders cues
    *within* a line. This reports where a *line* sits within the script.

    The revision's lines form a linked list (``previous_line_id`` /
    ``next_line_id``). All of the revision's associations are loaded in a single
    query and the list is walked in memory, so the cost is one query plus one
    pass over the whole revision, however many lines are asked about.

    If the revision has no lines at all, or its list does not have exactly one
    head, positions would be unreliable, so an error is logged and an empty
    mapping returned; the caller must treat a missing entry as "position
    unknown", never as the first line. Lines that cannot be reached from the head
    (e.g. not linked into the chain) are left out. A warning is logged if any
    line in the revision is unreachable, naming which of the requested lines are
    affected, and another for requested lines with no association in this
    revision. A cycle back into the chain simply ends the walk.

    :param session: Open database session.
    :param revision_id: The revision to look the lines up in.
    :param line_ids: Iterable of line IDs to report positions for.
    :returns: Mapping of ``str(line_id)`` to ``{"page", "index", "act_id",
        "scene_id"}``, where ``index`` is the zero-based position of the line
        within its page, in script order. Lines that are not in the revision, or
        not reachable from the head of its linked list, are omitted.
    """
    wanted = set(line_ids)
    if not wanted:
        return {}

    rows = session.execute(
        select(
            ScriptLineRevisionAssociation.line_id,
            ScriptLineRevisionAssociation.previous_line_id,
            ScriptLineRevisionAssociation.next_line_id,
            ScriptLine.page,
            ScriptLine.act_id,
            ScriptLine.scene_id,
        )
        .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
    ).all()

    by_id = {row.line_id: row for row in rows}
    heads = [row.line_id for row in rows if row.previous_line_id is None]

    if not rows:
        get_logger().error(
            "Revision %s has no line associations but %d line(s) were requested; "
            "line positions unavailable",
            revision_id,
            len(wanted),
        )
        return {}

    if len(heads) != 1:
        # Several heads (or none) means the chain is broken; merging chains would
        # give plausible but wrong indexes, so report none.
        get_logger().error(
            "Revision %s line chain has %d heads (expected 1): %s; "
            "line positions unavailable",
            revision_id,
            len(heads),
            _sample_ids(heads),
        )
        return {}

    positions: dict = {}
    page_counts: dict = collections.defaultdict(int)
    visited: set = set()
    current = heads[0]
    while current in by_id and current not in visited:
        visited.add(current)
        row = by_id[current]
        index = page_counts[row.page]
        page_counts[row.page] += 1
        if current in wanted:
            positions[str(current)] = {
                "page": row.page,
                "index": index,
                "act_id": row.act_id,
                "scene_id": row.scene_id,
            }
        current = row.next_line_id

    if len(visited) != len(rows):
        unreachable = wanted & (by_id.keys() - visited)
        get_logger().warning(
            "Revision %s line chain is inconsistent: %d/%d lines reachable "
            "from the head; %d requested line(s) unreachable: %s",
            revision_id,
            len(visited),
            len(rows),
            len(unreachable),
            _sample_ids(unreachable),
        )
    missing = wanted - by_id.keys()
    if missing:
        get_logger().warning(
            "Revision %s: %d requested line(s) have no association in the revision: %s",
            revision_id,
            len(missing),
            _sample_ids(missing),
        )
    return positions


@ApiRoute("show/cues", ApiVersion.V1)
class CueController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]
        cue_schema = CueSchema()
        group_schema = CueGroupSchema()

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                revision_cues: List[CueAssociation] = session.scalars(
                    select(CueAssociation).where(
                        CueAssociation.revision_id == revision.id
                    )
                ).all()

                cues = collections.defaultdict(list)
                groups_seen: dict = {}
                for association in revision_cues:
                    cue_data = cue_schema.dump(association.cue)
                    cue_data["group_id"] = association.group_id
                    cue_data["sort_order"] = association.sort_order
                    cue_data["line_position"] = association.line_position
                    cues[association.line_id].append(cue_data)
                    if association.group_id and association.group_id not in groups_seen:
                        groups_seen[association.group_id] = association.group

                cue_groups = [group_schema.dump(g) for g in groups_seen.values()]

                line_positions = get_line_positions(session, revision.id, cues.keys())

                # After every DB read above (see utils.event_log ordering rule).
                self.set_status(200)
                self.finish(
                    {
                        "cues": cues,
                        "cue_groups": cue_groups,
                        "line_positions": line_positions,
                        "revision_id": revision.id,
                        **self.event_position(CUE_EVENT_CHANNEL),
                    }
                )
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    async def post(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                data = escape.json_decode(self.request.body)

                cue_type_id: int = data.get("cueType", None)
                if not cue_type_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_CUE_TYPE_MISSING})
                    return

                cue_type = session.get(CueType, cue_type_id)
                if not cue_type:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Cue Type is not valid, or cannot be found"}
                    )
                    return
                self.requires_role(cue_type, Role.WRITE)

                ident: str = data.get("ident", None)
                if not ident:
                    self.set_status(400)
                    await self.finish({"message": ERROR_IDENTIFIER_MISSING})
                    return

                line_id: int = data.get("lineId", None)
                if not line_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_LINE_ID_MISSING})
                    return

                line = _line_in_revision(session, revision.id, line_id)
                if not line:
                    self.set_status(400)
                    await self.finish({"message": ERROR_LINE_ID_INVALID})
                    return
                if line.line_type == ScriptLineType.SPACING:
                    self.set_status(400)
                    await self.finish({"message": "Cannot add cues to spacing lines"})
                    return

                cue = Cue(cue_type_id=cue_type_id, ident=ident)
                session.add(cue)
                session.flush()

                existing_assocs = session.scalars(
                    select(CueAssociation).where(
                        CueAssociation.revision_id == revision.id,
                        CueAssociation.line_id == line_id,
                    )
                ).all()
                next_pos = (
                    max((a.line_position or 0 for a in existing_assocs), default=0) + 1
                )

                session.add(
                    CueAssociation(
                        revision_id=revision.id,
                        line_id=line_id,
                        cue_id=cue.id,
                        line_position=next_pos,
                    )
                )
                session.commit()
                await _finish_with_cue_event(
                    self,
                    revision.id,
                    {
                        "message": "Successfully added cue",
                    },
                )

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def patch(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                data = escape.json_decode(self.request.body)

                cue_id: int = data.get("cueId")
                if not cue_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_CUE_ID_MISSING})
                    return

                cue_type_id: int = data.get("cueType", None)
                if not cue_type_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_CUE_TYPE_MISSING})
                    return

                cue_type = session.get(CueType, cue_type_id)
                if not cue_type:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Cue Type is not valid, or cannot be found"}
                    )
                    return
                self.requires_role(cue_type, Role.WRITE)

                ident: str = data.get("ident", None)
                if not ident:
                    self.set_status(400)
                    await self.finish({"message": ERROR_IDENTIFIER_MISSING})
                    return

                line_id: int = data.get("lineId", None)
                if not line_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_LINE_ID_MISSING})
                    return

                cue: Cue = session.get(Cue, cue_id)
                if not cue:
                    self.set_status(404)
                    await self.finish({"message": ERROR_CUE_NOT_FOUND})
                    return

                # The caller must also be allowed to write the cue's *current* type,
                # otherwise they could convert a cue they cannot edit into one they can.
                current_cue_type = session.get(CueType, cue.cue_type_id)
                self.requires_role(current_cue_type, Role.WRITE)

                current_association: CueAssociation = session.get(
                    CueAssociation,
                    {"revision_id": revision.id, "line_id": line_id, "cue_id": cue_id},
                )

                if not current_association:
                    self.set_status(400)
                    await self.finish({"message": "Unable to load cue line data"})
                    return

                # Old id -> id of the record now standing in for it, for forks only.
                replaced_cues: Dict[int, int] = {}
                result_cue_id = cue.id
                if len(cue.revision_associations) == 1:
                    if cue.revision_associations[0] == current_association:
                        cue.cue_type = cue_type
                        cue.ident = ident
                    else:
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "Cannot edit cue for a revision that is "
                                "not loaded"
                            }
                        )
                        return
                else:
                    new_cue = Cue(ident=ident, cue_type_id=cue_type_id)
                    session.add(new_cue)
                    session.flush()

                    current_association.cue = new_cue
                    replaced_cues[cue.id] = new_cue.id
                    result_cue_id = new_cue.id

                session.commit()
                await _finish_with_cue_event(
                    self,
                    revision.id,
                    {
                        "message": "Successfully edited cue",
                        "cue_id": result_cue_id,
                        "replaced_cues": replaced_cues,
                        "replaced_groups": {},
                    },
                    {"replaced_cues": replaced_cues, "replaced_groups": {}},
                )

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def delete(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                cue_id_str = self.get_argument("cueId", None)
                if not cue_id_str:
                    self.set_status(400)
                    await self.finish({"message": ERROR_CUE_ID_MISSING})
                    return

                try:
                    cue_id = int(cue_id_str)
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": "Invalid Cue ID"})
                    return

                cue = session.get(Cue, cue_id)
                cue_type = session.get(CueType, cue.cue_type_id)
                self.requires_role(cue_type, Role.WRITE)

                line_id_str = self.get_argument("lineId", None)
                if not line_id_str:
                    self.set_status(400)
                    await self.finish({"message": ERROR_LINE_ID_MISSING})
                    return

                try:
                    line_id = int(line_id_str)
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": "Invalid Line ID"})
                    return

                association_object = session.get(
                    CueAssociation,
                    {"revision_id": revision.id, "line_id": line_id, "cue_id": cue_id},
                )

                if association_object:
                    session.delete(association_object)
                    session.commit()
                    await _finish_with_cue_event(
                        self,
                        revision.id,
                        {
                            "message": "Successfully deleted cue",
                        },
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Could not find cue association object"}
                    )
                    return
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/cues/stats", ApiVersion.V1)
class CueStatsController(BaseAPIController):
    @requires_show
    async def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                cue_counts = collections.defaultdict(
                    lambda: collections.defaultdict(
                        lambda: collections.defaultdict(int)
                    )
                )
                for cue_association in revision.cue_associations:
                    line: ScriptLine = cue_association.line
                    cue = session.get(Cue, cue_association.cue_id)
                    if line is not None and cue is not None:
                        cue_counts[cue.cue_type_id][line.act_id][line.scene_id] += 1

                self.set_status(200)
                await self.finish({"cue_counts": cue_counts})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/cues/search", ApiVersion.V1)
class CueSearchController(BaseAPIController):
    @requires_show
    async def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        # Extract query parameters
        identifier = self.get_query_argument("identifier", None)
        if not identifier or identifier.strip() == "":
            self.set_status(400)
            await self.finish({"message": "Identifier parameter is required"})
            return
        identifier = identifier.strip()

        cue_type_id = self.get_query_argument("cue_type_id", None)
        if not cue_type_id:
            self.set_status(400)
            await self.finish({"message": "Cue type ID parameter is required"})
            return

        try:
            cue_type_id = int(cue_type_id)
        except ValueError:
            self.set_status(400)
            await self.finish({"message": "Invalid cue_type_id parameter"})
            return

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return

            script: Script = session.scalars(
                select(Script).where(Script.show_id == show.id)
            ).first()

            if not script or not script.current_revision:
                self.set_status(400)
                await self.finish(
                    {"message": "Script does not have a current revision"}
                )
                return

            revision: ScriptRevision = session.get(
                ScriptRevision, script.current_revision
            )

            # Query for exact matches (case-insensitive)
            exact_match_stmt = (
                select(CueAssociation, Cue, CueType, ScriptLine)
                .join(CueAssociation.cue)
                .join(CueAssociation.line)
                .join(Cue.cue_type)
                .where(
                    CueAssociation.revision_id == revision.id,
                    Cue.cue_type_id == cue_type_id,
                    func.lower(Cue.ident) == identifier.lower(),
                )
            )
            exact_results = session.execute(exact_match_stmt).all()

            cue_schema = CueSchema()
            cue_type_schema = CueTypeSchema()

            # If exact matches found, return them
            if exact_results:
                exact_matches = []
                for cue_assoc, cue, cue_type, line in exact_results:
                    exact_matches.append(
                        {
                            "cue": cue_schema.dump(cue),
                            "cue_type": cue_type_schema.dump(cue_type),
                            "location": {
                                "page": line.page,
                                "line_id": line.id,
                                "act_id": line.act_id,
                                "scene_id": line.scene_id,
                            },
                        }
                    )
                self.set_status(200)
                await self.finish(
                    {
                        "exact_matches": exact_matches,
                        "suggestions": [],
                    }
                )
                return

            # No exact matches - calculate fuzzy matches
            # Query all cues of this type in the current revision
            all_cues_stmt = (
                select(CueAssociation, Cue, CueType, ScriptLine)
                .join(CueAssociation.cue)
                .join(CueAssociation.line)
                .join(Cue.cue_type)
                .where(
                    CueAssociation.revision_id == revision.id,
                    Cue.cue_type_id == cue_type_id,
                )
            )

            all_cues = session.execute(all_cues_stmt).all()

            # Calculate similarity scores
            suggestions_with_scores = []
            search_lower = identifier.lower()

            for cue_assoc, cue, cue_type, line in all_cues:
                if cue.ident:
                    ratio = difflib.SequenceMatcher(
                        None, search_lower, cue.ident.lower()
                    ).ratio()

                    if ratio > 0.3:  # Minimum similarity threshold
                        suggestions_with_scores.append(
                            {
                                "cue": cue_schema.dump(cue),
                                "cue_type": cue_type_schema.dump(cue_type),
                                "location": {
                                    "page": line.page,
                                    "line_id": line.id,
                                    "act_id": line.act_id,
                                    "scene_id": line.scene_id,
                                },
                                "similarity_score": ratio,
                            }
                        )

            # Sort by score descending, take top 5
            suggestions_with_scores.sort(
                key=lambda x: x["similarity_score"], reverse=True
            )
            suggestions = suggestions_with_scores[:5]

            self.set_status(200)
            await self.finish(
                {
                    "exact_matches": [],
                    "suggestions": suggestions,
                }
            )


@ApiRoute("show/cues/groups", ApiVersion.V1)
class CueGroupController(BaseAPIController):
    def _get_revision(self, session, show_id):
        """Return (script, revision) or (None, None) if unavailable."""
        show = session.get(Show, show_id)
        if not show:
            return None, None
        script: Script = session.scalars(
            select(Script).where(Script.show_id == show.id)
        ).first()
        if not script or not script.current_revision:
            return script, None
        return script, session.get(ScriptRevision, script.current_revision)

    @requires_show
    async def post(self):
        """Create a new cue group and add its member cues to the given line."""
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            script, revision = self._get_revision(session, show_id)
            if script is None:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            if revision is None:
                self.set_status(400)
                await self.finish(
                    {"message": "Script does not have a current revision"}
                )
                return

            data = escape.json_decode(self.request.body)

            cue_type_id: int = data.get("cueTypeId", None)
            if not cue_type_id:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_TYPE_MISSING})
                return

            cue_type: CueType = session.get(CueType, cue_type_id)
            if not cue_type:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_TYPE_NOT_FOUND})
                return
            self.requires_role(cue_type, Role.WRITE)

            line_id: int = data.get("lineId", None)
            if not line_id:
                self.set_status(400)
                await self.finish({"message": ERROR_LINE_ID_MISSING})
                return

            line = _line_in_revision(session, revision.id, line_id)
            if not line:
                self.set_status(400)
                await self.finish({"message": ERROR_LINE_ID_INVALID})
                return
            if line.line_type == ScriptLineType.SPACING:
                self.set_status(400)
                await self.finish({"message": "Cannot add cues to spacing lines"})
                return

            cues_data: list = data.get("cues", [])
            if not cues_data:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_GROUP_EMPTY})
                return

            label_override: str | None = data.get("labelOverride") or None

            group = CueGroup(cue_type_id=cue_type_id, label_override=label_override)
            session.add(group)
            session.flush()

            existing_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == revision.id,
                    CueAssociation.line_id == line_id,
                )
            ).all()
            group_line_pos = (
                max((a.line_position or 0 for a in existing_assocs), default=0) + 1
            )

            for cue_entry in cues_data:
                ident: str = cue_entry.get("ident", "")
                sort_order: int = cue_entry.get("sortOrder", 0)
                cue = Cue(cue_type_id=cue_type_id, ident=ident)
                session.add(cue)
                session.flush()
                session.add(
                    CueAssociation(
                        revision_id=revision.id,
                        line_id=line_id,
                        cue_id=cue.id,
                        group_id=group.id,
                        sort_order=sort_order,
                        line_position=group_line_pos,
                    )
                )

            session.commit()
            await _finish_with_cue_event(
                self,
                revision.id,
                {
                    "id": group.id,
                    "message": "Successfully added cue group",
                },
            )

    @requires_show
    @no_live_session
    async def patch(self):
        """Edit an existing cue group — update label and reconcile cue membership."""
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            script, revision = self._get_revision(session, show_id)
            if script is None:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            if revision is None:
                self.set_status(400)
                await self.finish(
                    {"message": "Script does not have a current revision"}
                )
                return

            data = escape.json_decode(self.request.body)

            group_id_raw: int = data.get("groupId", None)
            if not group_id_raw:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_GROUP_ID_MISSING})
                return

            group: CueGroup = session.get(CueGroup, group_id_raw)
            if not group:
                self.set_status(404)
                await self.finish({"message": ERROR_CUE_GROUP_NOT_FOUND})
                return

            cue_type: CueType = session.get(CueType, group.cue_type_id)
            self.requires_role(cue_type, Role.WRITE)

            line_id: int = data.get("lineId", None)
            if not line_id:
                self.set_status(400)
                await self.finish({"message": ERROR_LINE_ID_MISSING})
                return

            # Before any change, as returning early still commits
            if not _line_in_revision(session, revision.id, line_id):
                self.set_status(400)
                await self.finish({"message": ERROR_LINE_ID_INVALID})
                return

            cues_data: list = data.get("cues", [])
            if not cues_data:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_GROUP_EMPTY})
                return

            # Fork the CueGroup if it is referenced by associations in other revisions
            other_revision_refs = session.scalar(
                select(func.count())
                .select_from(CueAssociation)
                .where(
                    CueAssociation.group_id == group.id,
                    CueAssociation.revision_id != revision.id,
                )
            )
            # Old id -> id of the record now standing in for it, for forks only.
            replaced_cues: Dict[int, int] = {}
            replaced_groups: Dict[int, int] = {}
            if other_revision_refs:
                new_group = CueGroup(
                    cue_type_id=group.cue_type_id,
                    label_override=data.get("labelOverride") or None,
                )
                session.add(new_group)
                session.flush()
                # Reassign all current revision's associations to the new group
                current_assocs: List[CueAssociation] = session.scalars(
                    select(CueAssociation).where(
                        CueAssociation.group_id == group.id,
                        CueAssociation.revision_id == revision.id,
                    )
                ).all()
                for assoc in current_assocs:
                    assoc.group_id = new_group.id
                replaced_groups[group.id] = new_group.id
                group = new_group
            else:
                group.label_override = data.get("labelOverride") or None

            # Build map of existing associations for this group on this line
            existing_assocs: List[CueAssociation] = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group.id,
                    CueAssociation.revision_id == revision.id,
                    CueAssociation.line_id == line_id,
                )
            ).all()
            existing_by_cue_id = {a.cue_id: a for a in existing_assocs}

            # Members share the group's position on the line. Read it before any
            # member is removed so that newly added members can reuse it.
            group_line_pos = next(
                (a.line_position for a in existing_assocs if a.line_position),
                None,
            )
            if group_line_pos is None:
                line_assocs = session.scalars(
                    select(CueAssociation).where(
                        CueAssociation.revision_id == revision.id,
                        CueAssociation.line_id == line_id,
                    )
                ).all()
                group_line_pos = (
                    max((a.line_position or 0 for a in line_assocs), default=0) + 1
                )

            requested_cue_ids = set()
            for cue_entry in cues_data:
                cue_id_raw = cue_entry.get("id", None)
                ident: str = cue_entry.get("ident", "")
                sort_order: int = cue_entry.get("sortOrder", 0)

                if cue_id_raw and cue_id_raw in existing_by_cue_id:
                    # Update existing member — ident/sort_order change; cue fork if shared
                    assoc = existing_by_cue_id[cue_id_raw]
                    cue: Cue = assoc.cue
                    requested_cue_ids.add(cue_id_raw)
                    assoc.sort_order = sort_order
                    if len(cue.revision_associations) == 1:
                        cue.ident = ident
                    else:
                        # Fork: create a new Cue; the existing association carries group_id
                        new_cue = Cue(cue_type_id=cue.cue_type_id, ident=ident)
                        session.add(new_cue)
                        session.flush()
                        assoc.cue = new_cue
                        replaced_cues[cue_id_raw] = new_cue.id
                else:
                    # New member cue
                    new_cue = Cue(cue_type_id=group.cue_type_id, ident=ident)
                    session.add(new_cue)
                    session.flush()
                    session.add(
                        CueAssociation(
                            revision_id=revision.id,
                            line_id=line_id,
                            cue_id=new_cue.id,
                            group_id=group.id,
                            sort_order=sort_order,
                            line_position=group_line_pos,
                        )
                    )

            # Delete removed members
            removed_cue_ids = []
            for cue_id_key, assoc in existing_by_cue_id.items():
                if cue_id_key not in requested_cue_ids:
                    removed_cue_ids.append(cue_id_key)
                    session.delete(assoc)

            if removed_cue_ids:
                session.flush()
                for cue_id in removed_cue_ids:
                    CueAssociation.cleanup_orphaned_cue(session, cue_id, flush=False)

            session.commit()
            await _finish_with_cue_event(
                self,
                revision.id,
                {
                    "message": "Successfully edited cue group",
                    "group_id": group.id,
                    "replaced_cues": replaced_cues,
                    "replaced_groups": replaced_groups,
                },
                {"replaced_cues": replaced_cues, "replaced_groups": replaced_groups},
            )

    @requires_show
    @no_live_session
    async def delete(self):
        """Delete a cue group and all its member cues from the given line."""
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            script, revision = self._get_revision(session, show_id)
            if script is None:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            if revision is None:
                self.set_status(400)
                await self.finish(
                    {"message": "Script does not have a current revision"}
                )
                return

            group_id_str = self.get_argument("groupId", None)
            if not group_id_str:
                self.set_status(400)
                await self.finish({"message": ERROR_CUE_GROUP_ID_MISSING})
                return

            try:
                group_id_val = int(group_id_str)
            except ValueError:
                self.set_status(400)
                await self.finish({"message": ERROR_INVALID_ID})
                return

            group: CueGroup = session.get(CueGroup, group_id_val)
            if not group:
                self.set_status(404)
                await self.finish({"message": ERROR_CUE_GROUP_NOT_FOUND})
                return

            line_id_str = self.get_argument("lineId", None)
            if not line_id_str:
                self.set_status(400)
                await self.finish({"message": ERROR_LINE_ID_MISSING})
                return

            try:
                line_id_val = int(line_id_str)
            except ValueError:
                self.set_status(400)
                await self.finish({"message": ERROR_INVALID_ID})
                return

            cue_type: CueType = session.get(CueType, group.cue_type_id)
            self.requires_role(cue_type, Role.WRITE)

            assocs: List[CueAssociation] = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id_val,
                    CueAssociation.revision_id == revision.id,
                    CueAssociation.line_id == line_id_val,
                )
            ).all()

            cue_ids = [a.cue_id for a in assocs]
            for assoc in assocs:
                session.delete(assoc)

            # Flush deletions so orphan checks below see the correct counts
            session.flush()

            for cue_id in cue_ids:
                CueAssociation.cleanup_orphaned_cue(session, cue_id, flush=False)

            remaining = (
                session.scalar(
                    select(func.count())
                    .select_from(CueAssociation)
                    .where(CueAssociation.group_id == group_id_val)
                )
                or 0
            )
            if not remaining:
                session.delete(group)

            session.commit()
            await _finish_with_cue_event(
                self,
                revision.id,
                {
                    "message": "Successfully deleted cue group",
                },
            )
