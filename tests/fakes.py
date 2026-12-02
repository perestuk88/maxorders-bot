# Поддельные IMAP-сервер и MAX API для тестов: настоящие пароли и сеть не нужны.
import email as _email
from email.message import EmailMessage

from storage import MailboxStorage


class FakeServer:
    """Почтовый «сервер» в памяти: папки с письмами. Ведёт себя как Gmail:
    письмо с повторным Message-ID при APPEND молча отбрасывается."""

    def __init__(self, gmail=True):
        self.folders = {"INBOX": [], "[Gmail]/Trash": []}
        self.next_uid = 1
        self.seen_message_ids = set()  # «Все письма» Gmail: сюда письма попадают навсегда
        self.gmail = gmail
        self.fail_login = False
        self.fail_append = False
        self.break_state_bodies = False

    def add_inbox(self, raw, unseen=True):
        self._add("INBOX", raw, set() if unseen else {"\\Seen"})

    def _add(self, folder, raw, flags):
        self.folders[folder].append({"uid": self.next_uid, "raw": raw, "flags": set(flags)})
        self.next_uid += 1

    def inbox_flags(self):
        return [set(m["flags"]) for m in self.folders["INBOX"]]


class FakeImap:
    def __init__(self, server, timeout=None):
        self.s = server
        self.current = None

    def login(self, login, password):
        if self.s.fail_login:
            raise OSError("login failed")
        return "OK", [b"ok"]

    def logout(self):
        return "BYE", [b""]

    @staticmethod
    def _name(name):
        return name.strip('"')

    def select(self, name):
        name = self._name(name)
        if name not in self.s.folders:
            return "NO", [b"[NONEXISTENT] Unknown Mailbox"]
        self.current = name
        return "OK", [b"1"]

    def create(self, name):
        name = self._name(name)
        if name in self.s.folders:
            return "NO", [b"[ALREADYEXISTS] Duplicate folder name"]
        self.s.folders[name] = []
        return "OK", [b"created"]

    def list(self):
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
        ]

    def _items(self):
        return self.s.folders[self.current]

    def _find(self, uid):
        for m in self._items():
            if m["uid"] == int(uid):
                return m

    def search(self, charset, criterion):
        items = self._items()
        if criterion == "UNSEEN":
            ids = [m["uid"] for m in items if "\\Seen" not in m["flags"]]
        else:
            ids = [m["uid"] for m in items]
        return "OK", [b" ".join(str(i).encode() for i in ids)]

    def fetch(self, uid, what):
        m = self._find(uid)
        raw = m["raw"]
        if self.current != "INBOX" and self.s.break_state_bodies:
            raw = b"not an email at all"
        return "OK", [(b"1 (BODY[] {%d}" % len(raw), raw), b")"]

    def store(self, uid, op, flags):
        m = self._find(uid)
        for f in flags.strip("()").split():
            m["flags"].add(f)
        return "OK", [b""]

    def append(self, folder, flags, date, raw):
        folder = self._name(folder)
        if self.s.fail_append:
            return "NO", [b"quota"]
        mid = _email.message_from_bytes(raw).get("Message-ID")
        if self.s.gmail and mid in self.s.seen_message_ids:
            return "OK", [b"deduplicated"]  # Gmail «съел» дубликат
        self.s.seen_message_ids.add(mid)
        self.s._add(folder, raw, {"\\Seen"})
        return "OK", [b"appended"]

    def uid(self, command, *args):
        command = command.lower()
        if command == "search":
            return self.search(*args)
        if command == "fetch":
            return self.fetch(*args)
        if command == "store":
            uids, op, flags = args
            for u in uids.split(","):
                self.store(u, op, flags)
            return "OK", [b""]
        if command == "copy":
            uids, dest = args
            dest = self._name(dest)
            for u in uids.split(","):
                self.s._add(dest, self._find(u)["raw"], set())
            return "OK", [b"copied"]
        raise AssertionError("неизвестная команда " + command)

    def expunge(self):
        self.s.folders[self.current] = [
            m for m in self._items() if "\\Deleted" not in m["flags"]
        ]
        return "OK", [b""]


def make_storage(server):
    return MailboxStorage("box@example.com", "pw", "imap.gmail.com", imap_class=lambda host, timeout=None: FakeImap(server))


def make_order_mail(subject, body="Информация о заказчике\nИмя: Анна\nТелефон: +7 900 111-22-33\n\nЗаказ №1\nИтого к оплате: 100 р.",
                    sender="noreply@example.ru"):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = "box@example.com"
    msg.set_content(body)
    return msg.as_bytes()


class FakeMaxApi:
    """Подделка get_updates: отдаёт заготовленные события и помнит, какой marker просили."""

    def __init__(self, updates=None):
        self.queue = list(updates or [])
        self.markers_asked = []
        self.counter = 100
        self.fail = False

    def push(self, *updates):
        self.queue.extend(updates)

    def get_updates(self, marker):
        if self.fail:
            raise RuntimeError("MAX недоступен")
        self.markers_asked.append(marker)
        # как у MAX: события с номером >= marker; при marker=None — всё накопленное
        start = marker if marker is not None else 0
        result = [u for u in self.queue if u["_n"] >= start]
        return [{k: v for k, v in u.items() if k != "_n"} for u in result], (
            (max(u["_n"] for u in self.queue) + 1) if self.queue else marker
        )

    def event(self, update):
        self.counter += 1
        update = dict(update)
        update["_n"] = self.counter
        self.queue.append(update)


def started(user_id, chat_id=None, payload=None):
    return {"update_type": "bot_started", "timestamp": 1, "chat_id": chat_id or user_id + 1000,
            "user": {"user_id": user_id, "name": "Тест"}, "payload": payload}


def said(user_id, text, chat_id=None):
    return {"update_type": "message_created", "timestamp": 1,
            "message": {"sender": {"user_id": user_id, "is_bot": False},
                        "recipient": {"chat_id": chat_id or user_id + 1000, "chat_type": "dialog", "user_id": 1},
                        "body": {"mid": "m", "seq": 1, "text": text}}}


class FakeMessenger:
    """Запоминает, кому и что «отправили»."""

    def __init__(self, fail_for=None, transient_for=None):
        self.sent = []
        self.fail_for = set(fail_for or [])  # permanent
        self.transient_for = set(transient_for or [])

    def send(self, user_id, text):
        if user_id in self.transient_for:
            return "transient"
        if user_id in self.fail_for:
            return "permanent"
        self.sent.append((user_id, text))
        return "ok"

    def to(self, user_id):
        return [t for u, t in self.sent if u == user_id]
