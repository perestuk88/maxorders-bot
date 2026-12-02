# Тесты многопользовательской версии. Запуск:  python -m unittest discover -s tests -v
# Настоящая почта и MAX не нужны: везде поддельные серверы (tests/fakes.py).
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cloud_check
from bot import Bot, process_updates
from domains import display_domain, match_registered, normalize_domain, order_domains, parse_user_domain
from storage import FileStorage, StorageError, empty_state
from tests.fakes import (
    FakeImap, FakeMaxApi, FakeMessenger, FakeServer, make_order_mail, make_storage, said, started,
)

INBOX = "shared@example.com"
OWNER = 88567094
ALICE, BOB = 111, 222
CONFIG = {
    "email_login": INBOX, "email_password": "pw", "imap_server": "imap.gmail.com",
    "max_token": "tok", "max_user_id": str(OWNER), "telegram_token": "", "telegram_chat_id": "",
    "owner_copy": False, "bot_username": "se15246068_bot",
}


def run_updates(state, api):
    bot = Bot(state, INBOX, owner_id=OWNER)
    process_updates(state, api, bot, log=lambda m: None)
    return bot


def texts(bot, user_id):
    return [t for u, t in bot.replies if u == user_id]


class DomainTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_domain("https://WWW.Example.RU/catalog/?a=1"), "example.ru")
        self.assertEqual(normalize_domain("bombabrands.ru/"), "bombabrands.ru")
        self.assertEqual(normalize_domain("developer8.ural-soft.info"), "developer8.ural-soft.info")
        self.assertIsNone(normalize_domain("привет"))
        self.assertIsNone(normalize_domain("user@mail.ru"))
        self.assertIsNone(normalize_domain("two words.ru"))

    def test_idn_both_ways(self):
        ascii_form = normalize_domain("Мой-Сайт.РФ")
        self.assertTrue(ascii_form.endswith(".xn--p1ai"))
        self.assertEqual(normalize_domain(ascii_form), ascii_form)
        self.assertEqual(display_domain(ascii_form), "мой-сайт.рф")

    def test_parse_user_domain(self):
        self.assertEqual(parse_user_domain("/start mysite.ru"), "mysite.ru")
        self.assertEqual(parse_user_domain("my-site_ru"), "my-site.ru")  # ссылка-приглашение без точки

    def test_subject_variants_from_real_mails(self):
        subjects = {
            "На сайте paulinidor.ru оформлен новый заказ": "paulinidor.ru",
            "На сайте www.f911.ru оформлен новый заказ": "f911.ru",
            "На сайте bombabrands.ru/ оформлен новый заказ": "bombabrands.ru",
            "FW: На сайте domtvoi96.ru оформлен новый заказ": "domtvoi96.ru",
            "На сайте developer8.ural-soft.info оформлен новый заказ": "developer8.ural-soft.info",
        }
        for subject, expected in subjects.items():
            levels = order_domains(subject, "support@ur66.ru", "")
            self.assertEqual(levels[0], [expected], subject)

    def test_fallbacks_sender_and_links(self):
        # в теме домена нет, но отправитель noreply@сайт
        levels = order_domains("Новый заказ", "noreply@shop.ru", "")
        self.assertEqual(match_registered(levels, {"shop.ru"}), ["shop.ru"])
        # ни тема, ни отправитель — только ссылка в тексте
        levels = order_domains("Заказ", "ural@blastcor.com", "see https://blastcor-ural.ru/store/x https://s4.uralcms.com/")
        self.assertEqual(match_registered(levels, {"blastcor-ural.ru"}), ["blastcor-ural.ru"])

    def test_buyer_email_in_body_is_not_a_site(self):
        levels = order_domains("Заказ", "x@y.com", "Ваш e-mail: buyer@othersite.ru")
        self.assertEqual(match_registered(levels, {"othersite.ru"}), [])

    def test_exact_match_only(self):
        levels = order_domains("На сайте shop.site.ru оформлен новый заказ", "", "")
        self.assertEqual(match_registered(levels, {"site.ru"}), [])


class BotTests(unittest.TestCase):
    def setUp(self):
        self.state = empty_state()
        self.api = FakeMaxApi()

    def test_start_greets(self):
        self.api.event(started(ALICE))
        bot = run_updates(self.state, self.api)
        self.assertIn("адрес вашего сайта", texts(bot, ALICE)[0])
        self.assertEqual(self.state["clients"], {})

    def test_domain_bind_and_instruction(self):
        self.api.event(said(ALICE, "https://www.MySite.ru/"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {"mysite.ru": [ALICE]})
        self.assertEqual(self.state["users"][str(ALICE)]["chat_id"], ALICE + 1000)
        reply = texts(bot, ALICE)[0]
        self.assertIn("mysite.ru", reply)
        self.assertIn(INBOX, reply)
        self.assertIn("10 минут", reply)
        self.assertTrue(bot.changed)
        self.assertEqual(len(bot.owner_notes), 1)  # владелец видит новое подключение

    def test_deep_link_bind(self):
        self.api.event(started(ALICE, payload="developer8.ural-soft.info"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {"developer8.ural-soft.info": [ALICE]})
        self.assertIn("подключён", texts(bot, ALICE)[0])

    def test_bad_deep_link_payload_falls_back_to_greeting(self):
        self.api.event(started(ALICE, payload="ref_123"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {})
        self.assertIn("Не понял адрес", texts(bot, ALICE)[0])

    def test_blocked_domain(self):
        self.api.event(said(ALICE, "mail.ru"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {})
        self.assertIn("нельзя", texts(bot, ALICE)[0])

    def test_list_stop_multi(self):
        for text in ("a.ru", "b.ru", "/list"):
            self.api.event(said(ALICE, text))
        self.api.event(said(BOB, "a.ru"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {"a.ru": [ALICE, BOB], "b.ru": [ALICE]})
        listing = texts(bot, ALICE)[-1]
        self.assertIn("a.ru", listing)
        self.assertIn("b.ru", listing)

        self.api.event(said(ALICE, "/stop a.ru"))
        run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {"a.ru": [BOB], "b.ru": [ALICE]})

        self.api.event(said(ALICE, "/stop"))
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {"a.ru": [BOB]})
        self.assertNotIn(str(ALICE), self.state["users"])
        self.assertIn("Отключил", texts(bot, ALICE)[-1])

    def test_stop_unknown_and_help_and_garbage(self):
        for text in ("/stop nothing.ru", "/help", "ляля"):
            self.api.event(said(ALICE, text))
        bot = run_updates(self.state, self.api)
        replies = texts(bot, ALICE)
        self.assertIn("Такого сайта нет", replies[0].replace("у вас ", ""))
        self.assertIn("/list", replies[1])
        self.assertIn("Не понял", replies[2])

    def test_ignores_bots_groups_and_other_updates(self):
        bot_msg = said(ALICE, "a.ru")
        bot_msg["message"]["sender"]["is_bot"] = True
        group = said(ALICE, "b.ru")
        group["message"]["recipient"]["chat_type"] = "chat"
        self.api.event(bot_msg)
        self.api.event(group)
        self.api.event({"update_type": "message_callback"})
        bot = run_updates(self.state, self.api)
        self.assertEqual(self.state["clients"], {})
        self.assertEqual(bot.replies, [])

    def test_clients_command_owner_only(self):
        self.api.event(said(ALICE, "a.ru"))
        self.api.event(said(ALICE, "/clients"))
        self.api.event(said(OWNER, "/clients"))
        bot = run_updates(self.state, self.api)
        self.assertIn("Не понял", texts(bot, ALICE)[-1])
        self.assertIn("Сайтов: 1", texts(bot, OWNER)[-1])

    def test_marker_stored_and_used(self):
        self.api.event(said(ALICE, "a.ru"))
        bot = run_updates(self.state, self.api)
        self.assertIsNotNone(self.state["marker"])
        n_replies = len(bot.replies)
        # второй запуск: события не повторяются
        bot2 = run_updates(self.state, self.api)
        self.assertEqual(bot2.replies, [])
        self.assertEqual(self.api.markers_asked[0], None)
        self.assertEqual(self.api.markers_asked[-1], self.state["marker"])
        self.assertEqual(n_replies, 1)


class StorageTests(unittest.TestCase):
    def test_empty_mailbox_creates_folder_and_returns_empty_state(self):
        server = FakeServer()
        state = make_storage(server).load()
        self.assertEqual(state["clients"], {})
        self.assertIn("MaxOrdersDB", server.folders)

    def test_save_load_roundtrip_and_cleanup(self):
        server = FakeServer()
        st = make_storage(server)
        state = st.load()
        state["clients"] = {"a.ru": [ALICE]}
        state["marker"] = 42
        st.save(state)
        state["clients"]["b.ru"] = [BOB]
        st.save(state)
        state["marker"] = 43
        st.save(state)  # три сохранения подряд: Gmail не должен считать письма дубликатами
        loaded = make_storage(server).load()
        self.assertEqual(loaded["clients"], {"a.ru": [ALICE], "b.ru": [BOB]})
        self.assertEqual(loaded["marker"], 43)
        self.assertEqual(len(server.folders["MaxOrdersDB"]), 1)  # остаётся одно письмо
        self.assertEqual(len(server.folders["[Gmail]/Trash"]), 2)  # два старых уехали в Корзину
        # почтовые «Входящие» не задеты
        self.assertEqual(server.folders["INBOX"], [])

    def test_load_picks_highest_seq_even_if_cleanup_failed(self):
        server = FakeServer()
        st = make_storage(server)
        state = st.load()
        state["marker"] = 1
        st.save(state)
        # имитируем неудалённое старое письмо: кладём в папку «устаревшее» состояние
        old = dict(empty_state(), seq=0, marker=999)
        raw = make_order_mail("x", json.dumps(old))
        server._add("MaxOrdersDB", raw, {"\\Seen"})
        self.assertEqual(st.load()["marker"], 1)

    def test_unreadable_state_is_error_not_reset(self):
        server = FakeServer()
        st = make_storage(server)
        st.save(st.load())
        server.break_state_bodies = True
        with self.assertRaises(StorageError):
            st.load()

    def test_login_failure_is_storage_error(self):
        server = FakeServer()
        server.fail_login = True
        with self.assertRaises(StorageError):
            make_storage(server).load()

    def test_append_failure_is_storage_error(self):
        server = FakeServer()
        st = make_storage(server)
        state = st.load()
        server.fail_append = True
        with self.assertRaises(StorageError):
            st.save(state)

    def test_file_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            fs = FileStorage(os.path.join(tmp, "state.json"))
            state = fs.load()
            state["clients"]["a.ru"] = [1]
            fs.save(state)
            self.assertEqual(fs.load()["clients"], {"a.ru": [1]})
            with open(fs.path, "w") as fh:
                fh.write("{broken")
            with self.assertRaises(StorageError):
                fs.load()


class MailRoutingTests(unittest.TestCase):
    def setUp(self):
        self.state = empty_state()
        self.state["clients"] = {"shop.ru": [ALICE, BOB], "solo.ru": [ALICE]}
        self.server = FakeServer()
        self.owner_msgs = []
        patcher = mock.patch.object(
            cloud_check, "send_to_owner",
            side_effect=lambda text, cfg: self.owner_msgs.append((text, dict(cfg))) or True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, messenger=None, config=None):
        messenger = messenger or FakeMessenger()
        mail = FakeImap(self.server)
        mail.select("INBOX")
        cloud_check.check_mail(mail, self.state, config or CONFIG, messenger)
        return messenger

    def test_order_goes_to_two_subscribers_and_is_marked_seen(self):
        self.server.add_inbox(make_order_mail("На сайте www.shop.ru оформлен новый заказ"))
        m = self.check()
        self.assertEqual([u for u, _ in m.sent], [ALICE, BOB])
        self.assertIn("Заказ №1", m.to(ALICE)[0])
        self.assertEqual(self.server.inbox_flags(), [{"\\Seen"}])
        self.assertEqual(self.owner_msgs, [])  # без OWNER_COPY владельцу ничего

    def test_only_matching_domain_gets_it(self):
        self.server.add_inbox(make_order_mail("На сайте solo.ru оформлен новый заказ"))
        m = self.check()
        self.assertEqual([u for u, _ in m.sent], [ALICE])

    def test_unmatched_goes_to_owner_with_note_and_is_marked_seen(self):
        self.server.add_inbox(make_order_mail("На сайте unknown.ru оформлен новый заказ"))
        m = self.check()
        self.assertEqual(m.sent, [])
        self.assertEqual(len(self.owner_msgs), 1)
        self.assertIn("Домен не привязан", self.owner_msgs[0][0])
        self.assertIn("unknown.ru", self.owner_msgs[0][0])
        self.assertEqual(self.server.inbox_flags(), [{"\\Seen"}])

    def test_unmatched_owner_failure_keeps_mail_unseen(self):
        self.server.add_inbox(make_order_mail("На сайте unknown.ru оформлен новый заказ"))
        with mock.patch.object(cloud_check, "send_to_owner", return_value=False):
            self.check()
        self.assertEqual(self.server.inbox_flags(), [set()])

    def test_non_order_mail_untouched(self):
        self.server.add_inbox(make_order_mail("Привет, как дела"))
        self.check()
        self.assertEqual(self.server.inbox_flags(), [set()])

    def test_owner_copy_skips_max_if_owner_is_subscriber(self):
        self.state["clients"]["owner.ru"] = [OWNER]
        self.server.add_inbox(make_order_mail("На сайте owner.ru оформлен новый заказ"))
        cfg = dict(CONFIG, owner_copy=True, telegram_token="t", telegram_chat_id="1")
        m = self.check(config=cfg)
        self.assertEqual([u for u, _ in m.sent], [OWNER])
        self.assertEqual(self.owner_msgs[0][1]["max_user_id"], "")  # копия только в Telegram

    def test_owner_copy_for_other_clients(self):
        self.server.add_inbox(make_order_mail("На сайте solo.ru оформлен новый заказ"))
        self.check(config=dict(CONFIG, owner_copy=True))
        self.assertEqual(self.owner_msgs[0][1]["max_user_id"], str(OWNER))

    def test_transient_failure_keeps_mail_unseen(self):
        self.server.add_inbox(make_order_mail("На сайте solo.ru оформлен новый заказ"))
        self.check(messenger=FakeMessenger(transient_for=[ALICE]))
        self.assertEqual(self.server.inbox_flags(), [set()])

    def test_partial_delivery_marks_seen(self):
        self.server.add_inbox(make_order_mail("На сайте shop.ru оформлен новый заказ"))
        m = self.check(messenger=FakeMessenger(transient_for=[BOB]))
        self.assertEqual([u for u, _ in m.sent], [ALICE])
        self.assertEqual(self.server.inbox_flags(), [{"\\Seen"}])

    def test_all_blocked_bot_notifies_owner_and_closes_mail(self):
        self.server.add_inbox(make_order_mail("На сайте solo.ru оформлен новый заказ"))
        self.check(messenger=FakeMessenger(fail_for=[ALICE]))
        self.assertIn("не доставлен", self.owner_msgs[0][0])
        self.assertEqual(self.server.inbox_flags(), [{"\\Seen"}])

    def test_mail_without_order_subject_is_ignored_even_if_sender_matches(self):
        self.server.add_inbox(make_order_mail("Новый заказ оформлен", sender="noreply@solo.ru"))
        # is_order_subject требует «оформлен новый заказ» — этого письма мы не трогаем
        m = self.check()
        self.assertEqual(m.sent, [])

    def test_domain_from_links_when_subject_unknown(self):
        body = "Заказ №5\nТовар: http://solo.ru/store/x/\nИтого: 5 р."
        self.server.add_inbox(make_order_mail("Магазин: оформлен новый заказ", body=body, sender="ural@x.com"))
        m = self.check()
        self.assertEqual([u for u, _ in m.sent], [ALICE])


class FullRunTests(unittest.TestCase):
    """Запуск целиком: состояние → события бота → почта."""

    def setUp(self):
        self.server = FakeServer()
        self.storage = make_storage(self.server)
        self.api = FakeMaxApi()
        self.messenger = FakeMessenger()
        self.owner_msgs = []
        p = mock.patch.object(
            cloud_check, "send_to_owner",
            side_effect=lambda text, cfg: self.owner_msgs.append(text) or True,
        )
        p.start()
        self.addCleanup(p.stop)
        self.connect = lambda login, pw, srv: self._imap_inbox()

    def _imap_inbox(self):
        mail = FakeImap(self.server)
        mail.select("INBOX")
        return mail

    def run_once(self, storage=None):
        return cloud_check.run(
            CONFIG, storage=storage or self.storage, api=self.api,
            messenger=self.messenger, connect=self.connect,
        )

    def test_scenario_bind_then_order(self):
        # 1) человек нажимает Старт по ссылке с адресом сайта
        self.api.event(started(ALICE, payload="developer8.ural-soft.info"))
        self.assertEqual(self.run_once(), 0)
        self.assertIn("подключён", self.messenger.to(ALICE)[0])
        saved = make_storage(self.server).load()
        self.assertEqual(saved["clients"], {"developer8.ural-soft.info": [ALICE]})
        self.assertIsNotNone(saved["marker"])

        # 2) приходит заказ — уходит Алисе, повторный запуск его не дублирует
        self.server.add_inbox(make_order_mail("На сайте developer8.ural-soft.info оформлен новый заказ"))
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.messenger.to(ALICE)), 2)
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.messenger.to(ALICE)), 2)
        # marker из хранилища, а не из памяти — событие Старт не повторилось
        self.assertEqual(self.api.markers_asked[-1], saved["marker"])

    def test_bind_happens_before_mail_in_same_run(self):
        self.server.add_inbox(make_order_mail("На сайте a.ru оформлен новый заказ"))
        self.api.event(said(ALICE, "a.ru"))
        self.run_once()
        kinds = [("reply" if "подключён" in t else "order") for _, t in self.messenger.sent if _ == ALICE]
        self.assertEqual(kinds, ["reply", "order"])  # сначала ответ на «a.ru», потом заказ уже по новой привязке

    def test_state_load_failure_aborts_everything(self):
        self.api.event(said(ALICE, "a.ru"))
        self.server.add_inbox(make_order_mail("На сайте a.ru оформлен новый заказ"))
        self.storage.save(self.storage.load())
        self.server.break_state_bodies = True
        self.assertEqual(self.run_once(), 1)
        self.assertEqual(self.messenger.sent, [])
        self.assertEqual(self.api.markers_asked, [])  # события вообще не запрашивали
        self.assertEqual(self.server.inbox_flags(), [set()])  # письмо не тронуто

    def test_state_save_failure_aborts_without_replies(self):
        self.api.event(said(ALICE, "a.ru"))
        self.storage.load()
        self.server.fail_append = True
        self.assertEqual(self.run_once(), 1)
        self.assertEqual(self.messenger.sent, [])

    def test_no_save_when_nothing_changed(self):
        self.run_once()
        count_before = len(self.server.seen_message_ids)
        self.run_once()
        self.assertEqual(len(self.server.seen_message_ids), count_before)

    def test_max_api_failure_does_not_block_mail(self):
        self.storage.save(dict(empty_state(), clients={"a.ru": [ALICE]}))
        self.api.fail = True
        self.server.add_inbox(make_order_mail("На сайте a.ru оформлен новый заказ"))
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.messenger.to(ALICE)), 1)

    def test_mail_login_failure_returns_error(self):
        def bad(*a):
            raise OSError("AUTHENTICATIONFAILED")
        self.connect = bad
        self.assertEqual(self.run_once(), 1)


class MessengerTests(unittest.TestCase):
    def test_pause_between_messages_and_classification(self):
        from send_max import MaxApiError
        sleeps = []
        calls = []

        def fake_send(text, token, user_id):
            calls.append(user_id)
            if user_id == 2:
                raise MaxApiError("MAX ответил 403", 403)
            if user_id == 3:
                raise MaxApiError("MAX ответил 500", 500)
            if user_id == 4:
                raise MaxApiError("MAX ответил 401", 401)

        m = cloud_check.Messenger(CONFIG, send=fake_send, sleep=sleeps.append)
        self.assertEqual([m.send(i, "x") for i in (1, 2, 3, 4)], ["ok", "permanent", "transient", "transient"])
        self.assertEqual(len(sleeps), 3)  # пауза перед каждым сообщением, кроме первого
        self.assertTrue(all(s >= 0.5 for s in sleeps))


if __name__ == "__main__":
    unittest.main()
