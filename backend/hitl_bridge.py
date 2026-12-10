from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable

ApprovalHandler = Callable[[str, str, list[str], list[str]], Any]
CredentialHandler = Callable[[str, str], Any]
ActionApprovalHandler = Callable[[str, str], Any]


class HITLBridge:
    """Thread-safe bridge between async agent tools and desktop UI/voice confirmation."""

    def __init__(self) -> None:
        self._approval_handler: ApprovalHandler | None = None
        self._credential_handler: CredentialHandler | None = None
        self._action_approval_handler: ActionApprovalHandler | None = None

    def register_handlers(
        self,
        approval_handler: ApprovalHandler | None,
        credential_handler: CredentialHandler | None,
        action_approval_handler: ActionApprovalHandler | None = None,
    ) -> None:
        self._approval_handler = approval_handler
        self._credential_handler = credential_handler
        self._action_approval_handler = action_approval_handler

    async def request_skill_approval(
        self,
        skill_name: str,
        description: str,
        pip_packages: list[str],
        required_env_keys: list[str],
    ) -> bool:
        handler = self._approval_handler
        if handler is None:
            return False
        if inspect.iscoroutinefunction(handler):
            return bool(await handler(skill_name, description, pip_packages, required_env_keys))
        res = await asyncio.to_thread(handler, skill_name, description, pip_packages, required_env_keys)
        return bool(res)

    async def request_action_approval(self, action: str, details: str) -> bool:
        handler = self._action_approval_handler
        if handler is None:
            return False
        if inspect.iscoroutinefunction(handler):
            return bool(await handler(action, details))
        return bool(await asyncio.to_thread(handler, action, details))

    async def request_credential(self, key_name: str, description: str) -> str | None:
        handler = self._credential_handler
        if handler is None:
            return None
        if inspect.iscoroutinefunction(handler):
            val = await handler(key_name, description)
        else:
            val = await asyncio.to_thread(handler, key_name, description)
        if val is None:
            return None
        cleaned = str(val).strip()
        return cleaned or None


HITL_BRIDGE = HITLBridge()
