from tds_agent.telegram import TelegramGateway


def test_telegram_test_mode_redirects_all_destinations_to_saved_messages(tmp_path):
    gateway = TelegramGateway(
        client=None,
        bot="task-bot",
        group="task-group",
        workspace=tmp_path,
        test_mode=True,
    )

    assert gateway.entity("bot") == "me"
    assert gateway.entity("group") == "me"
    assert gateway.entity("saved") == "me"


async def test_gateway_sends_bot_answer_as_a_reply(tmp_path):
    class FakeClient:
        def __init__(self):
            self.sent = None

        async def send_message(self, entity, text, *, reply_to):
            self.sent = (entity, text, reply_to)
            return self.sent

    client = FakeClient()
    gateway = TelegramGateway(client, "task-bot", "task-group", tmp_path)

    await gateway.send("bot", "answer", reply_to=123)

    assert client.sent == ("task-bot", "answer", 123)
