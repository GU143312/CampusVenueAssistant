"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652)."""
from agents import ModelSettings
from openai.types.shared import Reasoning


def structured_settings(provider):
    # DeepSeek enables high-effort thinking by default. This task is bounded
    # extraction/selection: explicitly disable it rather than spending a 1200-token
    # output budget on hidden-to-the-UI reasoning before producing the JSON.
    return ModelSettings(max_tokens=1200, store=False,
                         reasoning=Reasoning(effort="none") if provider == "deepseek" else None)
