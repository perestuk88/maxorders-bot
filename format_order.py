# format_order.py — красиво оформляем заказ для мессенджера (HTML-разметка)
# Используем только теги, которые понимают и Telegram, и MAX:
# b, i, u, s, code, pre, a. Других тегов здесь нет.
import html
import re


def format_order(subject, body):
    """Делает из текста заказа красивое сообщение: жирные подписи, итог отдельно."""
    lines = ["🛒 <b>" + html.escape(subject) + "</b>", ""]

    for line in body.splitlines():
        line = line.strip()
        if not line or set(line) <= {"-"}:
            continue  # пропускаем пустые строки и линии из чёрточек
        safe = html.escape(line)

        # Заголовки разделов
        if line.startswith("Информация о заказчике"):
            lines += ["", "👤 <b>Заказчик</b>"]
            continue
        if line.startswith("Заказ №"):
            lines += ["", "📦 <b>" + safe + "</b>"]
            continue

        # Итог — выделяем отдельно
        if line.lower().startswith("итого"):
            lines += ["", "💰 <b>" + safe + "</b>"]
            continue

        # Строки вида «Подпись: значение» — подпись жирным
        if ":" in line:
            key, value = line.split(":", 1)
            value = value.strip()
            # Телефон — в моноширинный, чтобы копировался одним тапом
            if "телефон" in key.lower():
                value_html = "<code>" + html.escape(value) + "</code>"
            else:
                value_html = html.escape(value)
            lines.append("<b>" + html.escape(key) + ":</b> " + value_html)
        else:
            lines.append(safe)

    # Убираем лишние пустые строки подряд
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
