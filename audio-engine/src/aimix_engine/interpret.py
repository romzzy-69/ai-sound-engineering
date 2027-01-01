"""Turns a plain-language request into changes to the brief. Rules only: no model, no internet.

It understands a fixed vocabulary. When it does not understand, or a request could mean more than
one thing, it asks instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .brief import Brief, MasterAdjust, PartAdjust
from .profiles import available, instruments

# word pattern -> (what it is about, +1 if the word means "more" of it, is it a complaint by nature?)
VOCABULARY: list[tuple[str, str, int, bool]] = [
    (r"harsh(ness)?|sharp|piercing|shrill|brittle|ear ?piercing|upper mids?|high mids?|scratchy", "harsh", 1, True),
    (r"mud(dy|diness)?|boxy|boomy|boominess|low mids?|cloudy|woolly", "mud", 1, True),
    (r"dull|muffled|dark(er)?", "brightness", -1, True),
    (r"bright(er|ness)?|air(y|ier)?|sparkle|shiny|treble|highs?|crisp(er)?", "brightness", 1, False),
    (r"thin(ner)?|weak|tinny|cold", "warmth", -1, True),
    (r"warm(er|th)?|full(er|ness)?|thick(er)?|bod(y|ied)|rich(er)?|bass|low end", "warmth", 1, False),
    (r"buried|lost|hidden|drowned( out)?|(can ?not|can't|cant|hard to|hardly|barely) hear", "level", -1, True),
    (r"loud(er)?|forward|up front|upfront|volume|higher|raised?|up", "level", 1, False),
    (r"quiet(er)?|soft(er)?|back|down|lower|behind|underneath", "level", -1, False),
    (r"clear(er|ly)?|clarity|present|presence|cuts? through|defin(ed|ition)|intelligib(le|ility)|stand out", "presence", 1, False),
    (r"compress(ed|ion)?|squash(ed)?|squeezed|lifeless|flat|over[- ]?processed|pumping", "control", 1, True),
    (r"dynamics?|breath(e|ing)?( room)?|open(er)?|natural|lively|alive|punch(y|ier)?", "control", -1, False),
    (r"uneven|jumpy|all over the place|inconsistent", "control", -1, True),
    (r"even(er)?|consistent|controlled|steady|steadier|tight(er)?|smooth(er)?", "control", 1, False),
    (r"wid(e|er|th)|spread|stereo", "width", 1, False),
    (r"narrow(er)?", "width", -1, False),
    (r"reverb|echo(ey)?|wet(ter)?|spacious|roomy|roomier|space|ambien(t|ce)|distant", "reverb", 1, False),
    (r"dry|drier|dryer|close(r)?|intimate", "reverb", -1, False),
]
LIMITS = {  # axis -> (normal step, name when going up, name when going down)
    "level": (1.5, "louder", "quieter"), "presence": (1.5, "clearer", "less forward in tone"),
    "brightness": (1.5, "brighter", "darker"), "warmth": (1.5, "warmer", "leaner"), "mud": (2.0, "", "less muddy"),
    "harsh": (2.0, "", "less harsh"), "control": (0.5, "more even", "more natural and dynamic"),
    "reverb": (3.0, "more reverb", "less reverb"), "width": (0.2, "wider", "narrower"),
}
ROLE_NAMES = {x.id: x.spoken for x in instruments().values()}
NOT_A_PART = r"\bbass(?= (in|on|from|to|out of) )|\bbreath(e|ing) room\b"  # "more bass in the guitar"
FILLER = r"\b(please|the|a|an|bit|little|lot|some|of|much|i|we|want|needs?|would|like|can|you|add|give|me|it|make|there is)\b"
WHOLE = r"\b(mix|everything|whole (thing|song|mix)|song|track|overall|all of it|it all|master|result|it)\b"
LESS = r"\b(less|reduce|cut|lower|remove|tame|soften|calm|clean up|cleanup|not so|not as|fewer|ease|drop|fix|get rid of)\b"
MORE = r"\b(more|add|increase|boost|extra|give|bring out|raise|enhance|not \w+ enough|needs?|lacks?|lacking|missing)\b"
LITTLE = r"\b(a (little|bit|touch|tad|hair)|slightly|somewhat|subtl[ey]|gently)\b"
LOT = r"\b(a lot|(?<!too )much|way|far|really|very|significantly|loads|heaps|massively|too)\b"


@dataclass
class Understanding:
    brief: Brief
    changes: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text) is not None


def _targets(clause: str, brief: Brief) -> tuple[list[str], str | None, list[str]]:
    """Parts named in the clause, or a question when a name fits several, and the words that named them."""
    clause = re.sub(NOT_A_PART, lambda m: "_" * len(m.group()), clause)
    spans = [(m.start(), m.end(), p.name, None) for p in brief.parts
             for m in re.finditer(rf"(?<!\w){re.escape(p.name.lower())}(?!\w)", clause)]
    spans += [(m.start(), m.end(), None, m.group(1)) for role in dict.fromkeys(p.role for p in brief.parts)
              for m in re.finditer(rf"\b({ROLE_NAMES[role]})s?\b", clause)]
    kept: list[tuple] = []  # "bass drum" is the kick, not the bass: the longest name wins
    for span in sorted(spans, key=lambda x: (x[0] - x[1], x[2] is None)):
        if all(span[1] <= k[0] or span[0] >= k[1] for k in kept):
            kept.append(span)
    exact = [k for k in kept if k[2]]
    if exact:
        return [p.name for p in brief.parts if any(k[2] == p.name for k in exact)], None, [clause[k[0] : k[1]] for k in exact]
    if kept:
        start, end, _, word = kept[0]
        fits = [p.name for p in brief.parts
                if any(re.fullmatch(ROLE_NAMES[p.role], w) for w in (word, word.removesuffix("s")))]
        if len(fits) > 1 and not clause[start:end].endswith("s"):
            return [], f"Which one do you mean by “{word}”: {' or '.join(fits)}?", []
        return fits, None, [clause[start:end]]
    words = [w for p in brief.parts for w in p.name.lower().split() if len(w) > 3]
    close = [p.name for p in brief.parts if any(_has(rf"\b{re.escape(w)}s?\b", clause) for w in p.name.lower().split()
                                               if len(w) > 3 and words.count(w) == 1)]
    return close, None, []


def _clauses(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    text = re.sub(r"\b(clean up|bring up|turn up|bring down|turn down) and\b", r"\1", text)
    return [c.strip() for c in re.split(r"[;!?\n]+|\.(?!\d)|,\s*|\b(?:and|but|then|while|plus|also)\b", text) if c and c.strip()]


def _size(clause: str) -> float:
    if _has(LITTLE, clause):
        return 0.6
    return 2.0 if _has(LOT.replace("|too", ""), clause) else 1.0


def _direction(clause: str, pattern: str, sign: int, complaint: bool) -> int:
    """+1 raises what the word is about, -1 lowers it."""
    before = clause[: re.search(rf"\b({pattern})\b", clause).start()]
    if re.search(r"\bnot\b[^,]*\benough\b|\b(more|extra|add|increase|boost|needs?|lacks?|lacking|missing)\b[\w\s]*$", before + " "):
        return sign
    if _has(rf"\bnot\s+(\w+\s+)?({pattern})\s+enough\b", clause):
        return sign
    if _has(r"\btoo\b", before) or _has(LESS, before) or complaint:
        return -sign
    return sign


def interpret(text: str, brief: Brief) -> Understanding:
    result = Understanding(brief)
    parts = {p.name: p.adjust.model_dump() for p in brief.parts}
    master = brief.master.model_dump()
    top = {"style": brief.style, "delivery": brief.delivery, "dry": brief.dry, "reverb_db": brief.reverb_db}
    flips: set[str] = set()
    cautions: list[tuple[list[str | None], str]] = []
    remembered: list[str] = []
    understood_any = False

    def adjust(name: str | None, axis: str, amount: float) -> None:
        """Apply one change to a part, or to the whole mix when name is None."""
        step, up, down = LIMITS[axis]
        label = up if amount > 0 else down
        if name is None and axis == "reverb":
            old = top["reverb_db"]
            top["reverb_db"] = min(10.0, max(-12.0, old + amount))
            top["dry"] = top["dry"] and amount < 0
            moved = top["reverb_db"] - old
            size = f"{abs(moved):.1f} dB"
        elif name is None and axis in ("level", "brightness", "warmth", "control"):
            key = {"level": "loudness_db"}.get(axis, "control" if axis == "control" else f"{axis}_db")
            limit = 1.0 if axis == "control" else 6.0 if axis == "level" else 3.0
            old = master[key]
            master[key] = min(limit, max(-limit, old + amount))
            moved = master[key] - old
            size = "" if axis == "control" else f"{abs(moved):.1f} dB"
            if axis == "control":  # the whole mix should breathe, not only the master
                for values in parts.values():
                    values["control"] = min(1.0, max(-1.0, values["control"] + amount))
        elif name is None:
            for part in parts:
                adjust(part, axis, amount)
            return
        else:
            key = axis if axis in ("control", "width") else f"{axis}_db"
            info = PartAdjust.model_fields[key].metadata
            low, high = (next(getattr(m, k) for m in info if hasattr(m, k)) for k in ("ge", "le"))
            old = parts[name][key]
            parts[name][key] = round(min(high, max(low, old + amount)), 2)
            moved = parts[name][key] - old
            size = "" if axis in ("control", "width") else f"{abs(moved):.1f} dB"
        who = name or "Whole mix"
        if abs(moved) < 1e-6:
            result.questions.append(f"{who} is already as far towards “{label or axis}” as this engine goes.")
        else:
            result.changes.append(f"{who}: {label}{f' by {size}' if size else ''}")

    for clause in _clauses(text):
        names, question, said = _targets(clause, brief)
        if question:
            result.questions.append(question)
            remembered = []
            understood_any = True
            continue
        whole = not names and _has(WHOLE, clause) and not (remembered and _has(r"\bit\b", clause)
                                                           and not _has(WHOLE.replace("|it)", ")"), clause))
        if names:
            remembered = names
        elif whole:
            remembered = []
        targets: list[str | None] = list(names or remembered) or [None]

        # Protective remarks: "without making it harsh", "keep its body", "don't squash them".
        guard = re.search(r"\b(without|keep|don't|dont|do not|never|make sure|as long as|not making)\b(.*)", clause)
        ask = clause[: guard.start()].strip() if guard else clause
        if guard:
            understood_any = True
            rest = guard.group(2)
            cautions.append((targets, rest))  # applied last, once the change they refer to is known
            # "keep the drums punchy" is a request as well as a guard.
            if re.match(r"keep|make sure", guard.group(1)) and not _has(r"bod(y|ied)|centre|center|mono", rest):
                ask = f"{ask} {rest}".strip()
        if not ask:
            continue

        flip = re.search(r"\b(flip|invert|reverse)\b( the)?( polarity| phase)?( of)?( the)?\s*(.*)", ask)
        if flip:
            wanted = re.sub(r"\b(polarity|phase|mic|mics)\b", "", flip.group(6)).strip()
            mics = [m.name for p in brief.parts for m in p.mics]
            fits = [m for m in mics if m.lower() == flip.group(6).strip()] or [
                m for m in mics if wanted and all(w.rstrip("s") in m.lower() for w in wanted.split())]
            understood_any = True
            if len(fits) == 1:
                flips.add(fits[0])
                result.changes.append(f"{fits[0]}: polarity flipped")
            else:
                result.questions.append(f"Which recording should be flipped: {', '.join(fits or mics)}?")
            continue

        style = next((s for s in available("genres") if _has(rf"\b{s}\b", ask)), None)
        if style and style != top["style"]:
            top["style"], understood_any = style, True
            result.changes.append(f"Style: {style}")
        if _has(r"\bmaster\b", ask) and _has(r"\bconservative|gentle|dynamic\b", ask) and top["delivery"] != "conservative":
            top["delivery"], understood_any = "conservative", True
            result.changes.append("Master: conservative")
            continue
        if _has(r"\b(no|without|remove( all)?( the)?|turn off( the)?) (reverb|echo)\b|\b(completely|totally|bone) dry\b", ask):
            understood_any = True
            if targets == [None]:
                top["dry"] = True
                result.changes.append("Whole mix: no reverb")
            else:
                for target in targets:
                    parts[target]["reverb_db"] = -20.0
                    result.changes.append(f"{target}: almost no reverb")
            continue
        side = re.search(r"\b(hard |far |slightly |a (?:little|bit) )?(?:to the )?(left|right|cent(?:re|er)|middle)\b", ask)
        if side and not _has(r"\b(keep|stable)\b", clause):
            understood_any = True
            place = side.group(2)
            amount = {"hard ": 1.0, "far ": 0.8, "slightly ": 0.2, "a little ": 0.2, "a bit ": 0.2}.get(side.group(1) or "", 0.5)
            pan = 0.0 if place[0] in "cm" else -amount if place == "left" else amount
            for target in targets:
                if target is None:
                    result.questions.append(f"What should move to the {place}?")
                else:
                    parts[target]["pan"] = pan
                    result.changes.append(f"{target}: moved to the {'centre' if pan == 0 else f'{place} ({amount * 100:.0f}%)'}")
            continue

        number = re.search(r"([+-]?\d+(?:\.\d+)?) ?db\b", ask)
        matched: set[str] = set()
        plain = ask  # without the names, so "the bass" is not taken for "more bass"
        for word in said:
            plain = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", " ", plain)
        if names and " ".join(re.sub(FILLER, "", plain).split()) in ("more", "less", "too"):  # "more piano"
            matched.add("level")
            for target in targets:
                adjust(target, "level", LIMITS["level"][0] * _size(ask) * (1 if _has(r"\bmore\b", plain) else -1))
        for pattern, axis, sign, complaint in VOCABULARY:
            if axis in matched or not _has(rf"\b({pattern})\b", plain):
                continue
            if axis == "level" and matched:  # "bring out more warmth", "roll back the highs"
                continue
            if axis == "level" and _has(r"\bsoften\b", plain):
                continue
            matched.add(axis)
            way = _direction(plain, pattern, sign, complaint)
            if axis in ("mud", "harsh") and way > 0:
                result.questions.append(f"Do you really want more {'mud' if axis == 'mud' else 'harshness'}? "
                                        "Try “warmer” or “brighter” instead.")
                continue
            step = LIMITS[axis][0] * _size(ask)
            if number and axis not in ("control", "width"):
                step = abs(float(number.group(1)))
            for target in targets:
                adjust(target, axis, way * step)
        understood_any = understood_any or bool(matched) or bool(style)
        if not matched and not style and not guard:
            result.questions.append(f"I did not understand “{ask}”.")

    for targets, rest in cautions:
        for target in targets:
            if target and _has(r"harsh|sharp|piercing|bright", rest) and parts[target]["presence_db"] > 0:
                parts[target]["presence_db"] = min(parts[target]["presence_db"], 1.0)
                parts[target]["harsh_db"] = min(parts[target]["harsh_db"], -1.0)
                result.changes.append(f"{target}: kept the extra clarity gentle, to avoid harshness")
            elif target and _has(r"bod(y|ied)|warm|full", rest) and parts[target]["mud_db"] < -1.5:
                parts[target]["mud_db"] = -1.5
                result.changes.append(f"{target}: limited the low-mid cut, to keep its body")
            elif _has(r"squash|compress|process|flat", rest):
                adjust(target, "control", -0.5)

    if not understood_any and not result.changes:
        result.questions.append("Try naming a part and a change, such as “make the lead a little louder” or “less reverb”.")
    result.questions = list(dict.fromkeys(result.questions))
    result.brief = Brief.model_validate({**brief.model_dump(), **top, "master": MasterAdjust(**master), "parts": [
        {**p.model_dump(), "adjust": parts[p.name], "mics": [
            {**m.model_dump(), "flip_polarity": m.flip_polarity != (m.name in flips)} for m in p.mics]} for p in brief.parts]})
    return result
