# senders.py — отправщики уведомлений в мессенджеры.
#
# Сейчас подключён только Telegram. Когда появится токен MAX,
# сюда же добавим функцию send_max и вызов внутри notify().
# Тогда ядро (чтение почты и оформление заказа) менять не придётся.

import re

from send_telegram import fetch_latest_chat_id, send_telegram

__all__ = [
    "notify",
    "send_telegram",
    "fetch_latest_chat_id",
    "hide_secrets",
    "friendly_error",
]


def hide_secrets(text, *secrets):
    """Убирает токен и пароль из текста ошибки, чтобы они не попали в журнал.

    В адресах вида /bot123:ABC.../token тоже маскируется, даже если секрет
    нам явно не передали.
    """
    result = str(text)
    result = re.sub(r"/bot[^/\s?]+", "/bot<скрыто>", result)
    for secret in secrets:
        if secret:
            result = result.replace(str(secret), "<скрыто>")
    return result


def friendly_error(exc, *secrets):
    """Делает текст ошибки понятнее для новичка и прячет секреты."""
    text = hide_secrets(exc, *secrets)
    low = text.lower()
    if "api.telegram.org" in low or "telegram.org" in low:
        text += (
            "\nПохоже, нет связи с Telegram. Если вы в России, включите VPN "
            "на весь компьютер (не только в браузере) и попробуйте снова."
        )
    elif "authenticationfailed" in low or "invalid credentials" in low:
        text += (
            "\nПроверьте логин почты и пароль приложения. "
            "Пароль приложения Gmail вводится слитно, без пробелов."
        )
    return text


def notify(text, config, html_mode=True):
    """Отправляет сообщение во все настроенные мессенджеры.

    config — словарь настроек (тот же, что сохраняет окно и читает main.py).
    Возвращает True, если отправка прошла успешно.
    """
    token = (config.get("telegram_token") or "").strip()
    chat_id = str(config.get("telegram_chat_id") or "").strip()

    sent_any = False
    if token and chat_id:
        send_telegram(text, token, chat_id, html_mode=html_mode)
        sent_any = True

    # Позже сюда добавим MAX, например:
    # if config.get("max_token") and config.get("max_user_id"):
    #     send_max(text, config["max_token"], config["max_user_id"])
    #     sent_any = True

    if not sent_any:
        raise RuntimeError(
            "Не настроен ни один мессенджер. Заполните токен и chat_id Telegram."
        )
    return True
