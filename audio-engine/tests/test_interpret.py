"""Real phrases and what they must do. Includes the examples in the product specification."""

import pytest

from aimix_engine.brief import Brief
from aimix_engine.interpret import interpret


def brief(*parts, **extra):
    return Brief(parts=[{"name": name, "role": role, "focus": role in ("lead_guitar", "saxophone"), "mics": [
        {"name": f"{name} {mic}", "mic": mic, "source": {"file": "a.wav", "sha256": "0" * 64}} for mic in ("close", "far")]}
        for name, role in parts], **extra)


GUITARS = brief(("Rhythm Guitar", "rhythm_guitar"), ("Lead Guitar", "lead_guitar"))
DUO = brief(("Saxophone", "saxophone"), ("Acoustic Guitar", "acoustic_guitar"))
BAND = brief(("Lead Vocal", "other"), ("Drums", "other"), ("Rhythm Guitar", "rhythm_guitar"), ("Lead Guitar", "lead_guitar"))


def moved(text, start):
    """Everything that changed, as {(who, what): direction}."""
    out = {}
    after = interpret(text, start).brief
    for a, b in zip(start.parts, after.parts, strict=True):
        for key, value in b.adjust.model_dump().items():
            old = getattr(a.adjust, key)
            if value != old:
                out[a.name, key] = (value > (old or 0)) - (value < (old or 0))
    for key, value in after.master.model_dump().items():
        if value != getattr(start.master, key):
            out["master", key] = 1 if value > getattr(start.master, key) else -1
    for key in ("style", "delivery", "dry", "reverb_db"):
        if getattr(after, key) != getattr(start, key):
            out["mix", key] = getattr(after, key) if key != "reverb_db" else (1 if after.reverb_db > start.reverb_db else -1)
    return out


BIG = brief(("Bass", "bass"), ("Kick", "kick"), ("Snare", "snare"), ("Guitar", "rhythm_guitar"), ("Banjo", "banjo"),
            ("Vocals Banjo", "vocals"), ("Room", "room"), ("Grandad's box", "accordion"))
R, L, S, A = "Rhythm Guitar", "Lead Guitar", "Saxophone", "Acoustic Guitar"


@pytest.mark.parametrize("text,start,expected", [
    # From the specification
    ("Bring the lead guitar forward a little.", GUITARS, {(L, "level_db"): 1}),
    ("The rhythm guitar is too sharp; soften the upper mids.", GUITARS, {(R, "harsh_db"): -1}),
    ("The mix feels too compressed. Give it more breathing room.", GUITARS,
     {("master", "control"): -1, (R, "control"): -1, (L, "control"): -1}),
    ("Make the lead guitar more present without making it harsh.", GUITARS, {(L, "presence_db"): 1, (L, "harsh_db"): -1}),
    ("The rhythm guitar is muddy; clean up the low mids but keep its body.", GUITARS, {(R, "mud_db"): -1}),
    ("Keep the drums punchy and natural. Do not squash them.", BAND, {("Drums", "control"): -1}),
    ("Make the vocal clearer without making it sound over-processed.", BAND,
     {("Lead Vocal", "presence_db"): 1, ("Lead Vocal", "control"): -1}),
    ("Give the mix a warm, spacious feel", GUITARS, {("master", "warmth_db"): 1, ("mix", "reverb_db"): 1}),
    # Everyday wording
    ("sax louder", DUO, {(S, "level_db"): 1}),
    ("turn the sax down", DUO, {(S, "level_db"): -1}),
    ("the guitar is too loud", DUO, {(A, "level_db"): -1}),
    ("the guitar is too quiet", DUO, {(A, "level_db"): 1}),
    ("I can't hear the guitar", DUO, {(A, "level_db"): 1}),
    ("the sax is buried", DUO, {(S, "level_db"): 1}),
    ("less reverb on the sax", DUO, {(S, "reverb_db"): -1}),
    ("more reverb", DUO, {("mix", "reverb_db"): 1}),
    ("too much reverb", DUO, {("mix", "reverb_db"): -1}),
    ("no reverb", DUO, {("mix", "dry"): True}),
    ("the guitar sounds thin", DUO, {(A, "warmth_db"): 1}),
    ("the guitar sounds dull", DUO, {(A, "brightness_db"): 1}),
    ("the sax is not bright enough", DUO, {(S, "brightness_db"): 1}),
    ("the sax is too bright", DUO, {(S, "brightness_db"): -1}),
    ("make the sax warmer and the guitar brighter", DUO, {(S, "warmth_db"): 1, (A, "brightness_db"): 1}),
    ("make the guitar wider", DUO, {(A, "width"): 1}),
    ("put the guitar slightly left", DUO, {(A, "pan"): -1}),
    ("make the master louder", DUO, {("master", "loudness_db"): 1}),
    ("make it louder", DUO, {("master", "loudness_db"): 1}),
    ("make it rock", DUO, {("mix", "style"): "rock"}),
    ("the sax is harsh and the guitar is boomy", DUO, {(S, "harsh_db"): -1, (A, "mud_db"): -1}),
    # Instruments whose names mean something else too
    ("make the bass louder", BIG, {("Bass", "level_db"): 1}),
    ("more bass in the guitar", BIG, {("Guitar", "warmth_db"): 1}),
    ("more bass", DUO, {("master", "warmth_db"): 1}),
    ("the bass drum is too loud", BIG, {("Kick", "level_db"): -1}),
    ("drums louder", BIG, {("Kick", "level_db"): 1, ("Snare", "level_db"): 1}),
    ("less banjo", BIG, {("Banjo", "level_db"): -1}),
    ("vocals banjo brighter", BIG, {("Vocals Banjo", "brightness_db"): 1}),
    ("vocals warmer", BIG, {("Vocals Banjo", "warmth_db"): 1}),
    ("accordion quieter", BIG, {("Grandad's box", "level_db"): -1}),
    ("grandad's box louder", BIG, {("Grandad's box", "level_db"): 1}),
    ("the sax is too harsh, make it softer", DUO, {(S, "harsh_db"): -1, (S, "level_db"): -1}),
])
def test_phrases(text, start, expected):
    assert moved(text, start) == expected


@pytest.mark.parametrize("text,start,fragment", [
    ("make the guitar louder", GUITARS, "Which one"),
    ("add a tambourine", DUO, "did not understand"),
    ("rewrite the melody", DUO, "did not understand"),
    ("", DUO, "Try naming"),
    ("flip the far mic", DUO, "Which recording"),
])
def test_asks_instead_of_guessing(text, start, fragment):
    result = interpret(text, start)
    assert result.brief == start and not result.changes
    assert any(fragment in q for q in result.questions)


def test_amounts():
    def level(text):
        return interpret(text, DUO).brief.parts[0].adjust.level_db

    assert 0 < level("sax a little louder") < level("sax louder") < level("sax a lot louder")
    assert level("raise the sax by 2.5 dB") == 2.5
    assert interpret("too much reverb", DUO).brief.reverb_db == -3 == interpret("less reverb", DUO).brief.reverb_db
    assert interpret("way too much reverb", DUO).brief.reverb_db == -6


def test_requests_add_up_and_stop_at_the_limit():
    current = DUO
    for _ in range(12):
        current = interpret("sax louder", current).brief
    assert current.parts[0].adjust.level_db == 12
    assert "already as far" in interpret("sax louder", current).questions[0]


def test_flipping_twice_returns_to_the_start():
    once = interpret("flip saxophone far", DUO).brief
    assert [m.flip_polarity for m in once.parts[0].mics] == [False, True]
    assert interpret("flip saxophone far", once).brief == DUO
