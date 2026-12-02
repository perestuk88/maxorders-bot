# cloud_check.py — один запуск: сначала сообщения клиентам бота, потом почта с заказами.
# Цикла нет: скрипт отработал и завершился. Так его запускает GitHub Actions.
# Локально: заполни .env и выполни  python cloud_check.py
#
# Порядок запуска:
#   1. читаем состояние (клиенты и marker) из почтового ящика — не вышло, значит стоп;
#   2. забираем события бота (Старт, адрес сайта, /list, /stop), сохраняем состояние,
#      отвечаем клиентам;
#   3. читаем новые письма с заказами и отправляем каждый тем, кто подключил этот сайт.

import email
import html
import os
import sys
import time

# Файл .env нужен только на своём компьютере. На GitHub переменные уже заданы.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from bot import DEFAULT_BOT_USERNAME, Bot, process_updates
from domains import display_domain, match_registered, order_domains
from format_order import format_order
from read_orders import (
    connect_mail,
    decode_text,
    get_body,
    get_raw_text,
    is_order_subject,
    mark_seen,
)
from send_max import MaxApiError, get_updates, send_max
from senders import configured_channels, friendly_error, notify
from storage import StorageError, get_storage

# Почта и токен бота обязательны. Остальное — по желанию.
REQUIRED = ("EMAIL_LOGIN", "EMAIL_PASSWORD", "MAX_TOKEN")

SEND_DELAY = 0.6  # MAX разрешает до 2 сообщений в секунду в один чат — берём с запасом


def load_config():
    """Читает настройки из переменных окружения. Если чего-то нет — выходим с ошибкой."""
    missing = [name for name in REQUIRED if not (os.getenv(name) or "").strip()]
    if missing:
        print("Не заданы настройки: " + ", ".join(missing))
        print("Локально положи их в файл .env, на GitHub — в Secrets.")
        sys.exit(1)

    return {
        "email_login": os.environ["EMAIL_LOGIN"].strip(),
        "email_password": os.environ["EMAIL_PASSWORD"].strip(),
        "imap_server": (os.getenv("IMAP_SERVER") or "imap.gmail.com").strip(),
        "max_token": os.environ["MAX_TOKEN"].strip(),
        # владелец (ты): сюда идут заказы без привязанного сайта и копии заказов
        "max_user_id": (os.getenv("MAX_USER_ID") or "").strip(),
        "telegram_token": (os.getenv("TELEGRAM_TOKEN") or "").strip(),
        "telegram_chat_id": (os.getenv("TELEGRAM_CHAT_ID") or "").strip(),
        # OWNER_COPY=1 — присылать владельцу копию каждого заказа
        "owner_copy": (os.getenv("OWNER_COPY") or "").strip().lower() in ("1", "true", "yes", "да"),
        "bot_username": (os.getenv("MAX_BOT_USERNAME") or DEFAULT_BOT_USERNAME).strip(),
    }


def secrets_of(config):
    return (
        config.get("telegram_token") or "",
        config.get("email_password") or "",
        config.get("max_token") or "",
    )


class Messenger:
    """Отправка в MAX с паузами между сообщениями и понятным итогом."""

    def __init__(self, config, send=send_max, sleep=time.sleep):
        self.token = config["max_token"]
        self.secrets = secrets_of(config)
        self.send_func = send
        self.sleep = sleep
        self.first = True

    def send(self, user_id, text):
        """Возвращает 'ok', 'permanent' (повтор не поможет) или 'transient' (можно позже)."""
        if not self.first:
            self.sleep(SEND_DELAY)
        self.first = False
        try:
            self.send_func(text, self.token, user_id)
            return "ok"
        except MaxApiError as exc:
            print("MAX не принял сообщение: " + friendly_error(exc, *self.secrets)[:200])
            return "permanent" if exc.permanent else "transient"
        except Exception as exc:
            print("MAX не принял сообщение: " + friendly_error(exc, *self.secrets)[:200])
            return "transient"


def send_to_owner(text, config):
    """Сообщение владельцу: Telegram и/или MAX (как раньше). Возвращает True/False/None.

    None — владелец вообще не настроен (нет ни MAX_USER_ID, ни Telegram).
    """
    if not configured_channels(config):
        return None
    try:
        notify(text, config, html_mode=True, on_log=lambda m: None)
        return True
    except Exception as exc:
        print("Не удалось написать владельцу: " + friendly_error(exc, *secrets_of(config))[:200])
        return False


class MaxApi:
    """Тонкая обёртка над get_updates, чтобы в тестах подменять MAX."""

    def __init__(self, token):
        self.token = token

    def get_updates(self, marker):
        return get_updates(self.token, marker)


# --- шаг 1: сообщения клиентов -------------------------------------------------


def run_bot_step(config, state, storage, api, messenger):
    """Забирает события бота, сохраняет состояние, потом отвечает людям.

    Состояние сохраняем ДО ответов: лучше потерять приветствие, чем получить
    дубли ответов при повторной обработке тех же событий.
    Если сохранить не удалось — бросаем StorageError (ответы не отправляются).
    """
    owner_id = config.get("max_user_id")
    bot = Bot(state, config["email_login"], owner_id=owner_id, bot_username=config["bot_username"])
    try:
        count = process_updates(state, api, bot)
    except Exception as exc:
        print("Не удалось получить события MAX: " + friendly_error(exc, *secrets_of(config))[:300])
        return 0
    print(f"События бота: {count}")

    if bot.changed:
        storage.save(state)
        print("Состояние сохранено")

    for user_id, text in bot.replies:
        messenger.send(user_id, text)
    for note in bot.owner_notes:
        if bot.owner_id:
            messenger.send(bot.owner_id, note)
    return count


# --- шаг 2: письма с заказами ------------------------------------------------------


def recipients_for(state, domains):
    """Уникальные получатели (user_id) для найденных доменов, в порядке подключения."""
    result = []
    for domain in domains:
        for user_id in state["clients"].get(domain, []):
            if user_id not in result:
                result.append(user_id)
    return result


def route_order(subject, text, domains, levels, state, config, messenger):
    """Отправляет один заказ. Возвращает True, если письмо можно пометить прочитанным."""
    recipients = recipients_for(state, domains)
    owner_id = int(config["max_user_id"]) if (config.get("max_user_id") or "").isdigit() else None

    if recipients:
        results = [messenger.send(user_id, text) for user_id in recipients]
        delivered = results.count("ok")
        transient = results.count("transient")
        print(f"Заказ: получателей {len(recipients)}, доставлено {delivered}")

        if config.get("owner_copy"):
            owner_cfg = dict(config)
            if owner_id in recipients:
                owner_cfg["max_user_id"] = ""  # в MAX владелец и так получил
            send_to_owner(text, owner_cfg)

        if delivered:
            return True
        if transient:
            return False  # MAX недоступен — попробуем в следующий раз
        # все получатели остановили бота: говорим владельцу и закрываем письмо
        send_to_owner("⚠️ Заказ не доставлен: клиент остановил бота.\n\n" + text, config)
        return True

    # домен не привязан
    first = next((d for level in levels for d in level), None)
    site = display_domain(first) if first else "не определён"
    note = f"⚠️ <b>Домен не привязан</b> (сайт: {html.escape(site)})\n\n" + text
    outcome = send_to_owner(note, config)
    if outcome is None:
        print("Заказ без привязанного сайта, владелец не настроен — пропускаю")
        return True
    print("Заказ без привязанного сайта отправлен владельцу" if outcome else "Не удалось отправить владельцу")
    return bool(outcome)


def check_mail(mail, state, config, messenger):
    """Находит непрочитанные письма с заказами и рассылает их подписчикам сайта.

    Письмо помечается прочитанным, когда его приняли (клиент или владелец).
    Если MAX недоступен — письмо остаётся непрочитанным и уйдёт в следующий раз.
    Возвращает число обработанных заказов.
    """
    secrets = secrets_of(config)
    registered = set(state["clients"])
    sent = 0

    status, data = mail.search(None, "UNSEEN")
    ids = data[0].split() if data[0] else []
    print(f"Непрочитанных писем: {len(ids)}")

    for msg_id in ids:
        status, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")
        msg = email.message_from_bytes(msg_data[0][1])
        subject = decode_text(msg.get("Subject"))
        if not is_order_subject(subject):
            continue  # не заказ — не трогаем и не помечаем

        levels = order_domains(subject, decode_text(msg.get("From")), get_raw_text(msg))
        domains = match_registered(levels, registered)
        text = format_order(subject, get_body(msg))
        try:
            done = route_order(subject, text, domains, levels, state, config, messenger)
        except Exception as exc:
            print("Не удалось отправить заказ: " + friendly_error(exc, *secrets)[:300])
            continue
        if done:
            mark_seen(mail, msg_id)
            sent += 1

    print(f"Готово: обработано заказов — {sent}" if sent else "Новых заказов нет")
    return sent


# --- запуск ----------------------------------------------------------------------------


def run(config, storage=None, api=None, messenger=None, connect=connect_mail):
    """Весь запуск. Возвращает 0 при успехе и 1 при ошибке (код выхода)."""
    storage = storage or get_storage(config)
    api = api or MaxApi(config["max_token"])
    messenger = messenger or Messenger(config)

    # 1. Состояние. Не прочиталось — ничего не делаем, чтобы не потерять клиентов и marker.
    try:
        state = storage.load()
    except StorageError as exc:
        print("Не удалось прочитать состояние, запуск остановлен: " + friendly_error(exc, *secrets_of(config)))
        return 1
    print(f"Подключённых сайтов: {len(state['clients'])}")

    # 2. Клиенты бота.
    try:
        run_bot_step(config, state, storage, api, messenger)
    except StorageError as exc:
        print("Не удалось сохранить состояние, запуск остановлен: " + friendly_error(exc, *secrets_of(config)))
        return 1

    # 3. Почта.
    print(f"Проверяю почту {config['email_login']} на {config['imap_server']}…")
    try:
        mail = connect(config["email_login"], config["email_password"], config["imap_server"])
    except Exception as exc:
        print("Не удалось войти в почту: " + friendly_error(exc, *secrets_of(config)))
        return 1
    try:
        check_mail(mail, state, config, messenger)
    except Exception as exc:
        print("Ошибка при проверке почты: " + friendly_error(exc, *secrets_of(config)))
        return 1
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    return 0


def main():
    sys.exit(run(load_config()))


if __name__ == "__main__":
    main()
