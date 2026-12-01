"""Gate tests for `mta run`: it works on throwaway copies and never changes the original."""
import os
import signal
import subprocess
import sys
import time

import pytest

from conftest import CHECK, ROOT, STRONG, WEAK, audit, copies, ids, state, suite_args
from mta.cli import main

PYTEST = f"{sys.executable} -m pytest -q -p no:cacheprovider examples/shop/pytest_suite"
PYTEST_CATCHES = {
    "F03-average_line_qty-1", "F04-average_line_qty-1", "F04-order_total_with_tax-1",
    "F05-average_line_qty-1", "F05-order_total_with_tax-1", "F11-check_quantity-1",
    "F12-check_quantity-1",
}


def command_run(tmp_path, command, *more):
    return ["run", "--out", str(tmp_path), "--proof", STRONG, "--command", command, *more]


def script(tmp_path, body):
    """A test command written in Python, connected to whatever database it is given."""
    path = tmp_path / "command.py"
    path.write_text("from mta.config import load_env\nfrom mta.db import connect\n"
                    "e = connect('postgres', load_env())\n" + body)
    return f"{sys.executable} {path}"


def test_gates_command_suite_leaves_the_original_untouched(shop, tmp_path):
    before = state()
    _, _, found = audit(tmp_path, "--proof", STRONG, "--command", PYTEST)
    assert ids(found, "caught") == PYTEST_CATCHES
    assert state() == before and copies() == []


def test_gates_case_suite_leaves_the_original_untouched(shop, tmp_path):
    before = state()
    audit(tmp_path, *suite_args(WEAK))
    assert state() == before and copies() == []


@pytest.mark.parametrize("command, message", [
    ("exit 3", "must pass twice"),
    # passes once, then always fails
    ("test ! -e {tmp}/once && touch {tmp}/once", "must pass twice"),
    # passes twice, notices the hidden schema, then always fails
    ("echo x >> {tmp}/n; test $(wc -l < {tmp}/n) -le 2", "cannot be trusted"),
    # passes whatever it is given
    ("true", "not testing the copy"),
    # tests the original database, not the copy
    ("env -u MTA_DATABASE -u PGDATABASE " + CHECK, "not testing the copy"),
    ("sleep 5", "stopped after 1 seconds"),
])
def test_gates_untrustworthy_commands_stop_the_run(command, message, shop, tmp_path, capsys):
    before = state()
    assert main(command_run(tmp_path, command.format(tmp=tmp_path), "--timeout",
                            "1" if command.startswith("sleep") else "60")) == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / "audit.json").exists()
    assert state() == before and copies() == []


def test_gates_command_that_deploys_a_routine_is_stopped(shop, tmp_path, capsys):
    # Reinstalls one routine from its file, then tests: the planted bug is overwritten.
    deploy = script(tmp_path, (
        "from pathlib import Path\n"
        "assert e.scalar(\"SELECT to_regnamespace('mta') IS NOT NULL\")\n"
        "for f in Path('examples/shop/postgres/routines').glob('*.sql'):\n"
        "    e.execute(f.read_text())\n"
        "e.commit()\n"))
    assert main(command_run(tmp_path, f"{deploy} && {CHECK}")) == 2
    assert "replaced mta." in capsys.readouterr().err


def test_gates_tests_that_change_data_see_a_fresh_copy_each_time(shop, tmp_path):
    stateful = script(tmp_path, (
        "e.execute('INSERT INTO audit_log (order_id, logged_at) VALUES (1, localtimestamp)')\n"
        "e.commit()\n"
        "assert e.scalar('SELECT count(*) FROM audit_log') == 1\n"))
    before = state()
    code, summary, found = audit(tmp_path, "--proof", STRONG, "--command", stateful)
    assert ids(found, "missed") == set(found)
    assert state() == before
    assert code == 2 and any("Nothing was caught" in w for w in summary["warnings"])


def test_gates_command_that_ends_every_session_on_its_database(shop, tmp_path):
    killer = script(tmp_path, (
        "e.rows('SELECT pg_terminate_backend(pid) FROM pg_stat_activity '\n"
        "       'WHERE pid <> pg_backend_pid() AND datname = current_database()')\n"))
    _, _, found = audit(tmp_path, "--proof", STRONG, "--command", f"{killer} && {CHECK}")
    assert ids(found, "caught") == set(found)
    assert copies() == []


def test_gates_hanging_command_counts_as_caught(shop, tmp_path):
    # Hangs only while it can see something wrong.
    command = f"{CHECK} || sleep 30"
    _, _, found = audit(tmp_path, "--proof", STRONG, "--command", command, "--timeout", "3")
    assert ids(found, "caught") == set(found)


@pytest.mark.parametrize("command", [
    "printf '\\377'; " + CHECK,          # output that is not UTF-8
    "sleep 30 & " + CHECK,                 # leaves a child holding the output open
])
def test_gates_awkward_commands_still_run(command, shop, tmp_path):
    started = time.monotonic()
    _, _, found = audit(tmp_path, "--proof", STRONG, "--command", command, "--timeout", "20")
    assert ids(found, "caught") == set(found)
    assert time.monotonic() - started < 120


def start_hanging_run(tmp_path):
    """A run that is waiting inside the test command while a bug is planted."""
    marker, count = tmp_path / "pid", tmp_path / "count"
    # Runs 1 and 2 are the baseline, 3 hides the schema, 4 has the first planted bug.
    command = (f"echo x >> {count}; if [ $(wc -l < {count}) -ge 4 ]; then echo $$ > {marker}; "
               f"sleep 60; fi; {CHECK}")
    process = subprocess.Popen(
        [sys.executable, "-m", "mta", *command_run(tmp_path, command)], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 60
    while not (marker.exists() and marker.read_text().strip()):
        assert process.poll() is None, process.stdout.read()
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return process, int(marker.read_text())


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT])
def test_gates_stopped_run_drops_its_copies(number, shop, tmp_path):
    before = state()
    process, _ = start_hanging_run(tmp_path)
    assert len(copies()) == 2 and state() == before
    os.kill(process.pid, number)
    process.communicate(timeout=60)
    assert process.returncode != 0
    assert state() == before and copies() == []


def test_gates_killed_run_harms_nothing_and_is_cleared_up(shop, tmp_path):
    before = state()
    process, command_group = start_hanging_run(tmp_path)
    process.kill()
    os.killpg(command_group, signal.SIGKILL)  # a killed mta cannot stop its command
    process.communicate(timeout=60)
    left = copies()
    assert len(left) == 2 and state() == before
    audit(tmp_path / "next", *suite_args(WEAK))
    assert copies() == []


def test_gates_second_run_at_the_same_time_is_independent(shop, tmp_path):
    before = state()
    first, group = start_hanging_run(tmp_path)
    held = copies()
    _, summary, _ = audit(tmp_path / "second", *suite_args(WEAK))
    assert (summary["caught"], summary["missed"]) == (6, 19)
    assert copies() == held  # the second run left the first one's copies alone
    os.kill(first.pid, signal.SIGTERM)
    first.communicate(timeout=60)
    assert state() == before and copies() == []


def test_gates_open_session_on_the_source_gives_a_clear_error(shop, tmp_path, capsys):
    from mta.config import load_env
    from mta.db import connect
    other = connect("postgres", load_env())
    try:
        assert main(["run", "--out", str(tmp_path), *suite_args(WEAK)]) == 2
    finally:
        other.close()
    assert "Close every other session" in capsys.readouterr().err
    assert copies() == []


@pytest.mark.parametrize("command", [
    "sleep 47 & echo $! >> {pids}; " + CHECK,       # left behind by a command that passed
    "sleep 47 & echo $! >> {pids}; wait",           # still running at the time limit
])
def test_gates_nothing_the_command_started_survives_it(command, shop, tmp_path):
    pids = tmp_path / "pids"
    main(command_run(tmp_path, command.format(pids=pids), "--timeout", "3"))
    started = [int(line) for line in pids.read_text().split()]
    assert started
    time.sleep(0.5)  # let the system reap them
    for pid in started:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_gates_tests_that_deploy_and_roll_back_do_not_report_a_clean_result(shop, tmp_path,
                                                                           capsys):
    rolled_back = script(tmp_path, (
        "from pathlib import Path\n"
        "assert e.scalar(\"SELECT to_regnamespace('mta') IS NOT NULL\")\n"
        "for f in Path('examples/shop/postgres/routines').glob('*.sql'):\n"
        "    e.execute(f.read_text())\n"
        "assert e.scalar('SELECT check_quantity(0)') == 'rejected'\n"
        "e.rollback()\n"))
    assert main(command_run(tmp_path, rolled_back)) == 2
    assert "Nothing was caught" in capsys.readouterr().out
