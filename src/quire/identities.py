"""Merge the many names one person commits under.

One person commits under many names: Jon Paul DOE, Jon Paul Doe, j-doe and
jon-paul.doe@acme.com are one person; an.vanberg is Ana Van Berg. Rules catch
most cases, from addresses and spellings; a model judges what is left, under
validation.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field

from quire.model import ModelClient
from quire.prompts.identities import GROUP_IDENTITIES

_SEPARATORS = re.compile(r"[._\-@+]")
_DOMAIN = re.compile(r"@[a-z0-9.\-]+$", re.IGNORECASE)



class IdentityGroup(BaseModel):
    canonical: str
    variants: list[str] = Field(default_factory=list)


class IdentityGroups(BaseModel):
    groups: list[IdentityGroup] = Field(default_factory=list)


_MARKERS = re.compile(r"\s*(\[[^\]]*\]|\((ext|external|extern)\))\s*", re.IGNORECASE)
_ACCOUNT_SUFFIX = re.compile(r"^([a-z0-9][a-z0-9.-]*)_[a-z0-9]+$", re.IGNORECASE)
_NOREPLY = re.compile(r"^\d+\+(.+)@users\.noreply\.github\.com$")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
# addresses shared by machines or tools rather than owned by a person
_JUNK_EMAIL = re.compile(
    r"(^(root|admin|git|noreply|no-reply|you|user|test)@)|(\.local$)|(@example\.(com|org)$)"
    r"|(^[^@]+@[^.@]+$)"
)
MIN_COMPACT = 8
# bump when the rules change, so a sync re-resolves the people of older wikis
IDENTITY_VERSION = 2


def clean(name: str) -> str:
    """The name without markers, in first-last order.

    "Morra, Christian (EXT)" becomes "Christian Morra" and "Eser Bahar
    [External]" becomes "Eser Bahar": markers say where someone worked,
    not who they are.
    """
    cleaned = _MARKERS.sub(" ", name).strip()
    if cleaned.count(",") == 1:
        last, first = (part.strip() for part in cleaned.split(","))
        if last and first:
            cleaned = f"{first} {last}"
    return re.sub(r"\s+", " ", cleaned)


def normalise(name: str) -> str:
    """Lowercase, drop any email domain, turn separators into spaces."""
    without_domain = _DOMAIN.sub("", clean(name))
    spaced = _SEPARATORS.sub(" ", without_domain)
    return re.sub(r"\s+", " ", spaced).strip().lower()


def _handle(name: str) -> str | None:
    """An account name without the suffix enterprise accounts carry.

    GitHub enterprise accounts are named like ``jane-doe_acme``: the
    part after the last underscore is the organisation, not the person.
    """
    if " " in name.strip():
        return None
    match = _ACCOUNT_SUFFIX.match(name.strip())
    return match.group(1) if match else None


def _name_keys(text: str) -> set[str]:
    """Keys under which two spellings of one name meet."""
    keys: set[str] = set()
    spaced = normalise(text)
    if spaced:
        keys.add("n:" + spaced)
        compact = spaced.replace(" ", "")
        if len(compact) >= MIN_COMPACT:
            # "nizarbenhmida" and "Nizar Ben Hmida" differ only by spaces
            keys.add("c:" + compact)
    return keys


def _email_keys(email: str) -> set[str]:
    """Keys from an address: the address itself, and the name it spells.

    ``mohamedaziz.cherif@...`` spells the same name as "Mohamed Aziz Cherif",
    and links it to the "Aziz" who committed with that address. A local part
    made of initials (``i.doe``) is too weak to stand for a full name,
    so only its exact form is kept.
    """
    address = email.strip().lower()
    if not address or _JUNK_EMAIL.search(address):
        return set()
    noreply = _NOREPLY.match(address)
    local = noreply.group(1) if noreply else address.split("@", 1)[0].split("+", 1)[0]
    domain = "github" if noreply else address.split("@", 1)[-1]
    keys = {f"e:{local}@{domain}"}
    local = _handle(local) or local
    tokens = normalise(local).split()
    if len(tokens) >= 2 and all(len(token) >= 2 for token in tokens):
        keys.add("n:" + " ".join(tokens))
    compact = "".join(tokens)
    if len(compact) >= MIN_COMPACT:
        keys.add("c:" + compact)
    return keys


def _keys(name: str, emails: set[str]) -> set[str]:
    keys = _name_keys(name)
    handle = _handle(name)
    if handle:
        keys |= _name_keys(handle)
    for email in emails:
        keys |= _email_keys(email)
    return keys


def _pretty(words: list[str]) -> str:
    """Capitalise lowercase words and mark single letters as initials."""
    shown = []
    for word in words:
        if len(word) == 1 and word.isalpha():
            shown.append(word.upper() + ".")
        elif word.islower():
            shown.append(word[:1].upper() + word[1:])
        else:
            shown.append(word)
    return " ".join(shown)


def _from_handle(text: str) -> list[str]:
    base = _handle(text) or text.split("@", 1)[0]
    return _CAMEL.sub(" ", _SEPARATORS.sub(" ", base)).split()


def display_name(variants: list[str], emails: set[str] | None = None) -> str:
    """The spelling to show for one person, made readable when it is not.

    Preference goes to a name with a space, in normal case ("Jon Paul
    Doe" over "Jon Paul DOE"), without markers. A person known only
    by handles is spelled from their address when it holds a name
    (``a.vance`` gives "A. Vance" for "Ninja404"), else from the handle
    ("Jane_Doe_Smith" gives "Jane Doe Smith").
    """

    def score(name: str) -> tuple[int, int, int, int]:
        cleaned = clean(name)
        words = cleaned.split()
        return (
            int(len(words) >= 2 and "@" not in cleaned),
            int(not any(word.isupper() and len(word) > 2 for word in words)),
            int(any(word[:1].isupper() for word in words)),
            len(cleaned),
        )

    best = clean(max(variants, key=score))
    if " " in best and "@" not in best:
        return _pretty(best.split())

    for email in sorted(emails or ()):
        if _JUNK_EMAIL.search(email):
            continue
        noreply = _NOREPLY.match(email)
        words = _from_handle(noreply.group(1) if noreply else email.split("+", 1)[0])
        if len(words) >= 2 and not any(any(c.isdigit() for c in w) for w in words):
            return _pretty([w.lower() for w in words])

    return _pretty(_from_handle(best)) or best


def cluster_identities(
    names: list[str], emails: dict[str, set[str]] | None = None
) -> dict[str, str]:
    """Deterministic merge: names that share an address or a spelling are one person.

    Union-find over keys: two names land in one group when any key is shared,
    through any chain. Emails and spellings are facts, so this step needs no
    model, and it settles nearly every case the model used to see.
    """
    emails = emails or {}
    parent = {name: name for name in names}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    owner: dict[str, str] = {}
    for name in names:
        for key in _keys(name, emails.get(name, set())):
            if key in owner:
                parent[find(name)] = find(owner[key])
            else:
                owner[key] = name

    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(find(name), []).append(name)

    mapping: dict[str, str] = {}
    for variants in groups.values():
        addresses = {email for variant in variants for email in emails.get(variant, set())}
        canonical = display_name(variants, addresses)
        for variant in variants:
            mapping[variant] = canonical
    return mapping


def is_plausible_merge(variant: str, canonical: str) -> bool:
    """Do two names plausibly belong to the same person?

    Needed because a model will cheerfully answer that eleven unrelated
    committers are one person, and a partition check cannot tell: collapsing
    everyone into one name is a valid partition.

    Only the last token is compared, because first names are shared far too
    widely to be evidence. Jon Paul Doe and Jon Mark Ruiz agree on "jon"
    and are different people; an.vanberg and Ana Van Berg
    agree on nothing but the surname, and are not.

    Containment covers run together usernames: "vanberg" holds "berg",
    "jmarkruiz" holds "ruiz".
    """
    left = normalise(variant).split()
    right = normalise(canonical).split()
    if not left or not right:
        return False

    last_left, last_right = left[-1], right[-1]
    if last_left == last_right:
        return True
    if len(last_right) >= 4 and last_right in last_left:
        return True
    return len(last_left) >= 4 and last_left in last_right


def _accept(groups: IdentityGroups, candidates: set[str]) -> dict[str, str]:
    """Keep the groups that survive checking; everyone else stands alone.

    Rejecting the whole answer over one bad group throws away correct merges
    with it, so each group is judged on its own. Names in a rejected group,
    and names the model forgot, remain their own person: failing to merge is
    a much smaller error than merging two different people.
    """
    mapping: dict[str, str] = {name: name for name in candidates}
    claimed: set[str] = set()

    for group in groups.groups:
        members = set(group.variants) | {group.canonical}
        if not members <= candidates or members & claimed:
            continue
        if any(not is_plausible_merge(member, group.canonical) for member in members):
            continue
        claimed |= members
        for member in members:
            mapping[member] = group.canonical

    return mapping


def load_overrides(path: Path) -> dict[str, str]:
    """Read a hand written identities file: variant name to canonical name.

    The format is TOML, which Python reads without a dependency::

        [people]
        "Ana Van Berg" = ["an.vanberg", "avanberg"]

    A person writes this once, and from then on those merges are facts, not
    guesses. Nothing in it is checked for plausibility, because a human said so.
    """
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for canonical, variants in data.get("people", {}).items():
        mapping[canonical] = canonical
        for variant in variants:
            mapping[str(variant)] = canonical
    return mapping


def resolve_identities(
    names: list[str],
    client: ModelClient | None = None,
    overrides: dict[str, str] | None = None,
    emails: dict[str, set[str]] | None = None,
) -> dict[str, str]:
    """Map every raw committer name to one canonical name.

    Hand written overrides win. Normalisation runs next because it is free and
    always right. The model then sees a shorter, cleaner list, which makes a
    wrong merge less likely, and never sees a name a human already settled.
    """
    overrides = overrides or {}
    fixed = {name: overrides[name] for name in names if name in overrides}
    rest = [name for name in names if name not in fixed]
    if not rest:
        return fixed
    return {**fixed, **_resolve(rest, client, emails or {})}


def merge_candidates(canonicals: list[str]) -> list[str]:
    """The people the model may usefully look at: those sharing a last name.

    A merge the model proposes is kept only when the last names agree (see
    is_plausible_merge), so a name with no such partner can never be merged
    and sending it only lengthens the prompt. On 141 real spellings the
    deterministic step left 114 people, of whom a handful need judgment.
    """
    picked: set[str] = set()
    for i, left in enumerate(canonicals):
        for right in canonicals[i + 1 :]:
            if is_plausible_merge(left, right):
                picked |= {left, right}
    return sorted(picked)


def _resolve(
    names: list[str], client: ModelClient | None, emails: dict[str, set[str]]
) -> dict[str, str]:
    deterministic = cluster_identities(names, emails)
    candidates = merge_candidates(sorted(set(deterministic.values())))
    if client is None or len(candidates) < 2:
        return deterministic

    listing = "\n".join(f"- {name}" for name in candidates)
    try:
        answer = client.complete(GROUP_IDENTITIES.format(names=listing), schema=IdentityGroups)
    except (ValueError, RuntimeError):
        # a cut or malformed reply costs the hard merges, never the build
        return deterministic
    if not isinstance(answer, IdentityGroups):
        return deterministic

    merged = _accept(answer, set(candidates))
    joined = {raw: merged.get(canonical, canonical) for raw, canonical in deterministic.items()}

    # the model names a group; the spelling shown is chosen from the real
    # spellings and addresses, not from what the model typed
    groups: dict[str, list[str]] = {}
    for raw, person in joined.items():
        groups.setdefault(person, []).append(raw)
    final: dict[str, str] = {}
    for variants in groups.values():
        addresses = {email for variant in variants for email in emails.get(variant, set())}
        shown = display_name(variants, addresses)
        for variant in variants:
            final[variant] = shown
    return final
