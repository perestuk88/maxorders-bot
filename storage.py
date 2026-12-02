# storage.py — где бот хранит список клиентов и «закладку» (marker) MAX.
#
# Репозиторий публичный, поэтому данные клиентов в него класть нельзя.
# Храним их в самом почтовом ящике: в папке (в Gmail — ярлыке) MaxOrdersDB лежит
# письмо, в тексте которого JSON. Каждое сохранение = новое письмо с номером seq,
# старые удаляются. При чтении берётся письмо с наибольшим seq, поэтому даже если
# старое не удалилось, ничего не ломается.
#
# Для запуска без почты есть файл state.json (STATE_BACKEND=file), он в .gitignore.
#
# Если состояние не прочиталось — бросаем StorageError, а cloud_check.py тогда
# завершает запуск, ничего не обработав (иначе можно потерять клиентов и marker).

import imaplib
import json
import os
import re
import time
from email import message_from_bytes
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

FOLDER = "MaxOrdersDB"
SUBJECT = "MaxOrders state (не удаляйте)"


class StorageError(RuntimeError):
    """Не удалось прочитать или записать состояние."""


def empty_state():
    return {"v": 1, "seq": 0, "marker": None, "clients": {}, "users": {}}


def _validate(state):
    if not isinstance(state, dict) or not isinstance(state.get("clients"), dict):
        raise StorageError("Состояние повреждено (нет списка клиентов)")
    state.setdefault("marker", None)
    state.setdefault("users", {})
    state.setdefault("seq", 0)
    return state


class FileStorage:
    """Состояние в файле state.json — для проверки на своём компьютере."""

    def __init__(self, path="state.json"):
        self.path = path

    def load(self):
        if not os.path.exists(self.path):
            return empty_state()
        try:
            with open(self.path, encoding="utf-8") as fh:
                return _validate(json.load(fh))
        except (OSError, ValueError) as exc:
            raise StorageError(f"Не удалось прочитать {self.path}: {exc}") from exc

    def save(self, state):
        state["seq"] = int(state.get("seq", 0)) + 1
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as exc:
            raise StorageError(f"Не удалось записать {self.path}: {exc}") from exc


class MailboxStorage:
    """Состояние в письме внутри папки MaxOrdersDB почтового ящика (Gmail и др.)."""

    def __init__(self, login, password, server, folder=FOLDER, imap_class=imaplib.IMAP4_SSL):
        self.login = login
        self.password = password
        self.server = server
        self.folder = folder
        self.imap_class = imap_class

    # --- служебное ---------------------------------------------------------

    def _connect(self):
        try:
            mail = self.imap_class(self.server, timeout=30)
            mail.login(self.login, self.password)
        except Exception as exc:
            raise StorageError(f"Не удалось войти в почту для хранилища: {type(exc).__name__}") from exc
        return mail

    def _select(self, mail, create=True):
        """Открывает папку состояния. Если её нет — создаёт (в Gmail это новый ярлык)."""
        typ, _ = mail.select(f'"{self.folder}"')
        if typ == "OK":
            return
        if not create:
            raise StorageError("Папка состояния не найдена")
        typ, data = mail.create(f'"{self.folder}"')
        if typ != "OK" and b"ALREADYEXISTS" not in b" ".join(
            d if isinstance(d, bytes) else str(d).encode() for d in (data or [])
        ):
            raise StorageError(f"Не удалось создать папку {self.folder}: {data}")
        typ, data = mail.select(f'"{self.folder}"')
        if typ != "OK":
            raise StorageError(f"Не удалось открыть папку {self.folder}: {data}")

    @staticmethod
    def _uids(mail):
        typ, data = mail.uid("search", None, "ALL")
        if typ != "OK":
            raise StorageError("Не удалось получить список писем состояния")
        return data[0].split() if data and data[0] else []

    @staticmethod
    def _parse(raw):
        msg = message_from_bytes(raw)
        payload = msg.get_payload(decode=True)
        if payload is None:
            return None
        try:
            return json.loads(payload.decode("utf-8"))
        except ValueError:
            return None

    # --- чтение и запись ---------------------------------------------------

    def load(self):
        mail = self._connect()
        try:
            self._select(mail)
            uids = self._uids(mail)
            if not uids:
                return empty_state()
            best = None
            for uid in uids:
                typ, data = mail.uid("fetch", uid, "(BODY.PEEK[])")
                if typ != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                state = self._parse(data[0][1])
                if isinstance(state, dict) and isinstance(state.get("clients"), dict):
                    if best is None or int(state.get("seq", 0)) > int(best.get("seq", 0)):
                        best = state
            if best is None:
                # Письма есть, но ни одно не читается: НЕ начинаем с нуля молча.
                raise StorageError("В папке состояния есть письма, но ни одно не читается")
            return _validate(best)
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError(f"Ошибка чтения состояния: {type(exc).__name__}: {exc}") from exc
        finally:
            self._logout(mail)

    def save(self, state):
        state["seq"] = int(state.get("seq", 0)) + 1
        msg = EmailMessage()
        msg["From"] = self.login
        msg["To"] = self.login
        msg["Subject"] = SUBJECT
        msg["Date"] = formatdate(localtime=True)
        # Уникальный Message-ID обязателен: Gmail выбрасывает письма-дубликаты.
        msg["Message-ID"] = make_msgid(domain="maxorders.local")
        msg.set_content(json.dumps(state, ensure_ascii=False, indent=1), charset="utf-8")

        mail = self._connect()
        try:
            self._select(mail)
            old_uids = self._uids(mail)
            typ, data = mail.append(
                f'"{self.folder}"', "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes()
            )
            if typ != "OK":
                raise StorageError(f"Не удалось сохранить состояние: {data}")
            # Убеждаемся, что новое письмо реально появилось.
            self._select(mail)
            if len(self._uids(mail)) <= len(old_uids):
                raise StorageError("Состояние не сохранилось (письмо не появилось в папке)")
            try:
                self._delete_old(mail, old_uids)
            except Exception as exc:  # чистка необязательна: load() берёт письмо с большим seq
                print("Предупреждение: не удалось удалить старое состояние: " + type(exc).__name__)
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError(f"Ошибка записи состояния: {type(exc).__name__}: {exc}") from exc
        finally:
            self._logout(mail)

    def _trash_folder(self, mail):
        """Имя папки «Корзина» (у Gmail зависит от языка), ищем по признаку \\Trash."""
        typ, data = mail.list()
        if typ != "OK":
            return None
        for item in data or []:
            line = item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)
            if "\\Trash" in line:
                found = re.search(r'"([^"]+)"\s*$', line) or re.search(r"(\S+)\s*$", line)
                if found:
                    return found.group(1)
        return None

    def _delete_old(self, mail, old_uids):
        """Удаляет старые письма состояния.

        В Gmail «удалить + expunge» внутри ярлыка лишь снимает ярлык, а письмо
        остаётся в «Все письма». Поэтому сначала копируем его в Корзину (там оно
        само сотрётся через 30 дней), и только потом снимаем с нашей папки.
        """
        if not old_uids:
            return
        uid_set = b",".join(old_uids).decode()
        if "gmail" in self.server.lower() or "google" in self.server.lower():
            trash = self._trash_folder(mail) or "[Gmail]/Trash"
            try:
                mail.uid("copy", uid_set, f'"{trash}"')
            except Exception:
                pass
        mail.uid("store", uid_set, "+FLAGS", "(\\Deleted)")
        mail.expunge()

    @staticmethod
    def _logout(mail):
        try:
            mail.logout()
        except Exception:
            pass


def get_storage(config):
    """Выбирает хранилище: по умолчанию почта, STATE_BACKEND=file — файл state.json."""
    if (os.getenv("STATE_BACKEND") or "").strip().lower() == "file":
        return FileStorage(os.getenv("STATE_FILE") or "state.json")
    return MailboxStorage(
        config["email_login"],
        config["email_password"],
        config.get("imap_server") or "imap.gmail.com",
    )


def load_state(config):
    return get_storage(config).load()


def save_state(config, state):
    get_storage(config).save(state)
