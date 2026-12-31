"""The search for music on Spotify, for the pages that pick it."""

from __future__ import annotations

from ..ha.client import HAClient
from ..models import Settings


def spotify_entity(ha: HAClient, s: Settings) -> str | None:
    if s.spotify_entity:
        return s.spotify_entity
    for eid, st in ha.states.items():
        if eid.startswith("media_player.") and "sp_user_id" in (st.get("attributes") or {}):
            return eid
    return None


async def spotify_search(ha: HAClient, s: Settings, query: str, kind: str, limit: int = 12) -> list[dict]:
    """Search playlists / albums / artists through the SpotifyPlus integration (read-only)."""
    eid = spotify_entity(ha, s)
    if not eid:
        raise RuntimeError("no SpotifyPlus media_player configured (Settings → System → Connections)")
    service = {"playlist": "search_playlists", "album": "search_albums", "artist": "search_artists"}.get(kind)
    if not service:
        raise ValueError("type must be playlist, album or artist")
    res = await ha.call_service(
        "spotifyplus", service, data={"entity_id": eid, "criteria": query, "limit_total": max(1, min(limit, 50))}, return_response=True
    )
    body = (res or {}).get("response") or {}
    items = ((body.get("result") or {}).get("items")) or []
    out: list[dict] = []
    for it in items:
        if not it:
            continue
        images = it.get("images") or []
        if kind == "playlist":
            sub = (it.get("owner") or {}).get("display_name") or ""
            extra = f"{it.get('tracks', {}).get('total', '')} tracks" if isinstance(it.get("tracks"), dict) else ""
        elif kind == "album":
            sub = ", ".join(a.get("name", "") for a in it.get("artists") or [])
            extra = str(it.get("release_date") or "")[:4]
        else:
            sub = ", ".join((it.get("genres") or [])[:3])
            extra = f"{(it.get('followers') or {}).get('total', '')} followers" if it.get("followers") else ""
        out.append(
            {
                "uri": it.get("uri"),
                "name": it.get("name"),
                "type": kind,
                "subtitle": sub,
                "extra": extra,
                "image": images[-1].get("url") if images else None,  # smallest image last
                "image_large": images[0].get("url") if images else None,
            }
        )
    return [o for o in out if o["uri"]]
