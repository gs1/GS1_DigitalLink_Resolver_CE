"""
Passwords found in public lists of breached passwords (Documentation/adr/0076-breached-passwords-and-api-key-
addresses.md, section 2): the list kept with the portal, breached_passwords.txt.gz (built by
tools/build_breached_list.py), read once per process; found() compares a password with it, ignoring letter case.
Nothing is sent anywhere and nothing records which password matched.
"""
import gzip
import os

LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "breached_passwords.txt.gz")
_words: frozenset[str] | None = None


def words() -> frozenset[str]:
    """The list, read on first use."""
    global _words
    if _words is None:
        with gzip.open(LIST, "rt", encoding="utf-8") as source:
            _words = frozenset(line.rstrip("\n") for line in source if line.strip())
    return _words


def found(password) -> bool:
    """Whether a password is in the list (letter case ignored)."""
    return isinstance(password, str) and password.lower() in words()
