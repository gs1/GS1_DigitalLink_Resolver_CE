#!/usr/bin/env python3
"""
Builds portal/breached_passwords.txt.gz, the list of breached passwords the portal refuses (Documentation/adr/0076-
breached-passwords-and-api-key-addresses.md, section 2), from two public lists as SecLists keeps them (MIT licence,
https://github.com/danielmiessler/SecLists, folder Passwords/Common-Credentials):

  xato-net-10-million-passwords-1000000.txt   the 1,000,000 most frequent passwords of the xato.net collection
  100k-most-used-passwords-NCSC.txt           the 100,000 most frequent of Have I Been Pwned, published by the NCSC

Each file is checked against its SHA-256 below. Kept: the entries of at least users.MIN_PASSWORD_LENGTH characters,
printable, not hexadecimal-coded ($HEX[...]), in lower case, sorted, one per line, compressed without a time stamp so
that the same files always give the same bytes.

  python portal/tools/build_breached_list.py <xato file> <ncsc file> [--check]

--check writes nothing and exits with status 1 when the list differs from what the files give.
"""
import argparse
import gzip
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.path.dirname(HERE)
OUT = os.path.join(PORTAL, "breached_passwords.txt.gz")
SOURCES = {"xato-net-10-million-passwords-1000000.txt":
           "424a3e03a17df0a2bc2b3ca749d81b04e79d59cb7aeec8876a5a3f308d0caf51",
           "100k-most-used-passwords-NCSC.txt": "c2e5696882c603b76bb67a47ee970897e5a76fc4c3f5547abe3d0ca340c576e0"}
MIN_LENGTH = 12                                      # users.MIN_PASSWORD_LENGTH: shorter ones are refused already


def entries(path: str) -> set[str]:
    """The kept entries of one source file."""
    kept = set()
    with open(path, encoding="utf-8", errors="replace") as source:
        for line in source:
            word = line.rstrip("\r\n")
            if len(word) >= MIN_LENGTH and word.isprintable() and not word.lower().startswith("$hex["):
                kept.add(word.lower())
    return kept


def build(paths: list[str]) -> bytes:
    for path, wanted in zip(paths, SOURCES.values()):
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        if digest != wanted:
            sys.exit(f"{path}: SHA-256 {digest}, expected {wanted}")
    words = set()
    for path in paths:
        words |= entries(path)
    return gzip.compress(("\n".join(sorted(words)) + "\n").encode("utf-8"), compresslevel=9, mtime=0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("xato")
    parser.add_argument("ncsc")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = build([args.xato, args.ncsc])
    if args.check:
        same = os.path.exists(OUT) and open(OUT, "rb").read() == data
        print(f"{OUT}: {'as built' if same else 'differs'}")
        sys.exit(0 if same else 1)
    with open(OUT, "wb") as out:
        out.write(data)
    print(f"{OUT}: {len(gzip.decompress(data).splitlines())} passwords, {len(data)} bytes")


if __name__ == "__main__":
    main()
