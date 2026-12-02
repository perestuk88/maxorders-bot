# send_max.py — отправка сообщения в MAX
#
# У MAX сертификат российского удостоверяющего центра Минцифры.
# Его нет в стандартном наборе Python, поэтому:
#   • на Windows пробуем системные сертификаты (библиотека truststore);
#   • везде, в том числе на GitHub Actions, проверяем соединение
#     набором certifi плюс файлы из папки certs/.

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import requests

API = "https://platform-api2.max.ru"

# Имена файлов сертификатов Минцифры (лежат в папке certs/)
_ROOT_NAME = "russian_trusted_root_ca.pem"
_SUB_NAME = "russian_trusted_sub_ca.pem"

_BUNDLE_PATH = None


def _try_truststore():
    """На Windows подключаем системные сертификаты, если библиотека есть."""
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:
        pass


_try_truststore()


def _certs_dir() -> Path:
    """Ищем папку certs рядом с этим файлом или на уровень выше."""
    here = Path(__file__).resolve().parent
    for path in (here / "certs", here.parent / "certs"):
        if (path / _ROOT_NAME).is_file():
            return path
    return here / "certs"


def max_ssl_verify():
    """Путь к файлу проверки SSL: обычные сертификаты + российские.

    Если файлы из certs/ не найдены, возвращает True — тогда requests
    использует свой стандартный набор (на GitHub этого мало).
    """
    global _BUNDLE_PATH
    if _BUNDLE_PATH and Path(_BUNDLE_PATH).is_file():
        return _BUNDLE_PATH

    certs_dir = _certs_dir()
    ru_parts = []
    for name in (_ROOT_NAME, _SUB_NAME):
        path = certs_dir / name
        if path.is_file():
            ru_parts.append(path.read_text(encoding="utf-8").strip())

    if not ru_parts:
        return True

    parts = []
    try:
        import certifi

        parts.append(Path(certifi.where()).read_text(encoding="utf-8").strip())
    except ImportError:
        pass
    parts.extend(ru_parts)

    # Временный файл, чтобы не засорять папку проекта
    fd, bundle_path = tempfile.mkstemp(prefix="max_ca_bundle_", suffix=".pem")
    os.close(fd)
    Path(bundle_path).write_text("\n".join(parts) + "\n", encoding="utf-8")
    _BUNDLE_PATH = bundle_path
    return _BUNDLE_PATH


class MaxApiError(RuntimeError):
    """Ошибка MAX API. В .status — HTTP-код (None, если ответа не было)."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

    @property
    def permanent(self):
        """True, если повтор не поможет (например, человек остановил бота)."""
        return self.status is not None and 400 <= self.status < 500 and self.status not in (401, 408, 429)


def max_request(method, path, token, params=None, json=None, timeout=20, retries=2):
    """Один запрос к MAX API. На 429 («слишком часто») ждёт и повторяет."""
    last = None
    for attempt in range(retries + 1):
        try:
            response = requests.request(
                method,
                f"{API}{path}",
                headers={"Authorization": token},
                params=params,
                json=json,
                timeout=timeout,
                verify=max_ssl_verify(),
            )
        except requests.RequestException as exc:
            raise MaxApiError(str(exc)) from exc
        if response.status_code == 429 and attempt < retries:
            time.sleep(2 * (attempt + 1))
            continue
        if response.status_code != 200:
            last = MaxApiError(
                f"MAX ответил {response.status_code}: {response.text[:300]}",
                response.status_code,
            )
            raise last
        return response.json()
    raise last  # на всякий случай


def send_max(text, token, user_id=None, chat_id=None):
    """Отправляет текст в MAX.

    text    — текст сообщения (HTML, не длиннее 4000 символов)
    token   — токен бота из кабинета MAX (заголовок Authorization без Bearer)
    user_id — числовой id получателя (или chat_id — id чата)
    """
    if not token or not (user_id or chat_id):
        raise ValueError("Не заданы токен MAX или user_id")

    params = {"user_id": user_id} if user_id else {"chat_id": chat_id}
    max_request(
        "POST",
        "/messages",
        token,
        params=params,
        json={"text": text[:4000], "format": "html"},
    )
    return True


def get_updates(token, marker=None, limit=100):
    """Забирает новые события бота (long polling без ожидания).

    Возвращает (список событий, новый marker). Marker нужно сохранить
    и передать в следующий раз, иначе события придут повторно.
    """
    params = {"timeout": 0, "limit": limit}
    if marker is not None:
        params["marker"] = marker
    data = max_request("GET", "/updates", token, params=params, timeout=30)
    return data.get("updates") or [], data.get("marker")


if __name__ == "__main__":
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    send_max(
        "<b>Привет!</b> Это тест из Python 🚀",
        os.getenv("MAX_TOKEN"),
        os.getenv("MAX_USER_ID"),
    )
    print("Отправлено, проверь MAX")
