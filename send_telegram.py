# send_telegram.py — отправка сообщения в Telegram-бота
import requests


def send_telegram(text, token, chat_id, html_mode=False):
    """Отправляет текст в Telegram.

    text      — текст сообщения
    token     — токен бота от @BotFather
    chat_id   — идентификатор чата (число или строка)
    html_mode — True, если в тексте есть HTML-разметка (жирный, code и т.п.)

    Возвращает True, если Telegram принял сообщение.
    Если не удалось связаться с api.telegram.org — выбрасывает исключение
    (часто это блокировка: нужен системный VPN, не только в браузере).
    """
    if not token or not chat_id:
        raise ValueError("Не заданы токен бота или chat_id")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {"chat_id": chat_id, "text": text[:4000]}
    if html_mode:
        data["parse_mode"] = "HTML"
    response = requests.post(url, data=data, timeout=30)
    if response.status_code != 200:
        raise RuntimeError(f"Telegram ошибка: {response.text}")
    return True


def fetch_latest_chat_id(token):
    """Спрашивает у Telegram недавние сообщения боту и берёт chat_id из последнего.

    Возвращает chat_id либо None, если сообщений ещё не было.
    Перед вызовом откройте бота в Telegram и нажмите Start (или напишите ему).
    """
    if not token:
        raise ValueError("Не задан токен бота")

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    response = requests.get(url, timeout=30)
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram ошибка: {data}")

    chat_id = None
    for update in data.get("result") or []:
        # Обычное сообщение, правка или факт, что человек нажал Start / добавил бота
        message = (
            update.get("message")
            or update.get("edited_message")
            or update.get("my_chat_member")
        )
        if message and isinstance(message, dict) and message.get("chat"):
            chat_id = message["chat"]["id"]
    return chat_id


# Если запустить этот файл напрямую — отправит тестовое сообщение из .env
if __name__ == "__main__":
    from settings_store import load_runtime_config

    cfg = load_runtime_config()
    send_telegram(
        "✅ Тест: бот <b>MaxOrders</b> на связи!",
        cfg["telegram_token"],
        cfg["telegram_chat_id"],
        html_mode=True,
    )
    print("Отправлено, проверь Telegram")
