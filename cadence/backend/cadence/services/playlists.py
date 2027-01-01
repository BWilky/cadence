"""What a shared chapter plays from Spotify, changed from a card."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..chapters import KIND_CHAPTER
from ..models import ChapterDef, spotify_action

if TYPE_CHECKING:
    from ..engine.engine import Engine

_URI = re.compile(r"spotify:(playlist|album):[A-Za-z0-9]+")
_TITLE_MAX = 200


async def change_playlist(engine: Engine, chapter_id: str, choice: str, uri: str, title: str, image: str, who: str | None) -> tuple[bool, str]:
    """Give a shared chapter another playlist or album, from the next time it starts: its own, or that of one of its music choices
    (`choice`, its id). Only one that plays something from Spotify already can be changed, and only what it plays: where, how loud,
    shuffled or not and on which days stay. What plays now is left alone: a chapter's music runs once, when it comes on."""
    asked = _URI.fullmatch(uri)
    if not asked:
        return False, "Choose a Spotify playlist or album"
    async with engine.lock:
        if engine.removed:  # its storyline went while this waited
            return False, "This storyline was removed"
        stored = engine.store.chapter_defs().get(chapter_id)
        if stored is None:
            return False, f"Unknown chapter '{chapter_id}'"
        chapter = ChapterDef(**stored)
        music = chapter.music
        of = next((c for c in music.choices if c.id == choice and not c.inherit_plays), None) if music and choice else music
        if of is None and choice:
            return False, f"{chapter.name} no longer has that variation"
        action = spotify_action(of.plays) if of else None
        if action is None:
            return False, f"{chapter.name} has no playlist to change"
        action.media_content_id, action.media_content_type = uri, asked[1]
        action.label = title[:_TITLE_MAX] or uri
        action.image = image if image.startswith("https://") else None
        engine.store.put(KIND_CHAPTER, chapter_id, chapter.model_dump())
    name = chapter.name + (f" · {of.name.strip() or 'Other music'}" if choice else "")
    message = f"{name} plays {action.label} from the next time it starts"
    engine.activity.log("info", "music", message, {"chapter_id": chapter_id, "choice": choice or None, "uri": uri, "user_id": who})
    engine.wake()
    return True, message
