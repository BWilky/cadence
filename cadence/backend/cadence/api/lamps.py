"""REST API for lamp groups and lamp scenes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..engine.engine import Engine
from ..models import LampGroup, LampScene


def build_lamp_router(engine: Engine) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/lamp-groups")
    async def list_lamp_groups() -> list[LampGroup]:
        return engine.lamp_groups()

    @r.put("/lamp-groups/{group_id}")
    async def put_lamp_group(group_id: str, group: LampGroup) -> LampGroup:
        if group.id != group_id:
            raise HTTPException(400, "id mismatch")
        try:
            saved = engine.save_lamp_group(group)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        await engine.mirrored()  # the lamp scenes' Home Assistant scenes hold the group's lamps: written before answering
        return saved

    @r.delete("/lamp-groups/{group_id}")
    async def delete_lamp_group(group_id: str) -> dict:
        deleted = engine.delete_lamp_group(group_id)
        await engine.mirrored()
        return {"deleted": deleted}

    @r.get("/lamp-scenes")
    async def list_lamp_scenes() -> list[LampScene]:
        return list(engine.lamp_scenes().values())

    @r.put("/lamp-scenes/{scene_id}")
    async def put_lamp_scene(scene_id: str, scene: LampScene) -> LampScene:
        if scene.id != scene_id:
            raise HTTPException(400, "id mismatch")
        saved = engine.save_lamp_scene(scene)
        await engine.mirrored()  # its Home Assistant scene is written before answering (a failure is logged, not raised)
        return saved

    @r.delete("/lamp-scenes/{scene_id}")
    async def delete_lamp_scene(scene_id: str) -> dict:
        try:
            deleted = engine.delete_lamp_scene(scene_id)
        except LookupError as e:
            raise HTTPException(409, str(e)) from e
        await engine.mirrored()
        return {"deleted": deleted}

    return r
