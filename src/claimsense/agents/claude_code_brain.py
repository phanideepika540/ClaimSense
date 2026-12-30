"""Evaluation brain: the same four agents on Claude, run through the Claude Code CLI in headless mode
(`claude -p --json-schema ...`). EVALUATION ONLY: it uses a developer's Claude Code sign-in, not a service
credential, so it never runs in the deployed app. Production Claude would be Amazon Bedrock (DECISIONS.md
2026-12-29 "OPEN: model provider").

Same prompts (prompts.py), same strict outputs (schemas.py), same guard: only the model call differs.
  - every call: no tools, no settings, no MCP servers, no session saved, our agent prompt as the whole system prompt,
    run from an empty working folder so no project files are read
  - coverage keeps its clause search, in two steps: the model chooses up to 4 search queries, code runs them through
    ClauseSearch (which records every retrieved id: the guard's G1 allow-list), then the model judges the wording
    against the retrieved clauses
Models: CLAUDE_CODE_MODEL_SMART (default "sonnet") for coverage, fraud and decision; CLAUDE_CODE_MODEL_FAST
(default "haiku") for severity, mirroring the OpenAI brain's smart / fast split.

Source: DECISIONS.md 2026-12-30 "Claude (via Claude Code) as an evaluation brain".
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile

from pydantic import BaseModel, ConfigDict

from ..deterministic.dossier import Dossier
from ..retrieval.clauses import ClauseSearch
from . import prompts
from .schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding


class SearchPlan(BaseModel):
    """Coverage step 1: the searches the model wants run against the clause corpus."""
    model_config = ConfigDict(extra="forbid")
    queries: list[str]


PLAN = prompts.COMMON + """
ROLE: Coverage agent, step 1 of 2.
You have a search tool over the insurer's policy clause corpus (BM25 keyword search, up to 5 clauses per query).
Return 1-4 keyword queries that will retrieve the wording you need to judge this loss: the policy period, the
peril's coverage section, Liability Only limits if relevant, total loss if the ratio is near the threshold, and
duties after loss if relevant. Example: "policy period effective expiration", "collision coverage parking lot".
"""

SEARCHED = """
The search_clauses tool has already been run with your step-1 queries; its results are in <policy_clauses> below.
Only clause IDs that appear there were retrieved and may be cited.
"""


class ClaudeCodeError(RuntimeError):
    """The CLI failed or returned no structured output; the pipeline turns this into the fallback ROUTE."""


class ClaudeCodeBrain:
    """The four agents on Claude through `claude -p`. Interface identical to OpenAIBrain / MockBrain."""
    name = "claude-code"

    def __init__(self, model_fast: str | None = None, model_smart: str | None = None):
        self.cli = shutil.which("claude")
        if not self.cli:
            raise RuntimeError("the Claude Code CLI ('claude') is not on PATH")
        self.fast = model_fast or os.environ.get("CLAUDE_CODE_MODEL_FAST", "haiku")
        self.smart = model_smart or os.environ.get("CLAUDE_CODE_MODEL_SMART", "sonnet")
        self.cwd = tempfile.mkdtemp(prefix="claimsense-cc-")      # empty: nothing for the CLI to read

    async def _call(self, system: str, text: str, model: str, out: type[BaseModel]) -> BaseModel:
        """One headless call: system prompt = our agent prompt, user turn = the rendered input on stdin,
        structured output validated against the agent's Pydantic schema."""
        args = [self.cli, "-p", "--model", model, "--tools", "", "--no-session-persistence",
                "--setting-sources", "", "--strict-mcp-config", "--output-format", "json",
                "--system-prompt", system, "--json-schema", json.dumps(out.model_json_schema())]
        proc = await asyncio.create_subprocess_exec(*args, cwd=self.cwd, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            stdout, stderr = await proc.communicate(text.encode("utf-8"))
        except asyncio.CancelledError:                    # pipeline timeout: don't leave the CLI running
            proc.kill()
            raise
        try:
            body = json.loads(stdout.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            raise ClaudeCodeError(f"CLI exit {proc.returncode}: {stderr.decode('utf-8', 'replace')[:200]}")
        if body.get("is_error") or body.get("structured_output") is None:
            raise ClaudeCodeError(f"{body.get('subtype')}: {str(body.get('result'))[:200]}")
        return out.model_validate(body["structured_output"])

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding:
        """Two steps: the model plans the searches, code runs them (recording every retrieved id), the model
        judges the wording against what was retrieved."""
        dossier = prompts.render_dossier(d)
        plan = await self._call(PLAN, dossier, self.smart, SearchPlan)
        hits, seen = [], set()
        for q in plan.queries[:4]:
            for h in search(q):
                if h["clause_id"] not in seen:
                    seen.add(h["clause_id"])
                    hits.append(h)
        return await self._call(prompts.COVERAGE + SEARCHED, dossier + "\n" + prompts.render_clauses(hits),
                                self.smart, CoverageFinding)

    async def fraud(self, d: Dossier) -> FraudFinding:
        return await self._call(prompts.FRAUD, prompts.render_dossier(d), self.smart, FraudFinding)

    async def severity(self, d: Dossier) -> SeverityFinding:
        return await self._call(prompts.SEVERITY, prompts.render_dossier(d), self.fast, SeverityFinding)

    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft:
        text = "\n".join([
            prompts.render_dossier(d),
            "<coverage_finding>" + cov.model_dump_json() + "</coverage_finding>",
            "<fraud_finding>" + fr.model_dump_json() + "</fraud_finding>",
            prompts.render_fraud_check(d, fr),
            "<severity_finding>" + sev.model_dump_json() + "</severity_finding>",
            prompts.render_request(message),
        ])
        return await self._call(prompts.DECISION, text, self.smart, DecisionDraft)
