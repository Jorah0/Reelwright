"""Intros and outros ("bumpers"): a short segment joined before or after a clip when it renders. A bumper is a library
picture/video or a colour card with a line of text, an optional sound (a song export is a sound asset), and a length.
Which one a clip gets: the clip's own pick, else its project category's, else the default (pref doc bumper_rules)."""
import re

from fastapi import HTTPException

from . import store

KINDS = ("intro", "outro")
LIMITS = {"intro": (0.5, 1.5, 1.0), "outro": (0.5, 5.0, 2.5)}  # min, max, default seconds: intros cost Shorts viewers
VISUAL_KINDS = ("image", "video", "gif")
RULES_ID = "bumper_rules"


def _types() -> dict:
    from .ai import VIDEO_TYPES
    return VIDEO_TYPES


def _visual(v) -> dict:
    if isinstance(v, dict) and v.get("asset_id"):
        a = store.get("asset", str(v["asset_id"]))
        if not a or a.get("kind") not in VISUAL_KINDS:
            raise HTTPException(400, "The look must be a picture or video from the media library.")
        return {"asset_id": a["id"]}
    if isinstance(v, dict) and isinstance(v.get("color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v["color"]):
        text = str(v.get("text") or "").strip()
        if len(text) > 60:
            raise HTTPException(400, "Card text is at most 60 characters.")
        return {"color": v["color"].lower(), "text": text}
    raise HTTPException(400, "The look must be a library picture or video, or a colour (#rrggbb) with text.")


def clean(body: dict, old: dict | None = None) -> dict:
    """A bumper doc from a POST (old=None) or a PATCH over `old`; kind is fixed once made."""
    b = {**(old or {}), **{k: v for k, v in (body or {}).items() if k != "kind"}}
    kind = (old or body or {}).get("kind")
    if kind not in KINDS:
        raise HTTPException(400, "kind must be intro or outro.")
    lo, hi, dflt = LIMITS[kind]
    try:
        d = float(b.get("d", dflt))
    except (TypeError, ValueError):
        raise HTTPException(400, "Length must be a number of seconds.")
    if d != d:  # NaN
        raise HTTPException(400, "Length must be a number of seconds.")
    snd = b.get("sound_asset_id") or None
    if snd:
        a = store.get("asset", str(snd))
        if not a or a.get("kind") != "sound":
            raise HTTPException(400, "The sound must be a sound from the media library.")
        snd = a["id"]
    visual = _visual(b.get("visual")) if old is None or "visual" in (body or {}) else old["visual"]  # a deleted picture: the card (files())
    return {"name": str(b.get("name") or kind.title()).strip()[:60] or kind.title(), "kind": kind, "visual": visual,
            "d": round(min(max(d, lo), hi), 2), "sound_asset_id": snd,
            "mode": "overlay" if kind == "intro" and b.get("mode") == "overlay" else "segment"}


def _bumper(bid, kind: str) -> dict | None:
    b = store.get("bumper", str(bid)) if bid else None
    return b if b and b.get("kind") == kind else None


def _pick(v, kind: str, allow_default: bool):
    """A rule value: None/"default" (when allowed), "none", or an existing bumper id of that kind."""
    if v in (None, "") or (allow_default and v == "default"):
        return "default" if allow_default else None
    if v == "none":
        return "none" if allow_default else None
    if _bumper(v, kind):
        return str(v)
    raise HTTPException(400, f"That {kind} no longer exists.")


def clean_rules(body: dict) -> dict:
    """{intro, outro: id|None, by_type: {video_type: {intro, outro: "default"|"none"|id}}}."""
    body = body or {}
    out = {k: _pick(body.get(k), k, False) for k in KINDS}
    by = body.get("by_type") or {}
    if not isinstance(by, dict):
        raise HTTPException(400, "by_type must map categories to choices.")
    out["by_type"] = {}
    for vt, r in by.items():
        if vt not in _types() or not isinstance(r, dict):
            raise HTTPException(400, f"Unknown category: {vt}.")
        row = {k: _pick(r.get(k), k, True) for k in KINDS}
        if any(v != "default" for v in row.values()):
            out["by_type"][vt] = row
    return out


def rules() -> dict:
    """The saved rules with ids of deleted bumpers dropped (a deleted default is no default)."""
    r = store.get("pref", RULES_ID) or {}
    out = {k: r.get(k) if _bumper(r.get(k), k) else None for k in KINDS}
    out["by_type"] = {vt: {k: v if v in ("default", "none") or _bumper(v, k) else "default" for k, v in row.items()}
                      for vt, row in (r.get("by_type") or {}).items()}
    return out


def _file(aid, kinds) -> tuple:
    from . import assets
    a = store.get("asset", str(aid)) if aid else None
    return (assets.path(a), a["kind"]) if a and a.get("kind") in kinds and assets.path(a).is_file() else (None, None)


def files(b: dict) -> tuple:
    """(visual path, its kind, sound path) for media.bumper_clip; a deleted library file is None (the colour card /
    silence then)."""
    vis, kind = _file((b.get("visual") or {}).get("asset_id"), VISUAL_KINDS)
    return vis, kind, _file(b.get("sound_asset_id"), ("sound",))[0]


def asset_ids(b: dict) -> list:
    """The library assets this bumper puts in a render (a deleted one drops out, as in files()): for credits."""
    vis, _, snd = files(b)
    return [x for x, f in (((b.get("visual") or {}).get("asset_id"), vis), (b.get("sound_asset_id"), snd)) if f]


def overlays(b: dict, length: float, start: float = 0.0, keeps=None, speed: float = 1.0) -> list:
    """An intro shown over the clip's first seconds: clip overlays (picture/video centred, or the card's text, plus
    its sound) for _render_clip, which resolves them like the creator's own. Overlays are in clip time; the intro's
    length is in the output, so it's mapped back through the clip's speed and jump cuts (keeps, source seconds)."""
    from .media import remap, unmap
    out_kept = float(b["d"]) * speed  # kept source seconds the intro spans
    d = unmap(remap(start, keeps) + out_kept, keeps) - start if keeps else out_kept
    base = {"t": 0.0, "d": round(min(d, length), 3), "x": 0.5, "y": 0.5, "anim": "fade", "layer": 50,
            "volume": 1.0, "cutaway": False}
    out, vis = [], b.get("visual") or {}
    a = store.get("asset", str(vis.get("asset_id") or ""))
    if a and a.get("kind") in VISUAL_KINDS:
        out.append({**base, "id": "intro", "kind": a["kind"], "asset_id": a["id"], "w": 0.6})
    elif vis.get("text"):
        out.append({**base, "id": "intro", "kind": "text", "text": vis["text"], "w": 0.8})
    if b.get("sound_asset_id"):
        out.append({**base, "id": "intro_sound", "kind": "sound", "asset_id": b["sound_asset_id"], "w": 0.3})
    return out


def resolve(clip: dict, proj: dict | None) -> dict:
    """{intro, outro: bumper doc | None} for this clip: its own pick, else its category's, else the default."""
    r, e = rules(), clip.get("edit") or {}
    vt = ((proj or {}).get("video_type") or {}).get("type")
    out = {}
    for k in KINDS:
        v = e.get(k) or "auto"
        if v not in ("auto", "none") and not _bumper(v, k):  # a deleted pick: automatic, as the Editor shows it
            v = "auto"
        if v == "auto":
            v = (r["by_type"].get(vt) or {}).get(k, "default")
        if v == "default":
            v = r[k]
        out[k] = None if v in (None, "none") else _bumper(v, k)
    return out
