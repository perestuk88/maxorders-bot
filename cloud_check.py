# cloud_check.py — одна проверка почты: новые заказы сразу уходят в мессенджер
# Цикла нет: скрипт отработал и завершился. Так его запускает GitHub Actions.
# Локально: заполни .env и выполни  python cloud_check.py

import email
import os
import sys

# Файл .env нужен только на своём компьютере. На GitHub переменные уже заданы.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from format_order import format_order
from read_orders import (
    connect_mail,
    decode_text,
    get_body,
    is_order_subject,
    mark_seen,
)
from senders import configured_channels, friendly_error, notify

# Почта обязательна. Мессенджеры — по желанию, но нужен хотя бы один.
REQUIRED = (
    "EMAIL_LOGIN",
    "EMAIL_PASSWORD",
)


def load_config():
    """Читает настройки из переменных окружения. Если чего-то нет — выходим с ошибкой."""
    missing = [name for name in REQUIRED if not (os.getenv(name) or "").strip()]
    if missing:
        print("Не заданы настройки: " + ", ".join(missing))
        print("Локально положи их в файл .env, на GitHub — в Secrets.")
        sys.exit(1)

    config = {
        "email_login": os.environ["EMAIL_LOGIN"].strip(),
        "email_password": os.environ["EMAIL_PASSWORD"].strip(),
        "imap_server": (os.getenv("IMAP_SERVER") or "imap.gmail.com").strip(),
        "telegram_token": (os.getenv("TELEGRAM_TOKEN") or "").strip(),
        "telegram_chat_id": (os.getenv("TELEGRAM_CHAT_ID") or "").strip(),
        "max_token": (os.getenv("MAX_TOKEN") or "").strip(),
        "max_user_id": (os.getenv("MAX_USER_ID") or "").strip(),
    }
    if not configured_channels(config):
        print(
            "Не настроен ни один мессенджер. Нужны TELEGRAM_TOKEN + TELEGRAM_CHAT_ID "
            "и/или MAX_TOKEN + MAX_USER_ID."
        )
        print("Локально положи их в файл .env, на GitHub — в Secrets.")
        sys.exit(1)
    return config


def check_once(config):
    """Находит непрочитанные письма с заказами, отправляет их и помечает прочитанными.

    Письмо помечается прочитанным, если хотя бы один мессенджер принял сообщение.
    Если ни один канал не сработал, письмо останется непрочитанным
    и уйдёт в следующий раз.
    Возвращает число успешно отправленных заказов.
    """
    secrets = (
        config.get("telegram_token") or "",
        config.get("email_password") or "",
        config.get("max_token") or "",
    )

    print(f"Проверяю почту {config['email_login']} на {config['imap_server']}…")
    try:
        mail = connect_mail(
            config["email_login"],
            config["email_password"],
            config["imap_server"],
        )
    except Exception as exc:
        print("Не удалось войти в почту: " + friendly_error(exc, *secrets))
        sys.exit(1)

    sent = 0
    try:
        status, data = mail.search(None, "UNSEEN")
        ids = data[0].split() if data[0] else []
        print(f"Непрочитанных писем: {len(ids)}")

        for msg_id in ids:
            status, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")
            msg = email.message_from_bytes(msg_data[0][1])
            subject = decode_text(msg.get("Subject"))
            if not is_order_subject(subject):
                continue  # не заказ — не трогаем и не помечаем

            text = format_order(subject, get_body(msg))
            try:
                notify(text, config, html_mode=True, on_log=print)
            except Exception as exc:
                print(
                    f"Не удалось отправить заказ «{subject}»: "
                    + friendly_error(exc, *secrets)
                )
                continue
            mark_seen(mail, msg_id)
            print(f"Отправлен заказ: {subject}")
            sent += 1

        if sent:
            print(f"Готово: отправлено заказов — {sent}")
        else:
            print("Новых заказов нет")
    except Exception as exc:
        print("Ошибка при проверке почты: " + friendly_error(exc, *secrets))
        sys.exit(1)
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    return sent


def main():
    config = load_config()
    check_once(config)


if __name__ == "__main__":
    main()
