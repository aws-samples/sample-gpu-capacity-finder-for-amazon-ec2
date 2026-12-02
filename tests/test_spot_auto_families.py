"""The automatic Spot score families (families.py): the newest generations of each letter, from a
minimum generation, minus the excluded types; the manual list stays as it was."""
import families
import pytest

# What EC2 offers in the enabled Regions (one size per family is enough for the rule).
OFFERED = [f"{f}.xlarge" for f in (
    "g4dn", "g5", "g5g", "g6", "g6e", "g6f", "g7", "g7e", "gr6", "p3dn", "p4d", "p4de", "p5", "p5e", "p5en",
    "p6-b200", "p6-b300", "p7-rubin", "trn1", "trn1n", "trn2", "trn3")]
AUTO = families.score_setting({"SPOT_SCORE_MODE": "auto"})


def picked(types=OFFERED, setting=AUTO):
    patterns = families.auto_patterns(types, setting)
    return patterns, sorted({families.family_of(t) for t in types if families.scored(t, patterns)})


def test_the_default_rule_picks_the_families_of_the_owner():
    _, chosen = picked()
    assert chosen == ["g6e", "g7", "g7e", "p5", "p5e", "p5en", "p6-b200", "p6-b300", "p7-rubin", "trn2", "trn3"]


def test_older_generations_and_other_names_are_not_picked():
    _, chosen = picked()
    for family in ("g4dn", "g5", "g5g", "g6", "g6f", "gr6", "p3dn", "p4d", "p4de", "trn1", "trn1n"):
        assert family not in chosen


def test_a_new_generation_pushes_the_oldest_of_the_window_out():
    # g8 joins: the newest three of g are 6, 7 and 8, so g6e stays and g8 comes in.
    _, chosen = picked(OFFERED + ["g8.xlarge"])
    assert {"g6e", "g7", "g7e", "g8"} <= set(chosen)
    # g9 joins too: the newest three are 7, 8 and 9, so the whole of generation 6 leaves.
    _, chosen = picked(OFFERED + ["g8.xlarge", "g9.xlarge"])
    assert "g6e" not in chosen and {"g7", "g7e", "g8", "g9"} <= set(chosen)


def test_a_new_p_generation_moves_the_window_without_the_minimum():
    _, chosen = picked(OFFERED + ["p8-x.xlarge"])
    assert "p5" not in chosen and "p6-b200" in chosen and "p7-rubin" in chosen and "p8-x" in chosen


def test_the_minimum_generation_holds_back_the_old_ones():
    only_old = ["g5.xlarge", "g4dn.xlarge", "p4d.24xlarge", "trn1.32xlarge"]
    assert picked(only_old)[1] == []


def test_an_excluded_type_still_counts_for_the_window():
    # Only g6 (excluded) and g7 exist: the window is still 6 and 7, so nothing older sneaks in.
    types = ["g4dn.xlarge", "g5.xlarge", "g6.xlarge", "g7.xlarge"]
    assert picked(types)[1] == ["g7"]


def test_an_excluded_size_is_left_out_of_its_family():
    patterns, _ = picked()
    assert families.scored("trn2.48xlarge", patterns)
    assert not families.scored("trn2.3xlarge", patterns)
    assert not families.scored("g6.xlarge", patterns) and not families.scored("g6f.xlarge", patterns)


def test_a_family_that_an_exclusion_removes_whole_is_not_listed():
    patterns, _ = picked()
    assert "g6.*" not in patterns and "g6f.*" not in patterns
    assert families.names(patterns) == ["g6e", "g7", "g7e", "p5", "p5e", "p5en", "p6-b200", "p6-b300", "p7-rubin",
                                        "trn2", "trn3"]


def test_the_window_size_and_the_minimums_are_settings():
    setting = families.score_setting({"SPOT_SCORE_MODE": "auto", "SPOT_SCORE_GENERATIONS": "1",
                                      "SPOT_SCORE_MIN_GENERATION": "g=5,p=5,trn=2", "SPOT_SCORE_EXCLUDE": ""})
    assert setting["generations"] == 1 and setting["min_generation"] == {"g": 5, "p": 5, "trn": 2}
    assert picked(setting=setting)[1] == ["g7", "g7e", "p7-rubin", "trn3"]


def test_the_exclusions_come_from_the_setting():
    setting = families.score_setting({"SPOT_SCORE_MODE": "auto", "SPOT_SCORE_EXCLUDE": "g7e.*"})
    assert picked(setting=setting)[1] == ["g6", "g6e", "g6f", "g7", "p5", "p5e", "p5en", "p6-b200", "p6-b300",
                                          "p7-rubin", "trn2", "trn3"]


def test_unreadable_values_fall_back_to_the_defaults():
    setting = families.score_setting({"SPOT_SCORE_MODE": "auto", "SPOT_SCORE_GENERATIONS": "x",
                                      "SPOT_SCORE_MIN_GENERATION": "nonsense"})
    assert setting["generations"] == 3 and setting["min_generation"] == {"g": 6, "p": 5, "trn": 2}


def test_without_the_auto_mode_the_manual_list_is_used():
    assert families.score_setting({})["mode"] == "manual"
    manual = families.score_setting({"SPOT_SCORE_FAMILIES": "g5.*,p4d.*"})
    assert manual == {"mode": "manual", "patterns": ["g5.*", "p4d.*"]}
    assert families.current_patterns(manual, {"families": ["p5.*"]}) == ["g5.*", "p4d.*"]


def test_the_auto_mode_reads_the_stored_families():
    assert families.current_patterns(AUTO, {"families": ["p5.*", "!p5e.*"]}) == ["p5.*", "!p5e.*"]
    assert families.current_patterns(AUTO, None) == []
    assert families.current_patterns(AUTO, {"families": []}) == []


def test_the_signature_follows_the_rule_not_the_picked_families():
    a = families.setting_signature(AUTO)
    assert a[0] == "auto" and families.setting_signature(AUTO) == a
    other = families.score_setting({"SPOT_SCORE_MODE": "auto", "SPOT_SCORE_GENERATIONS": "2"})
    assert families.setting_signature(other) != a
    assert families.setting_signature({"mode": "manual", "patterns": ["p5.*", "g7.*", "p5.*"]}) == ["g7.*", "p5.*"]


@pytest.mark.parametrize("itype,expected", [
    ("trn2.48xlarge", ("trn", 2)), ("g6e.xlarge", ("g", 6)), ("p6-b200.48xlarge", ("p", 6)),
    ("g10.xlarge", ("g", 10)), ("gr6.4xlarge", None), ("inf2.xlarge", None), ("g", None), (None, None)])
def test_generation_of_a_type(itype, expected):
    assert families.generation(itype) == expected
