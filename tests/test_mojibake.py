from anvesh.adapters.base import clean_text, fix_mojibake


def test_double_encoded_dashes_and_accents_are_repaired():
    em = "—".encode("utf-8").decode("latin-1")  # 'â\\x80\\x94': what Remote OK sent on 2026-11-29
    assert clean_text(f"Senior Account Manager {em} Environmental") == "Senior Account Manager — Environmental"
    assert fix_mojibake("CafÃ© â€” Paris") == "Café — Paris"  # cp1252 form
    assert fix_mojibake("Itâ€™s remote") == "It’s remote"


def test_real_text_is_left_alone():
    for text in ("SÃO PAULO", "café — Paris", "Zürich, Köln", "₹12L - ₹21L / yr", "DevOps Engineer", "Â"):
        assert fix_mojibake(text) == text
