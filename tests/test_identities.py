from pathlib import Path

from quire.identities import (
    cluster_identities,
    is_plausible_merge,
    load_overrides,
    normalise,
    resolve_identities,
)
from quire.model import FakeClient


def test_normalise_strips_case_punctuation_and_domain() -> None:
    assert normalise("Jon Paul DOE") == "jon paul doe"
    assert normalise("jon-paul.doe@acme.com") == "jon paul doe"


def test_cluster_merges_spelling_variants() -> None:
    names = [
        "Jon Paul DOE",
        "Jon Paul Doe",
        "jon-paul.doe@initech.com",
        "Sam Carter",
    ]
    mapping = cluster_identities(names)
    assert len({mapping[n] for n in names[:3]}) == 1
    assert mapping["Sam Carter"] != mapping["Jon Paul DOE"]


def test_model_merges_an_abbreviation() -> None:
    answer = (
        '{"groups": ['
        '{"canonical": "Ana Van Berg", "variants": ["An Vanberg"]},'
        '{"canonical": "Sam Carter", "variants": []}]}'
    )
    mapping = resolve_identities(
        ["Ana Van Berg", "an.vanberg", "Sam Carter"], FakeClient([answer])
    )
    assert mapping["an.vanberg"] == "Ana Van Berg"
    assert mapping["Sam Carter"] == "Sam Carter"


def test_a_forgotten_name_stays_its_own_person() -> None:
    answer = '{"groups": [{"canonical": "Ana Van Berg", "variants": ["An Vanberg"]}]}'
    mapping = resolve_identities(
        ["Ana Van Berg", "an.vanberg", "Sam Carter"], FakeClient([answer])
    )
    assert mapping["an.vanberg"] == "Ana Van Berg"
    assert mapping["Sam Carter"] == "Sam Carter"


def test_an_invented_name_voids_that_group_only() -> None:
    answer = (
        '{"groups": ['
        '{"canonical": "Ana Van Berg", "variants": ["An Vanberg", "Ghost Person"]},'
        '{"canonical": "Sam Carter", "variants": []}]}'
    )
    mapping = resolve_identities(
        ["Ana Van Berg", "an.vanberg", "Sam Carter"], FakeClient([answer])
    )
    # still its own person, shown in a readable spelling
    assert mapping["an.vanberg"] == "An Vanberg"


def test_no_client_falls_back_to_deterministic_only() -> None:
    mapping = resolve_identities(["Jon Paul DOE", "Jon Paul Doe"], None)
    assert len(set(mapping.values())) == 1


def test_plausible_merges_are_allowed() -> None:
    assert is_plausible_merge("an.vanberg", "Ana Van Berg")
    assert is_plausible_merge("JMarkRuiz", "Jon Mark Ruiz")
    assert is_plausible_merge("Jon Paul DOE", "Jon Paul Doe")
    assert is_plausible_merge("sam.carter@acme.com", "Sam Carter")


def test_unrelated_names_are_never_merged() -> None:
    assert not is_plausible_merge("Sam Carter", "Jon Mark Ruiz")
    assert not is_plausible_merge("Ana Van Berg", "Lee Stone")


def test_a_shared_first_name_is_not_enough() -> None:
    assert not is_plausible_merge("Jon Paul Doe", "Jon Mark Ruiz")
    assert not is_plausible_merge("Jon Paul DOE", "Jon Mark Ruiz")


def test_a_group_of_unrelated_people_is_rejected() -> None:
    answer = (
        '{"groups": [{"canonical": "Jon Mark Ruiz",'
        ' "variants": ["Sam Carter", "Ana Van Berg"]}]}'
    )
    names = ["Jon Mark Ruiz", "Sam Carter", "Ana Van Berg"]
    mapping = resolve_identities(names, FakeClient([answer]))
    assert mapping["Sam Carter"] == "Sam Carter"
    assert mapping["Ana Van Berg"] == "Ana Van Berg"


def test_one_bad_group_does_not_void_a_good_one() -> None:
    answer = (
        '{"groups": ['
        '{"canonical": "Ana Van Berg", "variants": ["An Vanberg"]},'
        '{"canonical": "Sam Carter", "variants": ["Jon Mark Ruiz"]}]}'
    )
    names = ["Ana Van Berg", "an.vanberg", "Sam Carter", "Jon Mark Ruiz"]
    mapping = resolve_identities(names, FakeClient([answer]))
    assert mapping["an.vanberg"] == "Ana Van Berg"
    assert mapping["Jon Mark Ruiz"] == "Jon Mark Ruiz"


def test_overrides_win_and_are_never_sent_to_the_model(tmp_path: Path) -> None:
    file = tmp_path / "identities.toml"
    file.write_text('[people]\n"Ana Van Berg" = ["an.vanberg", "avb"]\n')
    overrides = load_overrides(file)

    client = FakeClient([])  # any model call would fail: no response is queued
    mapping = resolve_identities(["Ana Van Berg", "an.vanberg", "avb"], client, overrides)
    assert set(mapping.values()) == {"Ana Van Berg"}
    assert client.prompts == []


# The cases below are the kinds found in 141 real committer spellings across
# four repositories, with the names changed.


def test_the_same_address_is_the_same_person() -> None:
    names = ["J.Doe", "Jane Doe"]
    emails = {"J.Doe": {"j.doe@corp.com"}, "Jane Doe": {"j.doe@corp.com"}}
    assert set(cluster_identities(names, emails).values()) == {"Jane Doe"}


def test_an_enterprise_account_suffix_is_dropped() -> None:
    names = ["Jane Doe", "jane-doe_corp", "Jane.Doe_corp"]
    assert set(cluster_identities(names).values()) == {"Jane Doe"}


def test_spaces_do_not_separate_a_handle_from_a_name() -> None:
    assert set(cluster_identities(["janedoesmith", "Jane Doe Smith"]).values()) == {
        "Jane Doe Smith"
    }


def test_an_address_can_name_a_short_alias() -> None:
    # "Ziz" committed as janeziz.doe@..., which spells the full name
    names = ["Ziz", "Jane Ziz Doe"]
    emails = {
        "Ziz": {"janeziz.doe@uni.edu"},
        "Jane Ziz Doe": {"1234+zizdoe@users.noreply.github.com"},
    }
    assert set(cluster_identities(names, emails).values()) == {"Jane Ziz Doe"}


def test_markers_and_last_first_order_are_cleaned() -> None:
    names = ["Doe, Jane (EXT)", "Jane Doe", "Jane Doe [External]"]
    assert set(cluster_identities(names).values()) == {"Jane Doe"}


def test_a_shared_initial_does_not_merge_two_people() -> None:
    names = ["Ivy Alpha", "Ivy Beta"]
    emails = {"Ivy Alpha": {"i.alpha@corp.com"}, "Ivy Beta": {"i.beta@corp.com"}}
    assert len(set(cluster_identities(names, emails).values())) == 2


def test_display_names_are_readable() -> None:
    from quire.identities import display_name

    assert display_name(["Jane Doe SMITH", "Jane Doe Smith"]) == "Jane Doe Smith"
    assert display_name(["jane doe"]) == "Jane Doe"
    assert display_name(["Jane_Doe_Smith"]) == "Jane Doe Smith"
    assert display_name(["JaneDoeSmith"]) == "Jane Doe Smith"
    assert display_name(["Ninja404", "ninjaninja"], {"j.doe@corp.com"}) == "J. Doe"


def test_shared_or_machine_addresses_are_not_evidence() -> None:
    names = ["Jane Doe", "Bob Roe"]
    emails = {"Jane Doe": {"git@stash"}, "Bob Roe": {"git@stash"}}
    assert len(set(cluster_identities(names, emails).values())) == 2


def test_the_model_is_not_asked_when_no_last_names_could_match() -> None:
    client = FakeClient([])  # any call would fail: nothing is queued
    mapping = resolve_identities(["Jane Doe", "Bob Roe", "Ann Poe"], client)
    assert len(set(mapping.values())) == 3
    assert client.prompts == []


def test_a_broken_model_reply_falls_back_to_the_rules() -> None:
    client = FakeClient(['{"groups": [{"canonical": "J'])  # cut mid-reply
    mapping = resolve_identities(["S. Doe", "Sam Doe"], client)
    assert mapping["S. Doe"] == "S. Doe"
    assert mapping["Sam Doe"] == "Sam Doe"
