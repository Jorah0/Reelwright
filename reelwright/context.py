"""Setup-payoff guard: a pick that opens mid-story ("He says…", "And then…", "So we ran…") loses the viewer who never saw
the setup. guard() reaches the start back to the nearest sentence that stands on its own, as long as the clip stays within
the max length and doesn't cross an arc boundary (a long pause, or a hard scene cut between sentences). When the setup
can't fit, the clip is flagged and card() can write a 2-second "Earlier: …" line, shown through the existing headline
banner (card_edit), so rendering needs no change.

skip_filler() keeps picks out of the parts of a stream nobody clips: sponsor reads, "brb" breaks, like-and-subscribe,
intros and outros. It runs before guard(), which never reaches back into one of them.
"""
import re

from pydantic import BaseModel, Field

from . import ai, media

OPENERS = {"and", "but", "so", "because", "then", "which", "also", "plus", "or", "anyway", "that", "those",
           "it", "he", "she", "they", "him", "her", "them", "his", "its", "their"}
PRONOUNS = {"he", "she", "they", "him", "her", "them", "his", "hers", "their"}  # someone named earlier, not in the clip
MARKERS = {"honestly", "okay", "ok", "alright", "well", "yeah", "yes", "oh", "like", "actually", "basically", "literally",
           "um", "uh", "watch", "look", "listen", "see", "now"}  # discourse markers: say nothing about what came before
REACT = {"wait"}  # "Wait, …" reacts to something already happening
POINTS_BACK = {"again"}  # "… fall off the map again": it happened before
FILLER = re.compile(
    r"\b(sponsored by|(today[’']?s|our) sponsor|(promo|discount|my) code|code \w+ at checkout|percent off|\d+ ?% off|"
    r"link in (the )?description|"
    r"brb|be right back|(grab|get) (a |some )?(drink|water|snack)|need (some |a )?(water|drink|break)|take a (quick )?break|"
    r"quick break|where were we|"
    r"like and subscribe|smash that like|(hit|forget to|remember to) (subscribe|follow)|welcome (back|in)|"
    r"that[’']?s it for today|see you next|thanks for watching|last one for today|nothing (is )?happening|nothing happens|"
    r"this is boring)\b"
    r"|^\W*((okay|ok|alright|and)\W+)?i[’']?m back\W*$",  # "I'm back" as the whole line, not "I'm back in the fight"
    re.IGNORECASE)  # ponytail: phrase list; a punchline that reuses one ("…and nothing happens!") still reads as filler
FILLER_SHARE = 0.5  # a pick that is this much filler talk after trimming is dropped
PAUSE = 2.0       # seconds of silence between sentences that mark a new arc
CARD_SECONDS = 2.0


def _words(text: str) -> list[str]:
    return [w.strip(".,!?;:\"()…-").split("'")[0] for w in str(text or "").lower().replace("’", "'").split()]


def dangling(text: str) -> bool:
    """The sentence leans on something said before it: opens (after any "honestly", "okay", "yeah"…) with a connector or a
    pronoun, names a person by pronoun in its first few words, reacts ("Wait, …") or points back ("… again").
    ponytail: word lists, not coreference; a smarter check needs the AI or a parser."""
    w = [x for x in _words(text) if x]
    if not w:
        return False
    if w[0] in REACT or POINTS_BACK & set(w):
        return True
    k = next((n for n, x in enumerate(w) if x not in MARKERS), len(w))
    rest = w[k:]
    return bool(rest) and (rest[0] in OPENERS or bool(PRONOUNS & set(rest[:6])))


def skip_filler(clips: list[dict], segments: list[dict], min_len: float) -> list[dict]:
    """Each clip with its leading and trailing filler sentences cut off; dropped when nothing else is left, when it gets
    shorter than min_len, or when filler is still most of its talk. A clip with no filler comes back as the same dict."""
    out = []
    for c in clips:
        inside = [s for s in segments if min(s["end"], c["end"]) - max(s["start"], c["start"]) > 0.25]
        flags = [bool(FILLER.search(str(s.get("text") or ""))) for s in inside]
        if not any(flags):
            out.append(c)
            continue
        a, b = 0, len(inside)
        while a < b and flags[a]:
            a += 1
        while b > a and flags[b - 1]:
            b -= 1
        if a == b:
            continue  # all filler
        start = max(c["start"], inside[a]["start"]) if a else c["start"]
        end = min(c["end"], inside[b - 1]["end"]) if b < len(inside) else c["end"]
        said = [max(0.0, min(s["end"], end) - max(s["start"], start)) for s in inside[a:b]]  # seconds of each sentence kept
        talk, filler = sum(said), sum(t for t, f in zip(said, flags[a:b], strict=True) if f)
        if end - start < min_len or (talk and filler / talk >= FILLER_SHARE):
            continue
        out.append(c if (start, end) == (c["start"], c["end"]) else {**c, "start": start, "end": end})
    return out


def guard(clips: list[dict], segments: list[dict], max_len: float, signals: dict | None = None) -> list[dict]:
    """Each clip, its start moved back to its setup when that fits ("context": {"extended_from"}), or flagged
    "needs_context" when it can't be reached. Clips that already start on a standalone sentence come back unchanged."""
    cuts = (signals or {}).get("scenes") or []
    out = []
    for c in clips:
        i = next((k for k, s in enumerate(segments) if s["end"] > c["start"] + 0.25), None)
        if i is None or not dangling(segments[i]["text"]):
            out.append(c)
            continue
        j = i
        while j > 0 and dangling(segments[j]["text"]):
            prev, cur = segments[j - 1], segments[j]
            if (c["end"] - prev["start"] > max_len or cur["start"] - prev["end"] >= PAUSE or FILLER.search(prev["text"])
                    or any(prev["end"] - 0.05 <= t <= cur["start"] + 0.05 for t in cuts)):
                break
            j -= 1
        if dangling(segments[j]["text"]):  # blocked before reaching a standalone sentence: keep the cut, say so
            out.append({**c, "needs_context": True})
        else:
            out.append({**c, "start": segments[j]["start"], "context": {"extended_from": c["start"]}})
    return out


class ContextCard(BaseModel):
    needed: bool = Field(description="true only if a viewer who missed what came before would be lost")
    card: str = Field(description="what happened just before the clip, at most 60 characters, plain words")


CARD_SYSTEM = ("A short clip was cut from a longer video, but it starts after its setup. Write the one line a viewer who missed "
               "the start needs (who or what it is about), at most 60 characters, shown for 2 seconds. No 'Earlier' prefix, "
               "no spoilers of the payoff. If the clip makes sense on its own, say it isn't needed.")


def card(clip: dict, segments: list[dict]) -> str | None:
    """One small, low-effort call (the provider routed for titles) over the 2 minutes before the clip."""
    before = ai.transcript_lines(segments, clip["start"] - 120, clip["start"])
    inside = ai.transcript_lines(segments, clip["start"], clip["end"])
    r = ai._ask(CARD_SYSTEM, f"BEFORE THE CLIP:\n{before or '(nothing)'}\n\nTHE CLIP:\n{inside[:2000]}", ContextCard,
                effort="low", provider=ai.route("meta"))
    text = media.headline_text(r.card.strip().removeprefix("Earlier:").strip(), 60) if r.needed else ""
    return f"Earlier: {text}" if text else None


def card_edit(edit: dict, text: str) -> dict | None:
    """The edit patch that shows the card as a headline for its first seconds; None when the clip has a headline of its own."""
    if ((edit or {}).get("headline") or {}).get("on"):
        return None
    return {"headline": {"on": True, "text": text, "kicker": "", "theme": "auto", "position": "top",
                         "show": "first_n_seconds", "seconds": CARD_SECONDS, "push": False}}
