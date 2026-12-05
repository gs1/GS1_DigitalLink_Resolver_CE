"""
The generator of GS1 values shared by the fuzzing programs (Documentation/adr/0071-adversarial-verification.md):
test_fuzz_paths.py sends its values to the resolver as paths, test_validators_compared.py gives the same values to the
portal's, the data entry API's and the resolver's checks. Seeded by the caller (a random.Random per case), so a case
is reproduced by its seed and number; the draws are in a fixed order, so a seed gives the same cases in every run.
"""
from urllib.parse import quote

CSET82 = "!\"%&'()*+,-./0123456789:;<=>?ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz"
CSET39 = "#-/0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# characters outside both sets: a space, letters and symbols beyond ASCII, controls, invisible ones, the ASCII
# symbols set 82 leaves out
OUTSIDE = [" ", "é", "€", "\u0000", "\n", "\t", "​", "﻿", "\\", "^", "`", "{", "}", "|", "~", "[", "]", "@", "$"]


def value_for(rng, ai, registered):
    """A value for the AI: one of the registered values (registered: AI -> values), a value of the AI's character set
    of 1 to 20 characters, or a bent one (too long, empty, a character outside the sets); (value, whether it is a
    plain value of the set within 20 characters)."""
    roll = rng.random()
    if roll < 0.35:
        return rng.choice(registered.get(ai, ["X1"])), True
    if roll < 0.70:
        charset = CSET39 if ai in ("7040",) else CSET82
        return "".join(rng.choice(charset) for _ in range(rng.randint(1, 20))), True
    if roll < 0.80:
        return "".join(rng.choice(CSET82) for _ in range(rng.randint(21, 400))), False      # too long
    if roll < 0.85:
        return "", False
    text = list(rng.choice(registered.get(ai, ["X1"])))
    text.insert(rng.randrange(len(text) + 1), rng.choice(OUTSIDE))
    return "".join(text), False


def encode(rng, value):
    """A value as a path segment: percent-encoded as it should be, or in one of the ways clients and attackers do."""
    roll = rng.random()
    if roll < 0.70:
        return quote(value, safe=""), True
    if roll < 0.80:                                                  # every character encoded, in either case
        text = "".join(f"%{b:02X}" for b in value.encode())
        return (text.lower() if rng.random() < 0.5 else text), True
    if roll < 0.88:
        return quote(value, safe="/"), False                         # a slash left as it is
    if roll < 0.92:
        return quote(quote(value, safe=""), safe=""), False          # encoded twice
    if roll < 0.94:
        return quote(value, safe="") + rng.choice(["%FF", "%C3", "%E2%82", "%F0%9F%98%80"]), False   # stray bytes
    return quote(value, safe="!$&'()*+,;=:@/?"), False               # reserved characters left as they are


def key_segment(rng, anchor):
    """The primary key's AI and value, usually as registered, sometimes bent; (AI, value, whether the resolver must
    read it as the anchor's key)."""
    ai, value = anchor.strip("/").split("/", 1)
    roll = rng.random()
    if roll < 0.75:
        return ai, value, True
    variants = [
        (ai, value[1:] if ai == "01" and value.startswith("0") else value, ai == "01"),   # a GTIN-13
        (ai, value[:-1] + str((int(value[-1]) + 1) % 10) if value[-1].isdigit() else value, False),   # check digit
        (ai, value + "0", False), (ai, value[:-2], False), (ai, value.lower(), ai != "8004"),
        (ai, "".join(f"%{b:02X}" for b in value.encode()), True),
        ("0" + ai, value, False), (ai.lstrip("0") or "0", value, False),
        ("".join(f"%{b:02X}" for b in ai.encode()), value, True),
        (ai, value + rng.choice(["", "%2F", "/", "%00", "..", "%20"]), False),
        (ai, value + rng.choice(["%C3%A9", "%E2%82%AC", "%FF", "%C3%28", "%ED%A0%80"]), False),   # not ASCII, not UTF-8
    ]
    return rng.choice(variants)
