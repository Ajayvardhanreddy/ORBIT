import pytest

import orbit
from orbit.cli import doctor, main


def test_version(capsys):
    assert main.main(["version"]) == 0
    assert capsys.readouterr().out.strip() == f"orbit {orbit.__version__}"


def test_no_command_prints_help(capsys):
    assert main.main([]) == 0
    out = capsys.readouterr().out
    assert "doctor" in out and "why" in out and "approve" in out


def test_help_exits_cleanly():
    with pytest.raises(SystemExit) as stop:
        main.main(["--help"])
    assert stop.value.code == 0


@pytest.mark.parametrize("command", sorted(main.PLANNED))
def test_planned_commands_say_which_day_they_arrive(command, capsys):
    assert main.main([command, "job", "1234"]) == 2
    day, _ = main.PLANNED[command]
    assert f"Day {day}" in capsys.readouterr().err


def test_doctor_reports_every_check_without_raising(capsys):
    code = main.main(["doctor"])
    out = capsys.readouterr().out
    assert code in (0, 1)
    assert "python" in out
    assert "approval signature round trip" in out
    for tool in doctor.OPTIONAL_TOOLS:
        assert tool in out


def test_doctor_fails_only_on_required_checks(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor,
        "run_checks",
        lambda: [
            doctor.Check("python", True, True, "3.12.0"),
            doctor.Check("terraform", False, False, "not found"),
        ],
    )
    assert doctor.main() == 0
    monkeypatch.setattr(doctor, "run_checks", lambda: [doctor.Check("python", True, False, "3.9.0")])
    assert doctor.main() == 1
    assert "1 required check(s) failed" in capsys.readouterr().out


def test_signature_round_trip_passes_when_ssh_keygen_exists():
    check = doctor.check_signature_round_trip()
    assert check.required
    if check.ok:
        assert "ED25519" in check.detail
    else:
        assert "ssh-keygen" in check.detail
