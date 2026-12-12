from notification.bark_client import BarkClient
from notification.ntfy_client import NtfyClient


def create_push_client(config, setting):
    provider = setting.get("provider", "ntfy")
    if provider == "bark":
        return BarkClient(config, setting)
    if provider == "ntfy":
        return NtfyClient.from_topic(config.server, setting["ntfy_url"], config.request_timeout)
    raise ValueError("不支持的推送渠道")
