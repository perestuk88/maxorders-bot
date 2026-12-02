# senders.py — отправщики уведомлений в мессенджеры.
#
# notify() отправляет заказ во все настроенные каналы (Telegram и/или MAX).
# Канал используется, только если заполнены его данные.
# Если хотя бы один канал принял сообщение — считаем отправку успешной.

import re

from send_max import send_max
from send_telegram import fetch_latest_chat_id, send_telegram

__all__ = [
    "notify",
    "send_telegram",
    "send_max",
    "fetch_latest_chat_id",
    "hide_secrets",
    "friendly_error",
    "configured_channels",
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
    elif "platform-api2.max.ru" in low or "platform-api.max.ru" in low:
        if "certificate" in low or "сертификат" in low or "ssl" in low:
            text += (
                "\nPython не доверяет сертификату MAX. "
                "Проверьте, что в папке проекта есть папка certs/ "
                "с российскими сертификатами."
            )
        else:
            text += (
                "\nНет связи с MAX. Если проверка идёт не из России, "
                "подождите и попробуйте ещё раз. С домашнего компьютера "
                "обычно доходит."
            )
    elif "authenticationfailed" in low or "invalid credentials" in low:
        text += (
            "\nПроверьте логин почты и пароль приложения. "
            "Пароль приложения Gmail вводится слитно, без пробелов."
        )
    return text


def configured_channels(config):
    """Возвращает список настроенных каналов: 'telegram' и/или 'max'."""
    token = (config.get("telegram_token") or "").strip()
    chat_id = str(config.get("telegram_chat_id") or "").strip()
    max_token = (config.get("max_token") or "").strip()
    max_user_id = str(config.get("max_user_id") or "").strip()
    channels = []
    if token and chat_id:
        channels.append("telegram")
    if max_token and max_user_id:
        channels.append("max")
    return channels


def notify(text, config, html_mode=True, on_log=None):
    """Отправляет сообщение во все настроенные мессенджеры.

    config — словарь настроек (тот же, что сохраняет окно и читает main.py).
    on_log — функция для сообщений в журнал (ошибки канала без секретов).
    Возвращает True, если хотя бы один канал принял сообщение.
    Если ни один канал не настроен или все ответили ошибкой — исключение.
    """
    log = on_log or (lambda _msg: None)
    secrets = (
        config.get("telegram_token") or "",
        config.get("email_password") or "",
        config.get("max_token") or "",
    )

    token = (config.get("telegram_token") or "").strip()
    chat_id = str(config.get("telegram_chat_id") or "").strip()
    max_token = (config.get("max_token") or "").strip()
    max_user_id = str(config.get("max_user_id") or "").strip()

    sent_any = False
    errors = []

    if token and chat_id:
        try:
            send_telegram(text, token, chat_id, html_mode=html_mode)
            sent_any = True
            log("Отправлено в Telegram")
        except Exception as exc:
            msg = "Telegram: " + friendly_error(exc, *secrets)
            log(msg)
            errors.append(msg)

    if max_token and max_user_id:
        try:
            send_max(text, max_token, max_user_id)
            sent_any = True
            log("Отправлено в MAX")
        except Exception as exc:
            msg = "MAX: " + friendly_error(exc, *secrets)
            log(msg)
            errors.append(msg)

    if not configured_channels(config):
        raise RuntimeError(
            "Не настроен ни один мессенджер. "
            "Заполните Telegram (токен и chat_id) и/или MAX (токен и user_id)."
        )

    if not sent_any:
        raise RuntimeError(
            "Не удалось отправить ни в один мессенджер. " + " ".join(errors)
        )
    return True
