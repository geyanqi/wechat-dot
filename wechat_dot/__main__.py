import argparse
import logging
import os
import re
import time
from urllib.parse import urlsplit

from .bot import APIError, Bowxt, OpenAI, process_next


LOG = logging.getLogger("wechat_dot")


def main():
    parser = argparse.ArgumentParser(description="Reply to mentions in one Bowxt group")
    parser.add_argument("--check-openai", action="store_true", help="only test OpenAI with a synthetic message")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        parser.error("OPENAI_API_KEY is required")
    model = OpenAI(key, os.environ.get("OPENAI_MODEL", "").strip() or "gpt-4.1-mini")
    if options.check_openai:
        try:
            model.reply("这是连通性测试。请回复 OK。")
        except APIError as exc:
            parser.exit(1, f"{exc}\n")
        LOG.info("OpenAI smoke test passed")
        return

    chat = os.environ.get("WECHAT_CHAT_ID", "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,17}", chat):
        parser.error("WECHAT_CHAT_ID must be a positive integer")
    chat_id = int(chat)

    send = os.environ.get("WECHAT_SEND_ENABLED", "false").strip().lower()
    if send not in ("false", "true"):
        parser.error("WECHAT_SEND_ENABLED must be true or false")

    consumer = os.environ.get("BOWXT_CONSUMER", "wechat-dot")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", consumer):
        parser.error("BOWXT_CONSUMER must contain 1–64 letters, digits, underscores or hyphens")

    base_url = os.environ.get("BOWXT_BASE_URL", "http://127.0.0.1:8787")
    try:
        base = urlsplit(base_url)
        if (base.scheme not in ("http", "https") or not base.hostname or base.username is not None
                or base.query or base.fragment):
            raise ValueError
    except ValueError:
        parser.error("BOWXT_BASE_URL must be an HTTP(S) URL without credentials, query or fragment")

    proxy_token = os.environ.get("BOWXT_PROXY_TOKEN", "").strip()
    if proxy_token and base.scheme != "https":
        parser.error("BOWXT_PROXY_TOKEN requires an HTTPS BOWXT_BASE_URL")

    bowxt = Bowxt(base_url, consumer, proxy_token=proxy_token)
    group_verified = False
    try:
        while True:
            try:
                if not group_verified:
                    bowxt.require_group(chat_id)
                    group_verified = True
                    LOG.info("worker started send_enabled=%s", send)
                process_next(bowxt, model, chat_id, send_enabled=(send == "true"))
            except APIError as exc:
                LOG.warning("%s", exc)
                time.sleep(5)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except KeyboardInterrupt:
        LOG.info("worker stopped")


if __name__ == "__main__":
    main()
