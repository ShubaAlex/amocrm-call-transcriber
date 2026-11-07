"""Текст заметки для AmoCRM. Вид заметки менять нельзя: по строкам «Суть разговора:» и «ДИАЛОГ»
сервис узнаёт, что запись уже расшифрована (см. notes.is_transcription)."""
import textwrap

INDENT = "_" * 25
WIDTH = 75
CLIENT = ("Клиент:", "Клиент -")
OPERATOR = ("Оператор:", "Оператор -", "Менеджер:")


def _after_marker(line: str) -> str:
    return line.split(":", 1)[-1].strip() if ":" in line else line.split("-", 1)[-1].strip()


def split_roles(dialog: str) -> list:
    """[(роль, текст)], роль: client / operator / dialog (если ролей не нашли)."""
    messages, role, buf = [], None, []
    for line in dialog.split("\n"):
        line = line.strip()
        if not line:
            continue
        new_role = "client" if line.startswith(CLIENT) else "operator" if line.startswith(OPERATOR) else None
        if new_role:
            if role and buf:
                messages.append((role, "\n".join(buf).strip()))
            role = new_role
            text = _after_marker(line)
            buf = [text] if text else []
        else:
            buf.append(line)
    if role and buf:
        messages.append((role, "\n".join(buf).strip()))

    if not messages:                                   # роли упомянуты не в начале строки
        for line in dialog.split("\n"):
            if "Клиент:" in line:
                messages.append(("client", line.split("Клиент:", 1)[-1].strip()))
            elif "Оператор:" in line or "Менеджер:" in line:
                messages.append(("operator", line.split(":", 1)[-1].strip()))
    return messages or [("dialog", dialog)]


def strip_markdown(text: str) -> str:
    """Убирает ** и __ жирного шрифта, если модель всё же их поставила."""
    return text.replace("**", "").replace("__", "")


def format_note(analysis_text: str, dialog: str, clean: bool = False) -> str:
    if clean:
        analysis_text, dialog = strip_markdown(analysis_text), strip_markdown(dialog)
    out = [analysis_text, "", "ДИАЛОГ", "──────────────────────────────", ""]
    for role, msg in split_roles(dialog):
        lines = textwrap.wrap(msg, width=WIDTH, break_long_words=False, break_on_hyphens=False)
        if role == "client":
            out.append(INDENT + "Клиент")
            out += [INDENT + "│ " + x for x in lines]
        elif role == "operator":
            out.append("Оператор")
            out += ["│ " + x for x in lines]
        else:
            out += ["│ " + x for x in lines]
        out.append("")
    return "\n".join(out) + "\n"


def analysis_header(result: dict) -> str:
    if "error" in result:
        return f"❌ Ошибка анализа: {result['error']}"
    parts = []
    if result.get("summary"):
        parts.append(f"📞 Суть разговора:\n{result['summary']}")
    if result.get("details"):
        parts.append(f"\n{result['details']}")
    return "\n\n".join(parts)


def build_note(result: dict, raw_text: str, clean: bool = None) -> str:
    from . import config
    dialog = raw_text if "error" in result else result.get("improved_text", raw_text)
    return format_note(analysis_header(result), dialog, config.PROMPT_RULES if clean is None else clean)
