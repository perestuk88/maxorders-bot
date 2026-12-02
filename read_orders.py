# read_orders.py — чтение писем с заказами из почты
import email
import html
import imaplib
import re
from email.header import decode_header

# По этим словам в теме по умолчанию узнаём письмо с заказом
DEFAULT_ORDER_SUBJECT = "оформлен новый заказ"
# Всё, что ниже этой строки (статистика), в уведомление не берём
CUT_FROM = "Статистика посещений"
# Сколько секунд ждать ответа почтового сервера
IMAP_TIMEOUT = 30


def decode_text(value):
    """Расшифровывает заголовок письма (тема, отправитель)."""
    if value is None:
        return ""
    result = ""
    for text, charset in decode_header(value):
        if isinstance(text, bytes):
            result += text.decode(charset or "utf-8", errors="replace")
        else:
            result += text
    return result


def html_to_text(raw_html):
    """Превращает HTML письма в обычный текст: убирает теги, оставляет строки."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", raw_html)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def get_body(msg):
    """Достаёт текст письма: берёт обычный текст или HTML-версию."""
    plain, rich = None, None
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        charset = part.get_content_charset() or "utf-8"
        content = payload.decode(charset, errors="replace")
        if ctype == "text/plain" and plain is None:
            plain = content
        elif ctype == "text/html" and rich is None:
            rich = content
    text = html_to_text(rich) if rich else (plain or "")
    # Отрезаем статистику и всё, что ниже
    if CUT_FROM in text:
        text = text.split(CUT_FROM)[0]
    # Убираем строки из одних чёрточек в конце
    return text.strip().rstrip("-").strip()


def get_raw_text(msg):
    """Весь текст письма «как есть», вместе с адресами ссылок (нужен для поиска домена сайта)."""
    parts = []
    for part in msg.walk():
        if part.get_content_maintype() != "text":
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        parts.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
    return "\n".join(parts)


def is_order_subject(subject, order_subject=None):
    """True, если тема письма похожа на письмо о заказе."""
    needle = (order_subject or DEFAULT_ORDER_SUBJECT).lower()
    return needle in (subject or "").lower()


def connect_mail(login, password, imap_server):
    """Подключается к почтовому ящику по IMAP и открывает папку «Входящие»."""
    mail = imaplib.IMAP4_SSL(imap_server, timeout=IMAP_TIMEOUT)
    mail.login(login, password)
    mail.select("INBOX")
    return mail


def test_email_login(login, password, imap_server):
    """Проверяет, что логин и пароль принимаются сервером. При ошибке — исключение."""
    mail = imaplib.IMAP4_SSL(imap_server, timeout=IMAP_TIMEOUT)
    try:
        mail.login(login, password)
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    return True


def mark_seen(mail, msg_id):
    """Помечает письмо прочитанным, чтобы не отправить его повторно."""
    mail.store(msg_id, "+FLAGS", "\\Seen")


def main(config=None):
    """Смотрит последние 30 писем и печатает найденные заказы (письма не трогает)."""
    if config is None:
        from settings_store import config_from_env
        config = config_from_env()

    mail = connect_mail(
        config["email_login"],
        config["email_password"],
        config.get("imap_server") or "imap.gmail.com",
    )
    try:
        status, data = mail.search(None, "ALL")
        ids = data[0].split() if data[0] else []

        found = 0
        # Смотрим последние 30 писем, от новых к старым
        for msg_id in reversed(ids[-30:]):
            status, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")  # PEEK — не помечать прочитанным
            msg = email.message_from_bytes(msg_data[0][1])
            subject = decode_text(msg.get("Subject"))
            if not is_order_subject(subject, config.get("order_subject")):
                continue
            found += 1
            print("=" * 50)
            print("🛒", subject)
            print("=" * 50)
            print(get_body(msg))
            print()

        print("Найдено заказов:", found)
    finally:
        mail.logout()


if __name__ == "__main__":
    main()
