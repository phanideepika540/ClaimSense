"""The OpenAI brain must not ask OpenAI to store responses (Responses API `store` defaults to on when unset).
No network: only builds the agent. Source: DECISIONS.md 2026-12-29 "OPEN: model provider"."""
from claimsense.agents.openai_brain import OpenAIBrain
from claimsense.agents.schemas import SeverityFinding


def test_agents_are_built_with_store_false():
    agent = OpenAIBrain._agent("Severity agent", "instructions", "gpt-4.1-mini", SeverityFinding)
    assert agent.model_settings.store is False
