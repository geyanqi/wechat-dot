import hashlib
import unittest
from unittest.mock import Mock, call, patch

from wechat_dot.bot import APIError, Bowxt, OpenAI, process_next


def incoming(attempt=1, **message_changes):
    message = {
        "seq": 12, "chat_id": 7, "chat_type": "group", "direction": "incoming",
        "message_type": "text", "is_at_me": True, "content": "测试内容",
    }
    return {"deliveries": [{
        "message": {**message, **message_changes}, "lease_token": "lease", "attempt": attempt,
    }]}


REPLY_ID = hashlib.sha256(b"wechat-dot:12").hexdigest()


def outgoing(status):
    return {"message": {"chat_id": 7, "seq": 18, "delivery_status": status, "client_id": REPLY_ID}}


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.bowxt = Bowxt("http://bowxt:8787", "wechat-dot")
        self.bowxt.api.request = Mock()
        self.model = Mock()
        self.model.reply.return_value = "机器人回复"

    def test_optional_gateway_token_is_sent_only_to_bowxt(self):
        bowxt = Bowxt("https://gateway.example", "wechat-dot", proxy_token="proxy-secret")
        self.assertEqual(bowxt.api.headers, {
            "X-Bowxt-Agent": "wechat-dot", "Authorization": "Bearer proxy-secret",
        })
        self.assertEqual(OpenAI("model-secret", "gpt-4.1-mini").api.headers, {
            "Authorization": "Bearer model-secret",
        })

    @patch("wechat_dot.bot.time.sleep")
    def test_claim_reply_wait_for_send_and_ack_same_group(self, sleep):
        self.bowxt.api.request.side_effect = [incoming(), outgoing("pending"), outgoing("sent"), {}]
        process_next(self.bowxt, self.model, 7, send_enabled=True)

        self.model.reply.assert_called_once_with("测试内容")
        self.assertEqual(self.bowxt.api.request.call_args_list, [
            call("/api/agents/wechat-dot/claim", {
                "chat_ids": [7], "limit": 1, "timeout": 15, "lease_seconds": 120,
                "require_at_me": True, "replay_existing": False,
            }, timeout=25),
            call("/api/chats/7/messages", {"text": "机器人回复", "client_id": REPLY_ID}),
            call("/api/messages/18", timeout=5),
            call("/api/agents/wechat-dot/deliveries/12/ack", {"lease_token": "lease"}),
        ])
        sleep.assert_called_once_with(1)

    def test_filters_wrong_group_non_mentions_and_own_messages(self):
        for changes in ({"chat_id": 9}, {"is_at_me": False}, {"direction": "outgoing"},
                        {"chat_type": "contact"}, {"message_type": "image"}, {"content": "  "}):
            with self.subTest(changes=changes):
                self.bowxt.api.request.reset_mock()
                self.bowxt.api.request.side_effect = [incoming(**changes), {}]
                process_next(self.bowxt, self.model, 7, send_enabled=True)
                self.model.reply.assert_not_called()
                self.assertEqual(self.bowxt.api.request.call_count, 2)
                self.bowxt.api.request.assert_called_with(
                    "/api/agents/wechat-dot/deliveries/12/ack", {"lease_token": "lease"},
                )

    def test_preview_does_not_send(self):
        self.bowxt.api.request.side_effect = [incoming(), {}]
        process_next(self.bowxt, self.model, 7, send_enabled=False)
        self.model.reply.assert_called_once_with("测试内容")
        self.assertEqual(self.bowxt.api.request.call_count, 2)
        self.bowxt.api.request.assert_called_with(
            "/api/agents/wechat-dot/deliveries/12/ack", {"lease_token": "lease"},
        )

    def test_transient_error_gets_nack_and_attempt_limit_gets_ack(self):
        self.model.reply.side_effect = APIError("OpenAI: HTTP 503")
        for attempt, action in ((1, "nack"), (3, "ack")):
            with self.subTest(attempt=attempt), self.assertLogs(level="WARNING"):
                if attempt > 1:
                    self.bowxt.api.request.side_effect = [incoming(attempt=attempt), {"messages": []}, {}]
                else:
                    self.bowxt.api.request.side_effect = [incoming(attempt=attempt), {}]
                process_next(self.bowxt, self.model, 7, send_enabled=True)
                self.assertTrue(self.bowxt.api.request.call_args.args[0].endswith("/" + action))

    def test_reclaims_existing_reply_without_generating_or_sending_again(self):
        self.bowxt.api.request.side_effect = [
            incoming(attempt=2), {"messages": [outgoing("sent")["message"]]}, {},
        ]
        process_next(self.bowxt, self.model, 7, send_enabled=True)
        self.model.reply.assert_not_called()
        self.assertEqual(self.bowxt.api.request.call_args_list, [
            call("/api/agents/wechat-dot/claim", {
                "chat_ids": [7], "limit": 1, "timeout": 15, "lease_seconds": 120,
                "require_at_me": True, "replay_existing": False,
            }, timeout=25),
            call("/api/chats/7/messages?after=12&limit=200", timeout=3),
            call("/api/agents/wechat-dot/deliveries/12/ack", {"lease_token": "lease"}),
        ])

    def test_uncertain_send_is_not_repeated(self):
        self.bowxt.api.request.side_effect = [incoming(), outgoing("unverified"), {}]
        with self.assertLogs(level="WARNING"):
            process_next(self.bowxt, self.model, 7, send_enabled=True)
        self.assertEqual(self.bowxt.api.request.call_count, 3)
        self.bowxt.api.request.assert_called_with(
            "/api/agents/wechat-dot/deliveries/12/ack", {"lease_token": "lease"},
        )

    def test_group_id_must_point_to_enabled_group(self):
        self.bowxt.api.request.return_value = {"chats": [
            {"id": 7, "chat_type": "group", "enabled": True},
            {"id": 8, "chat_type": "contact", "enabled": True},
            {"id": 9, "chat_type": "group", "enabled": False},
        ]}
        self.bowxt.require_group(7)
        for chat_id in (8, 9, 10):
            with self.subTest(chat_id=chat_id), self.assertRaises(ValueError):
                self.bowxt.require_group(chat_id)


class ModelTest(unittest.TestCase):
    def test_only_message_text_is_sent_and_output_is_bounded(self):
        model = OpenAI("mock-key", "gpt-4.1-mini")
        model.api.request = Mock(return_value={
            "choices": [{"message": {"content": " " + ("答" * 700) + " "}}],
        })
        result = model.reply("问" * 4000)
        self.assertEqual(len(result), 600)
        path, payload = model.api.request.call_args.args
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "问" * 3000})
        self.assertIs(payload["store"], False)
        self.assertNotIn("tools", payload)


if __name__ == "__main__":
    unittest.main()
