"""示例插件：有人 @ 机器人发「你好」时回一句招呼。

启用方法（config.toml）：
    [plugins]
    enabled = true
    dir = "plugins"

安全说明：插件只能通过 ctx 调用 reply/recall/mute，且必须在 permissions 里声明。
"""

PLUGIN = {
    "name": "example_hello",
    "version": "0.1.0",
    "description": "示例：@ 机器人发「你好」时回复招呼",
    "events": ["GROUP_AT_MESSAGE_CREATE"],
    "permissions": ["reply"],
}


def on_event(ctx, event, data):
    if event != "GROUP_AT_MESSAGE_CREATE":
        return
    content = (data.get("content") or "").strip()
    if "你好" in content:
        ctx.reply(data.get("group_openid") or "", "你好呀，我是群里的小助手。", msg_id=data.get("id"))
