"""How a run pays for OpenAI text requests: a ChatGPT plan sign-in or an API key."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, NamedTuple

import openai_api

ENV_NAME = "SCRIBE_BILLING"
CREDENTIALS = Path.home() / ".config" / "scribe" / "chatgpt.json"
USAGE_URL = "https://chatgpt.com/settings/usage"
API_BILLING_URL = "https://platform.openai.com/settings/organization/billing/overview"
PLACEHOLDER_KEYS = ("PASTE_API_KEY_HERE", "your-api-key", "sk-...")
Choice = Literal["chatgpt-plan", "api-key", "none"]
CHOICES: tuple[Choice, ...] = ("chatgpt-plan", "api-key", "none")


class Status(NamedTuple):
    """What pays for this installation, from local facts only: no network request."""
    choice: Choice | None  # SCRIBE_BILLING; None when it is unset
    source: openai_api.BillingSource | None  # what pays for text requests; None when nothing can
    account: str  # masked e-mail of the ChatGPT sign-in; "" without one
    api_key: bool  # OPENAI_API_KEY holds a usable key


def api_key() -> str:
    """The OpenAI API key from the environment; "" for a missing key or a placeholder."""
    key = os.getenv("OPENAI_API_KEY", "").strip()
    return "" if key in PLACEHOLDER_KEYS else key


def choice() -> Choice | None:
    """The billing source chosen in --setup, or None when SCRIBE_BILLING is unset."""
    value = os.getenv(ENV_NAME, "").strip().lower()
    return value if value in CHOICES else None


def status() -> Status:
    chosen, key = choice(), bool(api_key())
    if chosen == "chatgpt-plan":
        return Status(chosen, "chatgpt-plan", "", key)
    if chosen == "none":
        return Status(chosen, None, "", key)
    # "api-key", or no choice yet: an installation that already has a key keeps paying with it.
    return Status(chosen, "api-key" if key else None, "", key)


def resolve() -> openai_api.Auth | None:
    """What pays for this run's text requests; None when nothing is set up to pay.

    For the ChatGPT plan this checks the saved sign-in, refreshing it when needed, and raises
    core.AppError when the user has to sign in again.
    """
    source = status().source
    if source == "api-key":
        return openai_api.key_auth(api_key())
    if source == "chatgpt-plan":
        raise NotImplementedError("ChatGPT plan sign-in")
    return None


def console_line(*, audio_api: bool = False) -> str:
    """The line a run prints at its start. `audio_api`: this run sends audio to GPT-Transcribe."""
    state = status()
    if state.source == "api-key":
        return "Billing: API key · pay per request"
    if state.source == "chatgpt-plan":
        line = f"Billing: ChatGPT plan · {state.account}" if state.account else "Billing: ChatGPT plan"
        return line + ("; GPT-Transcribe audio: API key" if audio_api else "")
    return "Billing: not set up · run ./scribe.sh --setup"


def launcher_line() -> tuple[str, bool]:
    """The launcher window's line about payment, and whether it is a warning."""
    raise NotImplementedError("launcher billing line")


def setup_dialogue() -> None:
    """Ask in --setup how the user pays, sign in or check the key, and save SCRIBE_BILLING to .env."""
    raise NotImplementedError("setup billing question")
