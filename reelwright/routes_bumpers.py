"""/api/bumpers*: intros and outros (bumpers.py) and the rules that pick them. Behind the same token / Host / Origin
guards as every /api/* route (server.py)."""
import os

from fastapi import APIRouter, HTTPException

from . import bumpers, store

router = APIRouter(prefix="/api/bumpers")


@router.get("")
def list_bumpers():
    return sorted(store.find("bumper"), key=lambda b: (b["kind"] != "intro", -(b.get("created") or 0)))


@router.post("")
def create_bumper(body: dict):
    b = store.put("bumper", bumpers.clean(body))
    r = store.get("pref", bumpers.RULES_ID) or {"id": bumpers.RULES_ID}
    # outro on by default: the first one made becomes the default, as does one made after the default was deleted,
    # but never after the creator chose "None" (saved as outro: None)
    if b["kind"] == "outro" and r.get("outro", "unset") is not None and not bumpers.rules()["outro"]:
        store.put("pref", {**r, "outro": b["id"]})
    return b


@router.get("/rules")
def get_rules():
    from .ai import VIDEO_TYPES
    return {**bumpers.rules(), "types": VIDEO_TYPES}


@router.put("/rules")
def put_rules(body: dict):
    store.put("pref", {"id": bumpers.RULES_ID, **bumpers.clean_rules(body)})
    return get_rules()


def _get(bid: str) -> dict:
    b = store.get("bumper", bid)
    if not b:
        raise HTTPException(404, "That intro or outro no longer exists.")
    return b


@router.patch("/{bid}")
def patch_bumper(bid: str, body: dict):
    old = _get(bid)
    return store.put("bumper", {**old, **bumpers.clean(body, old)})


@router.get("/{bid}/preview")
def preview(bid: str):
    """The bumper as a small 9:16 video, rendered once per version of it (and of its library files)."""
    import hashlib
    import json

    from fastapi.responses import FileResponse

    from . import assets, config, media
    b = _get(bid)
    used = [store.get("asset", str(x)) for x in ((b.get("visual") or {}).get("asset_id"), b.get("sound_asset_id")) if x]
    key = hashlib.sha1(json.dumps([{k: b.get(k) for k in ("visual", "d", "sound_asset_id")}, used], sort_keys=True).encode()).hexdigest()[:12]
    folder = config.DATA / "cache" / "bumpers"
    out = folder / f"{bid}-{key}.mp4"
    if not out.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{bid}-*.mp4"):
            old.unlink(missing_ok=True)
        tmp = folder / f".{bid}-{key}-{store.new_id()}.mp4"  # a second click renders its own: neither glob nor reader sees it
        try:
            media.bumper_clip(b, *bumpers.files(b), tmp, (540, 960), 30, True, assets.uploaded_font_files())
            try:
                os.replace(tmp, out)
            except PermissionError:  # Windows: another request's copy is in place and being served; it is the same
                if not out.is_file():
                    raise
        finally:
            tmp.unlink(missing_ok=True)
    return FileResponse(out, media_type="video/mp4")


@router.delete("/{bid}")
def delete_bumper(bid: str):
    _get(bid)
    store.delete("bumper", bid)  # a default naming it is none, a category or clip pick automatic (bumpers.rules/resolve)
    from . import config
    for old in (config.DATA / "cache" / "bumpers").glob(f"{bid}-*.mp4"):
        old.unlink(missing_ok=True)
    return {"ok": True}
