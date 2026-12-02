# bot.py — диалог с клиентами в MAX: «Старт», адрес сайта, /list, /stop, /help.
#
# Здесь только логика: бот получает события (updates) и копит ответы в списке
# replies, а менять состояние (клиентов) — прямо в словаре state.
# Отправку ответов и сохранение состояния делает cloud_check.py.

import html

from domains import display_domain, is_blocked, parse_user_domain

DEFAULT_BOT_USERNAME = "se15246068_bot"
MAX_SITES_PER_USER = 10
MAX_TOTAL_SITES = 5000
PAGE_LIMIT = 100


def _b(text):
    return "<b>" + html.escape(text) + "</b>"


class Bot:
    def __init__(self, state, inbox, owner_id=None, bot_username=DEFAULT_BOT_USERNAME):
        self.state = state
        self.inbox = inbox
        self.owner_id = int(owner_id) if str(owner_id or "").isdigit() else None
        self.bot_username = bot_username
        self.replies = []  # [(user_id, текст)]
        self.owner_notes = []  # уведомления владельцу о новых подключениях
        self.changed = False

    # --- тексты ----------------------------------------------------------------

    def _greeting(self):
        return (
            "Привет! 👋 Я присылаю заказы с вашего сайта прямо в MAX.\n\n"
            "Пришлите адрес вашего сайта, например: <code>mysite.ru</code>"
        )

    def _help(self):
        return (
            "Я присылаю заказы с вашего сайта в MAX.\n\n"
            "Чтобы подключить сайт, просто пришлите его адрес, например <code>mysite.ru</code>.\n\n"
            "/list — мои сайты\n"
            "/stop <i>адрес</i> — отключить сайт\n"
            "/stop — отключить все сайты\n"
            "/help — эта подсказка"
        )

    def _connected(self, domain):
        return (
            f"✅ Готово! Сайт {_b(display_domain(domain))} подключён.\n\n"
            "Осталось одно: в настройках сайта добавьте адрес "
            f"<code>{html.escape(self.inbox)}</code> в получатели писем о новых заказах "
            "(туда, куда сайт сейчас присылает уведомления). "
            "Если не получается, напишите тому, кто делает ваш сайт.\n\n"
            "Первый заказ придёт сюда в течение примерно 10 минут после оформления.\n\n"
            "/list — мои сайты, /stop — отключить"
        )

    # --- работа со списком клиентов ---------------------------------------------

    def _user_domains(self, user_id):
        return sorted(d for d, users in self.state["clients"].items() if user_id in users)

    def _reply(self, user_id, text):
        self.replies.append((user_id, text))

    def _bind(self, user_id, chat_id, domain):
        clients = self.state["clients"]
        if is_blocked(domain):
            self._reply(
                user_id,
                "Этот адрес подключить нельзя: это не адрес сайта с заказами. "
                "Пришлите адрес именно вашего сайта, например <code>mysite.ru</code>.",
            )
            return
        users = clients.get(domain, [])
        if user_id in users:
            self._reply(user_id, f"Сайт {_b(display_domain(domain))} уже подключён ✅\n\n/list — мои сайты")
            return
        if len(self._user_domains(user_id)) >= MAX_SITES_PER_USER:
            self._reply(user_id, f"Можно подключить не больше {MAX_SITES_PER_USER} сайтов. Отключите ненужные: /stop")
            return
        if sum(len(u) for u in clients.values()) >= MAX_TOTAL_SITES:
            self._reply(user_id, "Сейчас новые подключения недоступны. Попробуйте позже.")
            return
        clients.setdefault(domain, []).append(user_id)
        if chat_id:
            self.state["users"][str(user_id)] = {"chat_id": chat_id}
        self.changed = True
        self._reply(user_id, self._connected(domain))
        if self.owner_id and user_id != self.owner_id:
            self.owner_notes.append(
                f"🔔 Новое подключение: {html.escape(display_domain(domain))} ← пользователь {user_id}"
            )

    def _unbind(self, user_id, arg):
        clients = self.state["clients"]
        if arg:
            domain = parse_user_domain(arg)
            if not domain or user_id not in clients.get(domain, []):
                self._reply(user_id, "Такого сайта у вас нет. Посмотреть список: /list")
                return
            targets = [domain]
        else:
            targets = self._user_domains(user_id)
            if not targets:
                self._reply(user_id, "У вас нет подключённых сайтов.")
                return
        for domain in targets:
            clients[domain].remove(user_id)
            if not clients[domain]:
                del clients[domain]
        if not self._user_domains(user_id):
            self.state["users"].pop(str(user_id), None)
        self.changed = True
        names = ", ".join(display_domain(d) for d in targets)
        self._reply(user_id, f"Отключил: {html.escape(names)}. Заказы больше сюда не приходят.")

    def _list(self, user_id):
        domains = self._user_domains(user_id)
        if not domains:
            self._reply(user_id, "У вас пока нет подключённых сайтов. Пришлите адрес сайта, например <code>mysite.ru</code>")
            return
        lines = "\n".join("• " + html.escape(display_domain(d)) for d in domains)
        self._reply(user_id, "Ваши сайты:\n" + lines + "\n\nОтключить: /stop <i>адрес</i>")

    def _clients(self, user_id):
        clients = self.state["clients"]
        people = {u for users in clients.values() for u in users}
        lines = [f"Сайтов: {len(clients)}, клиентов: {len(people)}"]
        lines += [f"• {html.escape(display_domain(d))}: {len(u)}" for d, u in sorted(clients.items())]
        self._reply(user_id, "\n".join(lines))

    # --- разбор событий -----------------------------------------------------------

    def handle(self, update):
        kind = update.get("update_type")
        if kind == "bot_started":
            user = update.get("user") or {}
            self._on_start(user.get("user_id"), update.get("chat_id"), update.get("payload"))
        elif kind == "message_created":
            message = update.get("message") or {}
            sender = message.get("sender") or {}
            recipient = message.get("recipient") or {}
            if sender.get("is_bot"):
                return
            if recipient.get("chat_type") not in (None, "dialog"):
                return  # группы и каналы нам не нужны
            text = ((message.get("body") or {}).get("text") or "").strip()
            self._on_text(sender.get("user_id"), recipient.get("chat_id"), text)

    def _on_start(self, user_id, chat_id, payload):
        if not isinstance(user_id, int):
            return
        domain = parse_user_domain(payload) if payload else None
        if domain:
            self._bind(user_id, chat_id, domain)
            return
        text = self._greeting()
        if payload:
            text = "Не понял адрес из ссылки 🤔\n\n" + text
        self._reply(user_id, text)

    def _on_text(self, user_id, chat_id, text):
        if not isinstance(user_id, int) or not text:
            return
        low = text.lower()
        command, _, arg = text.partition(" ")
        command = command.lower().split("@")[0]
        arg = arg.strip()

        if command in ("/start", "/старт"):
            self._on_start(user_id, chat_id, arg or None)
        elif command in ("/list", "/список") or low in ("список", "мои сайты"):
            self._list(user_id)
        elif command in ("/stop", "/стоп") or low in ("стоп", "отключить"):
            self._unbind(user_id, arg)
        elif command in ("/help", "/помощь") or low in ("помощь", "help"):
            self._reply(user_id, self._help())
        elif command == "/clients" and self.owner_id == user_id:
            self._clients(user_id)
        else:
            domain = parse_user_domain(text)
            if domain:
                self._bind(user_id, chat_id, domain)
            else:
                self._reply(user_id, "Не понял 🤔 Пришлите адрес сайта, например <code>mysite.ru</code>.\n\n" + self._help())


def process_updates(state, api, bot, log=print):
    """Забирает новые события MAX и передаёт боту. Обновляет marker в state.

    api — объект с методом get_updates(marker) → (список, новый marker).
    Возвращает число обработанных событий.
    """
    marker = state.get("marker")
    total = 0
    for _ in range(20):  # страховка от бесконечного цикла
        updates, new_marker = api.get_updates(marker)
        for update in updates:
            try:
                bot.handle(update)
            except Exception as exc:  # одно «кривое» событие не должно ломать остальные
                log("Не удалось обработать событие: " + type(exc).__name__)
        total += len(updates)
        if new_marker is not None and new_marker != marker:
            marker = new_marker
            state["marker"] = marker
            bot.changed = True
        if len(updates) < PAGE_LIMIT:
            break
    return total
