"""Live brain: four agents on the OpenAI Agents SDK, strict typed outputs.

Orchestration is NOT here: the pipeline calls these in a fixed order (coverage, fraud, severity
in parallel; then the decision drafter). No handoffs, no model-chosen checks. SDK trace export
to OpenAI is disabled; timings and outcomes are logged by the pipeline instead.
"""
from __future__ import annotations

import json
import os

from ..config import SETTINGS
from ..deterministic.dossier import Dossier
from ..retrieval.clauses import ClauseSearch
from . import prompts
from .schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding


class OpenAIBrain:
    name = "openai"

    def __init__(self, model_fast: str | None = None, model_smart: str | None = None):
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is not set (put it in .env or use CLAIMSENSE_BRAIN=mock)")
        from agents import set_tracing_disabled
        set_tracing_disabled(True)
        self.fast = model_fast or SETTINGS.model_fast
        self.smart = model_smart or SETTINGS.model_smart

    async def _run(self, name: str, instructions: str, model: str, output_type, text: str, tools=None):
        from agents import Agent, Runner
        agent = Agent(name=name, instructions=instructions, model=model, output_type=output_type,
                      tools=tools or [])
        result = await Runner.run(agent, text, max_turns=8)
        return result.final_output_as(output_type, raise_if_incorrect_type=True)

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding:
        from agents import function_tool

        @function_tool
        def search_clauses(query: str) -> str:
            """Search the policy clause corpus (BM25). Returns up to 5 clauses with clause_id, section and text.
            Only clause IDs returned here may be cited.

            Args:
                query: keywords, e.g. 'policy period expiration' or 'comprehensive hail'.
            """
            return json.dumps(search(query))

        return await self._run("Coverage agent", prompts.COVERAGE, self.smart, CoverageFinding,
                               prompts.render_dossier(d), tools=[search_clauses])

    async def fraud(self, d: Dossier) -> FraudFinding:
        return await self._run("Fraud and consistency agent", prompts.FRAUD, self.smart, FraudFinding,
                               prompts.render_dossier(d))

    async def severity(self, d: Dossier) -> SeverityFinding:
        return await self._run("Severity agent", prompts.SEVERITY, self.fast, SeverityFinding,
                               prompts.render_dossier(d))

    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft:
        text = "\n".join([
            prompts.render_dossier(d),
            "<coverage_finding>" + cov.model_dump_json() + "</coverage_finding>",
            "<fraud_finding>" + fr.model_dump_json() + "</fraud_finding>",
            "<severity_finding>" + sev.model_dump_json() + "</severity_finding>",
            prompts.render_request(message),
        ])
        return await self._run("Decision drafter", prompts.DECISION, self.smart, DecisionDraft, text)
