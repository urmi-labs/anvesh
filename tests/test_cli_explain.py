import pytest

from anvesh import __main__ as cli

PROFILE = (
    "roles: [devops, sre, platform, cloud]\nexperience_years: 1\nbased_in: india\n"
    "locations: [india, remote]\nvisa: false\nadvanced:\n  keep: [mlops]\n"
)


def write(tmp_path, text=PROFILE):
    (tmp_path / "profile.yaml").write_text(text, encoding="utf-8")
    return str(tmp_path)


def test_kept_title_exit_0(tmp_path, capsys):
    assert cli.main(["explain", "--config", write(tmp_path), "DevOps Engineer"]) == 0
    out = capsys.readouterr().out
    assert "profile: roles devops, sre, platform, cloud | 1 year experience" in out
    assert "✓ DevOps Engineer" in out
    assert "families: devops ('devops')" in out
    assert "kept: devops role ('devops')" in out


def test_several_titles_any_dropped_exit_1(tmp_path, capsys):
    code = cli.main(["explain", "--config", write(tmp_path), "MLOps Engineer", "Senior SRE", "Accountant"])
    out = capsys.readouterr().out
    assert code == 1
    assert "✓ MLOps Engineer" in out and "kept: your keep word 'mlops'" in out
    assert "✗ Senior SRE" in out and "too senior ('senior' usually means 3+ years)" in out
    assert "✗ Accountant" in out and "families: none" in out


def test_no_profile_says_what_to_do(tmp_path, capsys):
    assert cli.main(["explain", "--config", str(tmp_path), "DevOps Engineer"]) == 2
    assert "Copy config/profile.example.yaml" in capsys.readouterr().err


def test_bad_profile_shows_suggestion(tmp_path, capsys):
    config = write(tmp_path, PROFILE.replace("devops, sre", "devosp, sre"))
    assert cli.main(["explain", "--config", config, "DevOps Engineer"]) == 2
    assert "did you mean devops?" in capsys.readouterr().err


def test_title_required(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["explain", "--config", str(tmp_path)])
