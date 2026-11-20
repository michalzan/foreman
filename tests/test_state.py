import json
import os

import pytest

from state import State


def test_state_round_trip_and_missing_file(repo):
    st = State(repo)
    assert st.read() == {}
    st.write({"a": 1})
    assert st.read() == {"a": 1}


def test_corrupt_state_reads_as_empty(repo):
    st = State(repo)
    st.write({"a": 1})
    (st.dir / "state.json").write_text("{not json")
    assert st.read() == {}


def test_run_lifecycle_and_binding(repo):
    st = State(repo)
    assert st.run() is None
    st.start_run([("PLAN.md", ["W8", "W9"])], "abc")
    assert st.run() == {"plans": [{"file": "PLAN.md", "units": ["W8", "W9"]}], "units": ["W8", "W9"],
                        "start_head": "abc", "session_id": "", "plain": False, "plan_digests": {"PLAN.md": ""}}
    st.bind_run("s1")
    st.bind_run("s2")  # already bound: no change
    assert st.run()["session_id"] == "s1"
    st.end_run()
    assert st.run() is None


def test_log_appends_json_lines(repo):
    st = State(repo)
    st.log(step="check", ok=True)
    st.log(step="stop", action="allow")
    lines = [json.loads(x) for x in (st.dir / "gate.log").read_text().splitlines()]
    assert [x["step"] for x in lines] == ["check", "stop"]
    assert "ts" in lines[0]


def test_a_chain_keeps_its_plans_in_order(repo):
    st = State(repo)
    (repo / "A.md").write_text("a")
    st.start_run([("A.md", ["a1", "a2"]), ("B.md", ["b1"])], "abc")
    run = st.run()
    assert State.plan_files(run) == ["A.md", "B.md"]
    assert run["units"] == ["a1", "a2", "b1"]
    assert run["plan_digests"]["A.md"] == st.plan_digest("A.md") != ""


def test_a_run_from_before_chains_still_reads(repo):
    assert State.plan_files({"plan_file": "PLAN.md", "units": ["W8"]}) == ["PLAN.md"]


# The gates write here even when the declaration is not approved (a run held after it changed), so a
# repository must not be able to point these writes elsewhere with a symlink (security review, 2026-10-27).

import pytest


def test_a_symlinked_state_directory_is_refused(repo, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".foreman").symlink_to(elsewhere)
    st = State(repo)
    with pytest.raises(OSError):
        st.write({"a": 1})
    with pytest.raises(OSError):
        st.log(step="x")
    assert list(elsewhere.iterdir()) == []


def test_symlinked_files_inside_are_not_followed(repo, tmp_path):
    target = tmp_path / "victim.txt"
    target.write_text("keep\n")
    st = State(repo)
    st.dir.mkdir()
    (st.dir / "gate.log").symlink_to(target)
    (st.dir / "state.json.tmp").symlink_to(target)
    with pytest.raises(OSError):
        st.log(step="x")
    st.write({"a": 1})
    assert target.read_text() == "keep\n"
    assert st.read() == {"a": 1}


def test_start_and_end_of_a_run_are_logged_without_content(repo):
    st = State(repo)
    st.start_run([("PLAN.md", ["W8", "W9"])], "abc")
    st.end_run("stopped")
    rows = [json.loads(x) for x in (st.dir / "gate.log").read_text().splitlines()]
    assert {"step": "run", "action": "start", "units": 2, "head": "abc"}.items() <= rows[0].items()
    assert {"step": "run", "action": "end", "how": "stopped"}.items() <= rows[1].items()
    assert "PLAN.md" not in (st.dir / "gate.log").read_text() and "W8" not in (st.dir / "gate.log").read_text()




def test_pause_and_resume_round_trip(repo):
    st = State(repo)
    st.pause_run("blocked", "x")  # no run: nothing happens
    assert st.run() is None
    st.start_run([("PLAN.md", ["W8"])], "abc")
    assert "paused" not in st.run()  # a run.json without paused reads as not paused
    st.pause_run("decision", "Decision needed: A or B?")
    assert st.run()["paused"] == "decision" and st.run()["last_handback"] == "Decision needed: A or B?"
    st.resume_run()
    assert "paused" not in st.run() and st.run()["last_handback"] == "Decision needed: A or B?"
    lines = [json.loads(x) for x in (st.dir / "gate.log").read_text().splitlines()]
    assert [(x["step"], x["action"]) for x in lines[-2:]] == [("run", "pause"), ("run", "resume")]
    assert lines[-2]["opening"] == "decision"


def test_last_handback_is_cut_to_500_characters(repo):
    st = State(repo)
    st.start_run([("PLAN.md", ["W8"])], "abc")
    st.pause_run("blocked", "x" * 900)
    assert len(st.run()["last_handback"]) == 500


@pytest.mark.parametrize("has_nofollow", [True, False])
def test_a_symlinked_log_is_refused_with_or_without_o_nofollow(tmp_path, monkeypatch, has_nofollow):
    """Windows has no O_NOFOLLOW; the gates must still not append through a planted symlink (0.6.1 review)."""
    import state
    if not has_nofollow:
        monkeypatch.delattr(state.os, "O_NOFOLLOW")
    target = tmp_path / "elsewhere.txt"
    target.write_text("")
    (tmp_path / ".foreman").mkdir()
    (tmp_path / ".foreman" / "gate.log").symlink_to(target)
    with pytest.raises(OSError):
        state.open_nofollow(tmp_path / ".foreman" / "gate.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    assert target.read_text() == ""
