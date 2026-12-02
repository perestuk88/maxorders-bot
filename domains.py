# domains.py — адреса сайтов: приводим к одному виду и ищем в письмах о заказах.
#
# Где в письме UralCMS написан домен сайта (проверено на 12 настоящих письмах):
#   1) тема: «На сайте example.ru оформлен новый заказ» — всегда; иногда с «www.»
#      или с «/» на конце, а у пересланных писем спереди «FW: »;
#   2) отправитель: noreply@example.ru (не у всех: у некоторых свой адрес);
#   3) ссылки в тексте письма: https://example.ru/store/...
# Поэтому ищем по очереди: тема → отправитель → ссылки в тексте.
# Адреса почты покупателя (user@mail.ru) в тексте НЕ используем: это не сайт.

import re
from email.utils import getaddresses

# Адреса, которые нельзя привязать: почтовые сервисы и служебные домены.
# Иначе чужой человек мог бы «подписаться» на mail.ru и получать чужие заказы.
BLOCKED = {
    "gmail.com", "googlemail.com", "google.com", "mail.ru", "inbox.ru", "list.ru",
    "bk.ru", "internet.ru", "yandex.ru", "yandex.com", "ya.ru", "rambler.ru",
    "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "me.com", "proton.me",
    "protonmail.com", "vk.com", "vk.ru", "max.ru", "t.me", "telegram.org",
    "github.com", "ur66.ru", "uralcms.ru", "uralcms.com", "ural-soft.ru",
}

_LABEL = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
_DOMAIN_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})+$")
_TLD_RE = re.compile(r"^(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})$")
_SUBJECT_RE = re.compile(r"на\s+сайте\s+(\S+)\s+оформлен", re.IGNORECASE)
_URL_HOST_RE = re.compile(r"https?://([^\s/\"'<>?#:]+)", re.IGNORECASE)


def normalize_domain(text):
    """Приводит адрес сайта к единому виду (ASCII, punycode для кириллицы).

    «https://WWW.Мой-Сайт.рф/catalog/» → «xn----...xn--p1ai»
    Возвращает строку или None, если это не похоже на домен.
    """
    if not isinstance(text, str):
        return None
    value = text.strip().strip("<>\"'«»()[]{}.,;").lower()
    if not value or any(ch.isspace() for ch in value) or "@" in value.split("/")[0]:
        return None
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value)
    value = re.split(r"[/?#]", value, maxsplit=1)[0]
    value = re.sub(r":\d+$", "", value).strip(".")
    if value.startswith("www."):
        value = value[4:]
    if not value or "." not in value:
        return None
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if len(value) > 253 or not _DOMAIN_RE.match(value):
        return None
    if not _TLD_RE.match(value.rsplit(".", 1)[1]):
        return None
    return value


def display_domain(domain):
    """Домен в читаемом виде: xn--p1ai → рф."""
    try:
        return domain.encode("ascii").decode("idna")
    except UnicodeError:
        return domain


def is_blocked(domain):
    return domain in BLOCKED or any(domain.endswith("." + b) for b in BLOCKED)


def parse_user_domain(text):
    """Домен из сообщения человека: «mysite.ru», «https://mysite.ru/», «/start mysite.ru».

    Возвращает домен или None. Подчёркивание из ссылки вида ?start=my-site_ru
    считается точкой (в ссылках-приглашениях точки бывают неудобны).
    """
    if not isinstance(text, str):
        return None
    value = text.strip()
    value = re.sub(r"^/\w+(?:@\w+)?\s*", "", value)  # убираем «/start »
    domain = normalize_domain(value)
    if domain is None and "." not in value and "_" in value:
        domain = normalize_domain(value.replace("_", "."))
    return domain


def _from_subject(subject):
    found = _SUBJECT_RE.search(subject or "")
    if not found:
        return []
    domain = normalize_domain(found.group(1))
    return [domain] if domain else []


def _from_sender(from_header):
    result = []
    for _name, addr in getaddresses([from_header or ""]):
        if "@" in addr:
            domain = normalize_domain(addr.rsplit("@", 1)[1])
            if domain:
                result.append(domain)
    return result


def _from_links(raw_text):
    result = []
    for host in _URL_HOST_RE.findall(raw_text or ""):
        domain = normalize_domain(host)
        if domain and domain not in result:
            result.append(domain)
    return result


def order_domains(subject, from_header, raw_text):
    """Кандидаты в домены сайта из письма: список «уровней» (тема, отправитель, ссылки)."""
    return [
        _from_subject(subject),
        _from_sender(from_header),
        _from_links(raw_text),
    ]


def match_registered(levels, registered):
    """Первый уровень, в котором нашёлся подключённый домен.

    levels     — результат order_domains()
    registered — набор подключённых доменов
    Возвращает список подходящих подключённых доменов (может быть пустым).
    Сравнение точное (www. уже убрано): подписка на «site.ru» не ловит заказы «shop.site.ru».
    """
    registered = set(registered)
    for level in levels:
        hits = [d for d in level if d in registered]
        if hits:
            return hits
    return []
