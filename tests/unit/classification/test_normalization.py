from polaris.classification._normalization import normalize_description


def test_normalize_description_lowercases():
    assert normalize_description("UBER TRIP") == "uber trip"


def test_normalize_description_strips_installment_markers():
    assert normalize_description("Uber Trip 3/12") == "uber trip"
    assert normalize_description("Compra parcelada 03/12") == "compra parcelada"


def test_normalize_description_collapses_whitespace():
    assert normalize_description("  Uber  Trip  ") == "uber trip"


def test_normalize_description_handles_only_marker_input():
    assert normalize_description("3/12") == ""


def test_normalize_description_handles_empty_and_whitespace():
    assert normalize_description("") == ""
    assert normalize_description("   ") == ""
    assert normalize_description(None) == ""


def test_normalize_description_idempotent():
    text = "Uber Trip 3/12"
    once = normalize_description(text)
    twice = normalize_description(once)
    assert once == twice


def test_normalize_description_preserves_non_marker_content():
    assert normalize_description("Aluguel apto") == "aluguel apto"


def test_normalize_description_strips_single_installment_marker():
    assert normalize_description("Pagamento 1/1") == "pagamento"


def test_normalize_description_preserves_text_around_marker():
    assert normalize_description("Netflix.com 8/12 - assinatura") == "netflix.com - assinatura"
