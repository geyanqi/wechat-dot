import hashlib
import json
import logging
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


LOG = logging.getLogger(__name__)
OPENAI_URL = "https://api.openai.com"
INSTRUCTIONS = (
    "你是普通微信群里的文本助手。根据群成员发来的这条消息，简洁、友善地回复。"
    "只输出要发回群里的正文。不要假装执行操作、访问系统或知道其他群消息。"
)


class APIError(RuntimeError):
    """An HTTP or protocol error without response body or credentials."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class JSONClient:
    def __init__(self, name, base_url, headers):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self.opener = build_opener(NoRedirect())

    def request(self, path, body=None, *, timeout=10):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json", **self.headers},
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as exc:
            exc.close()
            raise APIError(f"{self.name}: HTTP {exc.code}") from None
        except (URLError, OSError, ValueError) as exc:
            raise APIError(f"{self.name}: {type(exc).__name__}") from None
        if not isinstance(result, dict):
            raise APIError(f"{self.name}: expected a JSON object")
        return result


class OpenAI:
    def __init__(self, key, model):
        self.api = JSONClient("OpenAI", OPENAI_URL, {"Authorization": f"Bearer {key}"})
        self.model = model

    def reply(self, text):
        result = self.api.request("/v1/chat/completions", {
            "model": self.model,
            "messages": [
                {"role": "developer", "content": INSTRUCTIONS},
                {"role": "user", "content": text[:3000]},
            ],
            "max_completion_tokens": 320,
            "store": False,
        }, timeout=25)
        try:
            reply = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise APIError("OpenAI: missing reply") from None
        if not isinstance(reply, str) or not reply.strip():
            raise APIError("OpenAI: empty reply")
        return reply.strip()[:600]


@dataclass(frozen=True)
class Delivery:
    message: dict
    lease_token: str
    attempt: int

    @property
    def seq(self):
        return self.message["seq"]


class Bowxt:
    def __init__(self, base_url, consumer, *, proxy_token=""):
        headers = {"X-Bowxt-Agent": consumer}
        if proxy_token:
            headers["Authorization"] = f"Bearer {proxy_token}"
        self.api = JSONClient("Bowxt", base_url, headers)
        self.consumer = consumer
        self.agent_path = f"/api/agents/{consumer}"

    def require_group(self, chat_id):
        response = self.api.request("/api/chats")
        chats = response.get("chats")
        if not isinstance(chats, list):
            raise APIError("Bowxt: missing chats")
        if not any(chat.get("id") == chat_id and chat.get("chat_type") == "group"
                   and chat.get("enabled") for chat in chats if isinstance(chat, dict)):
            raise ValueError("WECHAT_CHAT_ID must identify an enabled Bowxt group")

    def claim(self, chat_id):
        response = self.api.request(f"{self.agent_path}/claim", {
            "chat_ids": [chat_id],
            "limit": 1,
            "timeout": 15,
            "lease_seconds": 120,
            "require_at_me": True,
            "replay_existing": False,
        }, timeout=25)
        deliveries = response.get("deliveries")
        if deliveries == []:
            return None
        try:
            if len(deliveries) != 1:
                raise ValueError
            item = deliveries[0]
            message, token, attempt = item["message"], item["lease_token"], item["attempt"]
            if type(message["seq"]) is not int or type(attempt) is not int:
                raise ValueError
            if not isinstance(token, str) or not token:
                raise ValueError
        except (KeyError, IndexError, TypeError, ValueError):
            raise APIError("Bowxt: invalid delivery") from None
        return Delivery(message, token, attempt)

    def finish(self, delivery, *, retry=False):
        path = f"{self.agent_path}/deliveries/{delivery.seq}"
        body = {"lease_token": delivery.lease_token}
        if retry:
            self.api.request(path + "/nack", {**body, "error": "retryable worker error", "retry_delay": 10})
        else:
            self.api.request(path + "/ack", body)

    def client_id(self, delivery):
        return hashlib.sha256(f"{self.consumer}:{delivery.seq}".encode()).hexdigest()

    def find_reply(self, delivery, chat_id):
        """Recover an already enqueued reply before asking the model again."""
        cursor = delivery.seq
        limit = 200
        client_id = self.client_id(delivery)
        for _ in range(5):
            result = self.api.request(f"/api/chats/{chat_id}/messages?after={cursor}&limit={limit}", timeout=3)
            messages = result.get("messages")
            if not isinstance(messages, list) or any(not isinstance(item, dict) for item in messages):
                raise APIError("Bowxt: invalid chat messages")
            for message in messages:
                if message.get("client_id") == client_id:
                    return self._outgoing({"message": message}, chat_id)
            if len(messages) < limit:
                return None
            next_cursor = messages[-1].get("seq")
            if type(next_cursor) is not int or next_cursor <= cursor:
                raise APIError("Bowxt: invalid message cursor")
            cursor = next_cursor
        raise APIError("Bowxt: unable to recover previous reply within search limit")

    def send(self, delivery, chat_id, text):
        queued = self.api.request(f"/api/chats/{chat_id}/messages", {
            "text": text,
            "client_id": self.client_id(delivery),
        })
        return self._outgoing(queued, chat_id)

    def wait_for_reply(self, outgoing, chat_id):
        deadline = time.monotonic() + 35
        while outgoing.get("delivery_status") == "pending" and time.monotonic() < deadline:
            time.sleep(1)
            result = self.api.request(f"/api/messages/{outgoing['seq']}", timeout=5)
            outgoing = self._outgoing(result, chat_id)
        status = outgoing.get("delivery_status")
        if status not in ("sent", "unverified", "failed"):
            raise APIError("Bowxt: reply not confirmed yet")
        return status

    @staticmethod
    def _outgoing(result, chat_id):
        message = result.get("message")
        if (not isinstance(message, dict) or message.get("chat_id") != chat_id
                or type(message.get("seq")) is not int):
            raise APIError("Bowxt: invalid outgoing message")
        return message


def process_next(bowxt, model, chat_id, *, send_enabled):
    delivery = bowxt.claim(chat_id)
    if delivery is None:
        return

    message = delivery.message
    text = message.get("content")
    if (message.get("chat_id") != chat_id or message.get("chat_type") != "group"
            or message.get("direction") != "incoming" or message.get("message_type") != "text"
            or message.get("is_at_me") is not True or not isinstance(text, str) or not text.strip()):
        bowxt.finish(delivery)
        return

    try:
        outgoing = bowxt.find_reply(delivery, chat_id) if send_enabled and delivery.attempt > 1 else None
        if outgoing is None:
            reply = model.reply(text.strip())
            if send_enabled:
                outgoing = bowxt.send(delivery, chat_id, reply)
        status = bowxt.wait_for_reply(outgoing, chat_id) if outgoing is not None else "preview"
    except APIError as exc:
        should_retry = delivery.attempt < 3
        LOG.warning("source_seq=%d retry=%s %s", delivery.seq, should_retry, exc)
        bowxt.finish(delivery, retry=should_retry)
        return

    # A failed or uncertain send is terminal. Retrying could produce a duplicate
    # if WeChat accepted the message but the bridge could not see the UI echo.
    log = LOG.info if status in ("sent", "preview") else LOG.warning
    log("source_seq=%d reply_status=%s", delivery.seq, status)
    bowxt.finish(delivery)
