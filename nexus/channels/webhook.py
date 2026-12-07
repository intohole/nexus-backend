"""Webhook 通知渠道：外向 HTTP 回调投递。"""
from __future__ import annotations

from collections.abc import Mapping

import httpx

from nexus.logging import get_logger
from nexus.channels.base import NotificationChannel

logger = get_logger("nexus.channels.webhook")


async def deliver_webhook(
    url: str,
    payload: Mapping[str, object],
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10.0,
    success_threshold: int = 300,
) -> bool:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp: httpx.Response = await client.post(
                url, json=dict(payload), headers=dict(headers) if headers else None
            )
            if resp.status_code < success_threshold:
                logger.info("Webhook sent to %s: %s", url, resp.status_code)
                return True
            logger.warning("Webhook failed: url=%s status=%s", url, resp.status_code)
            return False
    except Exception as exc:
        logger.error("Webhook send error: %s", str(exc))
        return False


class WebhookChannel(NotificationChannel):
    def __init__(self, timeout: float = 10.0) -> None:
        super().__init__("webhook")
        self._timeout: float = timeout

    async def send(self, notification: dict[str, object]) -> bool:
        notif_data: dict[str, object] = notification.get("data", {})
        webhook_url: str = str(
            notification.get("webhook_url")
            or notif_data.get("webhook_url")
            or ""
        )
        if not webhook_url:
            logger.debug("No webhook URL in notification data, skipping")
            return False

        payload: dict[str, object] = {
            "title": notification.get("title", ""),
            "content": notification.get("content", ""),
            "type": notification.get("type", "system"),
            "priority": notification.get("priority", 1),
            "data": notification.get("data", {}),
            "timestamp": notification.get("created_at", ""),
        }
        return await deliver_webhook(webhook_url, payload, timeout=self._timeout)


__all__ = ["WebhookChannel", "deliver_webhook"]
