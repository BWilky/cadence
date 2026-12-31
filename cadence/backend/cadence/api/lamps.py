"""REST API for lamp groups and lamp scenes, and what the lamp editor needs: live levels, preview, try, grab and diff."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..engine.engine import Engine
from ..engine.site import Site
from ..models import LampGroup, LampLevel, LampScene
from ..services import lamp_editing
from ..store import KIND_LAMP_GROUP
from .routes import ConflictRoute, picker


class LampPreview(BaseModel):
    levels: dict[str, LampLevel]  # light entity id -> level


def build_lamp_router(host: Engine | Site) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=ConflictRoute)
    pick = picker(host)

    @r.get("/lamp-groups")
    async def list_lamp_groups(engine: Engine = Depends(pick)) -> list[LampGroup]:
        return engine.lamp_groups()

    @r.get("/lamp-groups/overlaps")
    async def lamp_overlaps(engine: Engine = Depends(pick)) -> dict[str, list[dict]]:
        return await lamp_editing.lamp_overlaps(engine)

    @r.put("/lamp-groups/{group_id}")
    async def put_lamp_group(group_id: str, group: LampGroup, engine: Engine = Depends(pick)) -> LampGroup:
        if group.id != group_id:
            raise HTTPException(400, "id mismatch")
        if "leave_alone" not in group.model_fields_set:  # a page from before left alone sends none: the stored choice stands
            group.leave_alone = bool((engine.store.get(KIND_LAMP_GROUP, group_id) or {}).get("leave_alone"))
        try:
            saved = lamp_editing.save_lamp_group(engine, group)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        await engine.mirror.mirrored()  # the lamp scenes' Home Assistant scenes hold the group's lamps: written before answering
        return saved

    @r.delete("/lamp-groups/{group_id}")
    async def delete_lamp_group(group_id: str, engine: Engine = Depends(pick)) -> dict:
        deleted = lamp_editing.delete_lamp_group(engine, group_id)
        await engine.mirror.mirrored()
        return {"deleted": deleted}

    @r.get("/lamp-scenes")
    async def list_lamp_scenes(engine: Engine = Depends(pick)) -> list[LampScene]:
        return list(engine.lamp_scenes().values())

    @r.put("/lamp-scenes/{scene_id}")
    async def put_lamp_scene(scene_id: str, scene: LampScene, engine: Engine = Depends(pick)) -> LampScene:
        if scene.id != scene_id:
            raise HTTPException(400, "id mismatch")
        saved = lamp_editing.save_lamp_scene(engine, scene)
        await engine.mirror.mirrored()  # its Home Assistant scene is written before answering (a failure is logged, not raised)
        return saved

    @r.delete("/lamp-scenes/{scene_id}")
    async def delete_lamp_scene(scene_id: str, engine: Engine = Depends(pick)) -> dict:
        try:
            deleted = lamp_editing.delete_lamp_scene(engine, scene_id)
        except LookupError as e:
            raise HTTPException(409, str(e)) from e
        await engine.mirror.mirrored()
        return {"deleted": deleted}

    # ---------------------------------------------------------------- the editor (none of these waits on a lamp)
    @r.get("/lamps/live")
    async def lamps_live(engine: Engine = Depends(pick)) -> list[dict]:
        return lamp_editing.lamps_live(engine)

    @r.post("/lamps/preview")
    async def lamps_preview(body: LampPreview, engine: Engine = Depends(pick)) -> dict:
        try:
            lamp_editing.lamp_preview(engine, body.levels)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "dry_run": engine.is_dry_run()}

    @r.post("/lamp-scenes/try")
    async def try_lamp_scene(scene: LampScene, engine: Engine = Depends(pick)) -> dict:
        try:
            lamp_editing.lamp_try(engine, scene)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "dry_run": engine.is_dry_run()}

    @r.post("/lamp-scenes/grab")
    async def grab_lamp_scene(scene: LampScene, engine: Engine = Depends(pick)) -> dict:
        return lamp_editing.lamp_grab(engine, scene)

    @r.post("/lamp-scenes/diff")
    async def diff_lamp_scene(scene: LampScene, engine: Engine = Depends(pick)) -> dict:
        return lamp_editing.lamp_diff(engine, scene)

    return r
