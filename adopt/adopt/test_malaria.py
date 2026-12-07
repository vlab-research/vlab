import logging
from unittest.mock import Mock, patch

from facebook_business.adobjects.customaudience import CustomAudience

from .facebook.state import StateNameError
from .facebook.update import Instruction, InstructionError
from .malaria import add_audience_targeting, run_instructions
from .study_conf import StratumConf


def _make_audience(name, id_):
    a = CustomAudience()
    a["name"] = name
    a["id"] = id_
    return a


class MockState:
    def __init__(self, audiences):
        self._audiences = {a["name"]: a for a in audiences}

    def get_audience(self, name):
        if name not in self._audiences:
            raise StateNameError(f"Audience not found with name: {name}")
        return self._audiences[name]


def _make_stratum(facebook_targeting, audiences=None, excluded_audiences=None):
    return StratumConf(
        id="test-stratum",
        quota=1.0,
        creatives=[],
        audiences=audiences or [],
        excluded_audiences=excluded_audiences or [],
        facebook_targeting=facebook_targeting,
        metadata={},
    )


def test_add_audience_targeting_merges_static_excluded_with_dynamic():
    """Static excluded_custom_audiences from facebook_targeting must be preserved
    when dynamic excluded_audiences are resolved and added."""
    static_hpv = {"id": "111", "name": "HPV respondents"}
    state = MockState([_make_audience("Test Respondents", "222")])
    stratum = _make_stratum(
        facebook_targeting={"excluded_custom_audiences": [static_hpv]},
        excluded_audiences=["Test Respondents"],
    )

    targeting = add_audience_targeting(state, stratum)

    assert targeting["excluded_custom_audiences"] == [
        static_hpv,
        {"id": "222"},
    ]


def test_add_audience_targeting_keeps_static_excluded_when_dynamic_not_found():
    """Static exclusions are preserved even when the dynamic audience doesn't
    exist in Facebook yet (not created by update_audience job)."""
    static_hpv = {"id": "111", "name": "HPV respondents"}
    state = MockState([])  # dynamic audience not in Facebook yet
    stratum = _make_stratum(
        facebook_targeting={"excluded_custom_audiences": [static_hpv]},
        excluded_audiences=["Test Respondents"],
    )

    targeting = add_audience_targeting(state, stratum)

    assert targeting["excluded_custom_audiences"] == [static_hpv]


def test_add_audience_targeting_with_no_static_excluded():
    """Works correctly when facebook_targeting has no existing excluded audiences."""
    state = MockState([_make_audience("Test Respondents", "222")])
    stratum = _make_stratum(
        facebook_targeting={},
        excluded_audiences=["Test Respondents"],
    )

    targeting = add_audience_targeting(state, stratum)

    assert targeting["excluded_custom_audiences"] == [{"id": "222"}]


def test_run_instructions_continues_past_a_failing_one(caplog):
    """One wedged audience (or ad) must not cost the run its other instructions.

    The ads and audience crons share this code path. A single instruction that
    keeps failing must not stop the remaining ones from running, so the damage
    is limited to the audience (or ad) it belongs to; the next run recomputes
    everything anyway.
    """
    caplog.set_level(logging.ERROR)
    instructions = [
        Instruction(node="custom_audience", action="update", params={}, id="1"),
        Instruction(node="custom_audience", action="update", params={}, id="2"),
        Instruction(node="ad", action="update", params={}, id="3"),
    ]

    with patch("adopt.malaria.GraphUpdater") as updater:
        updater.return_value.execute.side_effect = [
            InstructionError("Meta says no"),
            {"success": True},
            {"success": True},
        ]
        run_instructions(instructions, Mock(), "unused")

    assert updater.return_value.execute.call_count == 3


def test_run_instructions_logs_the_traceback_for_a_failure(caplog):
    """The failure lands in Loki with its stack trace and enough context to
    name the audience (or ad) it belongs to."""
    caplog.set_level(logging.ERROR)
    instructions = [
        Instruction(node="custom_audience", action="update", params={"name": "x"}, id="1"),
        Instruction(node="custom_audience", action="update", params={}, id="2"),
    ]

    with patch("adopt.malaria.GraphUpdater") as updater:
        updater.return_value.execute.side_effect = [InstructionError("boom"), {}]
        run_instructions(instructions, Mock(), "unused")

    [failure] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert failure.exc_info is not None
    assert "id=1" in failure.getMessage()


def test_run_instructions_returns_the_failed_ones():
    """The audience cron reports failures in study_run_events; the return
    value is how it learns which instructions failed without re-running
    them or scraping logs."""
    instructions = [
        Instruction(node="custom_audience", action="add_users", params={}, id="1"),
        Instruction(node="ad", action="update", params={}, id="2"),
        Instruction(node="custom_audience", action="add_users", params={}, id="3"),
    ]

    with patch("adopt.malaria.GraphUpdater") as updater:
        updater.return_value.execute.side_effect = [
            InstructionError("Meta says no"),
            {},
            InstructionError("Meta says no again"),
        ]
        failed = run_instructions(instructions, Mock(), "unused")

    assert failed == [instructions[0], instructions[2]]


def test_run_instructions_returns_an_empty_list_when_all_succeed():
    instructions = [
        Instruction(node="custom_audience", action="add_users", params={}, id="1"),
    ]

    with patch("adopt.malaria.GraphUpdater") as updater:
        updater.return_value.execute.side_effect = [{"success": True}]
        assert run_instructions(instructions, Mock(), "unused") == []


def test_a_missing_dynamic_audience_is_logged_as_a_warning(caplog):
    """Dropping an excluded audience silently un-excludes everyone in it;
    the drop itself must not also be silent."""
    caplog.set_level(logging.WARNING)
    state = MockState([])  # nothing exists on Facebook yet
    stratum = _make_stratum(
        facebook_targeting={},
        audiences=["Missing included"],
        excluded_audiences=["Missing excluded"],
    )

    add_audience_targeting(state, stratum)

    dropped = [
        r.getMessage()
        for r in caplog.records
        if r.levelname == "WARNING" and "Could not find audience" in r.getMessage()
    ]
    assert len(dropped) == 2
    assert any("Missing included" in m for m in dropped)
    assert any("Missing excluded" in m for m in dropped)

