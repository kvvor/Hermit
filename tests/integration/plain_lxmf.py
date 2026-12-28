"""An LXMF program that does not know Hermit. It uses only the official libraries.

    python plain_lxmf.py CONFIG_DIR IDENTITY_FILE PORT RECIPIENT TEXT STOP_FILE

It announces itself, sends one message as soon as the recipient is known, and prints everything
that it has received as JSON lines when STOP_FILE exists. It answers every question with the reply
fields of LXMF.
"""

import json
import sys
import time
from pathlib import Path

import LXMF
import RNS

_CONFIG = """
[reticulum]
  enable_transport = No
  share_instance = No
[logging]
  loglevel = 1
[interfaces]
  [[Hub]]
    type = TCPClientInterface
    enabled = yes
    target_host = 127.0.0.1
    target_port = {port}
"""


def main() -> None:
    config_dir, identity_file, port, recipient, text, stop_file = sys.argv[1:]
    config = Path(config_dir)
    config.mkdir(parents=True, exist_ok=True)
    (config / "config").write_text(_CONFIG.format(port=port), "utf-8")
    RNS.Reticulum(config_dir, loglevel=1)
    router = LXMF.LXMRouter(storagepath=str(config / "lxmf"))
    source = router.register_delivery_identity(
        RNS.Identity.from_file(identity_file), display_name="Other program"
    )
    received, questions = [], []

    def on_message(message: LXMF.LXMessage) -> None:
        content = message.content_as_string()
        received.append({"text": content, "fields": [str(field) for field in message.fields]})
        if content.endswith("?"):
            questions.append(message)

    router.register_delivery_callback(on_message)
    target, sent, announced_at = bytes.fromhex(recipient), False, 0.0
    while not Path(stop_file).exists():
        if time.monotonic() - announced_at > 5:
            router.announce(source.hash)
            RNS.Transport.request_path(target)
            announced_at = time.monotonic()
        identity = RNS.Identity.recall(target)
        if identity is not None and RNS.Transport.has_path(target) and not sent:
            destination = RNS.Destination(
                identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery"
            )
            router.handle_outbound(
                LXMF.LXMessage(destination, source, text, desired_method=LXMF.LXMessage.DIRECT)
            )
            sent = True
        while questions:
            question = questions.pop()
            answer = LXMF.LXMessage(
                question.source, source, "an answer", desired_method=LXMF.LXMessage.DIRECT
            )
            answer.fields[LXMF.FIELD_REPLY_TO] = question.hash
            answer.fields[LXMF.FIELD_REPLY_QUOTE] = b"a wrong quotation"
            router.handle_outbound(answer)
        time.sleep(0.1)
    for entry in received:
        print(json.dumps(entry), flush=True)
    RNS.exit(0)


if __name__ == "__main__":
    main()
