from app import ai, formatting, notes


def test_roles_are_split_and_wrapped():
    note = formatting.format_note("📞 Суть разговора:\nКлиент ищет ламинат.",
                                  "Оператор: Здравствуйте!\nКлиент: Нужен ламинат 32 класса, 40 метров.")
    assert note.startswith("📞 Суть разговора:\nКлиент ищет ламинат.\n\nДИАЛОГ\n")
    assert "Оператор\n│ Здравствуйте!\n" in note
    assert "_" * 25 + "Клиент\n" + "_" * 25 + "│ Нужен ламинат 32 класса, 40 метров.\n" in note
    assert notes.is_transcription(note)                  # по этим маркерам сервис узнаёт свою заметку


def test_multiline_reply_and_alt_markers():
    roles = formatting.split_roles("Клиент - алло\nпродолжение\nМенеджер: слушаю")
    assert roles == [("client", "алло\nпродолжение"), ("operator", "слушаю")]


def test_dialog_without_roles_is_kept():
    assert formatting.split_roles("просто текст") == [("dialog", "просто текст")]


def test_long_line_is_wrapped_at_75():
    note = formatting.format_note("", "Клиент: " + "слово " * 40)
    assert all(len(x) <= 25 + 2 + 75 for x in note.splitlines())


def test_markdown_is_stripped_when_clean():
    note = formatting.format_note("**Суть**", "**Клиент:** да", clean=True)
    assert "**" not in note and "Клиент\n" in note


def test_parse_analysis_sections():
    r = ai.parse_analysis("**Суть разговора:**\nКлиент хочет паркет.\n\n**Улучшенная расшифровка:**\nКлиент: да\nОператор: хорошо")
    assert r["summary"] == "Клиент хочет паркет."
    assert r["improved_text"] == "Клиент: да\nОператор: хорошо"
    assert r["details"] == ""


def test_build_note_falls_back_to_raw_on_error():
    note = formatting.build_note({"error": "timeout"}, "сырой текст", clean=False)
    assert note.startswith("❌ Ошибка анализа: timeout") and "│ сырой текст" in note
