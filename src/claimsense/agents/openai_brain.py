"""Live brain: four agents on the OpenAI Agents SDK, strict typed outputs.

Orchestration is NOT here: the pipeline calls these in a fixed order (coverage, fraud, severity
in parallel; then the decision drafter). No handoffs, no model-chosen checks. SDK trace export
to OpenAI is disabled; timings and outcomes are logged by the pipeline instead.

Source: DECISIONS.md 2026-12-03 "Stack: OpenAI Agents SDK on AWS ECS Fargate" (strict typed outputs, trace export
disabled); architecture.md flows 7-8; CHARTER.md section 8, M3 "Production agents"; risk-register.md #5 (the
fast model for severity keeps latency down).
"""
from __future__ import annotations

import os

from ..config import SETTINGS
from ..deterministic.dossier import Dossier
from ..retrieval.clauses import ClauseSearch
from . import prompts
from .schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding


class OpenAIBrain:
    """The four agents on the live model. Each agent is the SDK's Agent configured with its prompt (prompts.py),
    model and strict output type (schemas.py); only the coverage agent has a tool."""
    name = "openai"

    def __init__(self, model_fast: str | None = None, model_smart: str | None = None):
        """Needs OPENAI_API_KEY (from .env locally; Secrets Manager in AWS, architecture.md flow 7). Turns off
        the SDK's trace export so claim data isn't sent to OpenAI's trace dashboard."""
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is not set (put it in .env or use CLAIMSENSE_BRAIN=mock)")
        from agents import set_tracing_disabled
        set_tracing_disabled(True)
        self.fast = model_fast or SETTINGS.model_fast
        self.smart = model_smart or SETTINGS.model_smart

    @staticmethod
    def _agent(name: str, instructions: str, model: str, output_type, tools=None):
        """Build one agent. store=False: the Responses API otherwise keeps every response on OpenAI's side for
        later retrieval (the SDK enables it when unset); we never retrieve them, so nothing should be kept.
        Source: DECISIONS.md 2026-12-29 "OPEN: model provider" (found while comparing data paths)."""
        from agents import Agent, ModelSettings
        return Agent(name=name, instructions=instructions, model=model, output_type=output_type,
                     tools=tools or [], model_settings=ModelSettings(store=False))

    async def _run(self, name: str, instructions: str, model: str, output_type, text: str, tools=None):
        """Create the agent, run it on `text` (at most 8 model/tool rounds), and return its output as the given
        Pydantic type; a wrong type raises, which the pipeline turns into the fallback ROUTE."""
        from agents import Runner
        agent = self._agent(name, instructions, model, output_type, tools)
        result = await Runner.run(agent, text, max_turns=8)
        return result.final_output_as(output_type, raise_if_incorrect_type=True)

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding:
        """Coverage agent (smart model) with the search_clauses tool. Every clause it retrieves is recorded by
        ClauseSearch, which is the guard's allow-list for clause citations (architecture.md flow 8; guard G1)."""
        from agents import function_tool

        @function_tool
        def search_clauses(query: str) -> str:
            """Search the policy clause corpus (BM25). Returns up to 5 clauses with clause_id, section and text.
            Only clause IDs returned here may be cited.

            Args:
                query: keywords, e.g. 'policy period expiration' or 'comprehensive hail'.
            """
            return prompts.render_clauses(search(query))

        return await self._run("Coverage agent", prompts.COVERAGE, self.smart, CoverageFinding,
                               prompts.render_dossier(d), tools=[search_clauses])

    async def fraud(self, d: Dossier) -> FraudFinding:
        """Fraud & consistency agent (smart model): reads the dossier and documents for contradictions."""
        return await self._run("Fraud and consistency agent", prompts.FRAUD, self.smart, FraudFinding,
                               prompts.render_dossier(d))

    async def severity(self, d: Dossier) -> SeverityFinding:
        """Severity agent (fast model): total loss, injury, hidden damage, decisive evidence gap."""
        return await self._run("Severity agent", prompts.SEVERITY, self.fast, SeverityFinding,
                               prompts.render_dossier(d))

    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft:
        """Decision drafter (smart model): gets the dossier, the three findings and the adjuster's message (in
        tags), and drafts one outcome with reasoning and citations for the guard to check."""
        text = "\n".join([
            prompts.render_dossier(d),
            "<coverage_finding>" + cov.model_dump_json() + "</coverage_finding>",
            "<fraud_finding>" + fr.model_dump_json() + "</fraud_finding>",
            prompts.render_fraud_check(d, fr),
            "<severity_finding>" + sev.model_dump_json() + "</severity_finding>",
            prompts.render_request(message),
        ])
        return await self._run("Decision drafter", prompts.DECISION, self.smart, DecisionDraft, text)
