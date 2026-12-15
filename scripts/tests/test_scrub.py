"""Release scan fixtures use synthetic inputs and write no release files."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scrub


def test_realistic_leaks_are_caught_without_echoing_content(tmp_path):
    sample = "\n".join((
        "path = /" + "Users" + "/fixture",
        "id = " + "block:" + "01234567-0123-4567-abcd-0123456789ab",
        "private = -----BEGIN " + "OPENSSH PRIVATE KEY-----",
        "service_token = " + "ghp_" + "A" * 36,
        "api_key = " + "RSTuvw9-_ePQ2ab3cDe4",
        "ticket #" + "901",
    ))
    (tmp_path / "sample.txt").write_text(sample, encoding="utf-8")
    findings = list(scrub.scan(tmp_path, ["sample.txt"]))
    assert {line for _, line, _ in findings} == set(range(1, 7))
    assert all(name == "sample.txt" and rule not in sample for name, _, rule in findings)


def test_generic_placeholders_are_allowed(tmp_path):
    (tmp_path / "sample.txt").write_text('task #7, session "workers", JSON null\n', encoding="utf-8")
    assert list(scrub.scan(tmp_path, ["sample.txt"])) == []


def test_ledger_template_must_be_empty(tmp_path):
    template = tmp_path / "templates" / "ledger.jsonl"
    template.parent.mkdir()
    template.touch()
    files = ["templates/ledger.jsonl"]
    assert list(scrub.scan(tmp_path, files)) == []
    template.write_text('{"ev":"quota"}\n', encoding="utf-8")
    assert list(scrub.scan(tmp_path, files)) == [(files[0], 0, "runtime or credential file")]


def test_local_terms_match_unicode_and_literal_boundaries(tmp_path):
    private_list = tmp_path / "private.txt"
    private_list.write_text("# ignored\n\nCafé Lab\ncase:EXACT_FIXTURE\n", encoding="utf-8")
    source = tmp_path / "sample.txt"
    source.write_text("a CAFE\u0301 LAB file\nitem=EXACT_FIXTURE\nexact_fixture\nCafé Laboratory\n", encoding="utf-8")
    assert list(scrub.scan(tmp_path, [source.name])) == []
    assert list(scrub.scan(tmp_path, [source.name], scrub.load_denylist(private_list))) == [
        (source.name, 1, "local denylist match"),
        (source.name, 2, "local denylist match"),
    ]
