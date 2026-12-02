from anvesh.__main__ import main


def write_sources(tmp_path):
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  - name: one\n    adapter: rss\n    url: https://good.com/feed\n"
    )


def test_unknown_only_name_exits_2(tmp_path, capsys):
    write_sources(tmp_path)
    assert main(["check-sources", "--config", str(tmp_path), "--only", "one,nope"]) == 2
    assert "no source named nope" in capsys.readouterr().err


def test_bad_window_exits_2(tmp_path, capsys):
    write_sources(tmp_path)
    assert main(["check-sources", "--config", str(tmp_path), "--window", "week"]) == 2
    assert "--window must look like" in capsys.readouterr().err
