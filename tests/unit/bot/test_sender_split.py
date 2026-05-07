from polaris.entrypoints.bot.sender import TELEGRAM_MAX_LEN, split_for_telegram


def test_short_text_returns_single_chunk():
    assert split_for_telegram("hello") == ["hello"]


def test_empty_text_returns_single_empty_chunk():
    assert split_for_telegram("") == [""]


def test_text_at_limit_is_single_chunk():
    text = "a" * TELEGRAM_MAX_LEN
    chunks = split_for_telegram(text)
    assert chunks == [text]


def test_text_over_limit_splits_on_paragraph():
    para_a = "a" * 3000
    para_b = "b" * 3000
    text = f"{para_a}\n\n{para_b}"
    chunks = split_for_telegram(text)
    assert chunks == [para_a, para_b]
    assert all(len(c) <= TELEGRAM_MAX_LEN for c in chunks)


def test_split_falls_back_to_line_then_space():
    # No paragraph break inside the window, but there are line breaks.
    line = "a" * 1000
    text = "\n".join([line] * 5)  # 5 lines × 1001 chars (with newline) ≈ 5004
    chunks = split_for_telegram(text)
    assert all(len(c) <= TELEGRAM_MAX_LEN for c in chunks)
    assert "".join(c.replace("\n", "") for c in chunks).count("a") == 5000


def test_split_hard_slices_when_no_separator_in_window():
    # No separator at all — must hard-slice at max_len boundary.
    text = "x" * (TELEGRAM_MAX_LEN * 2 + 50)
    chunks = split_for_telegram(text)
    assert all(len(c) <= TELEGRAM_MAX_LEN for c in chunks)
    assert "".join(chunks) == text


def test_real_world_expenses_listing_does_not_overflow():
    # Simulates the failure mode that motivated this fix: long markdown-stripped
    # listing of expenses crossing the 4096 limit.
    item = "{i}. Aluguel - Valor: R$ 1500,00 - Vencimento: 10/05/2026 (pago)"
    body = "\n".join(item.format(i=i) for i in range(200))
    chunks = split_for_telegram(body)
    assert all(len(c) <= TELEGRAM_MAX_LEN for c in chunks)
    assert len(chunks) > 1
