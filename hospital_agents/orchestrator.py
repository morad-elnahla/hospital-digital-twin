"""Run all agents concurrently, score proposals through the simulator, arbitrate, and
assemble the decision. The orchestrator owns no domain logic."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
from datetime import datetime, timezone
from typing import Callable, Sequence

from . import __version__
from .agents import (Agent, AgentReport, AppointmentAgent, BedAgent, ERAgent, FinanceAgent,
                     ORAgent, ResourceAgent, StaffAgent)
from .arbitration import Arbitrator
from .audit import InMemoryAudit
from .card import Decision, build_card
from .config import Settings
from .contracts import PolicyBundle, PoolAdjustment, Proposal, Reschedule, SharedInputs, to_jsonable
from .explain import TemplateExplainer
from .ports import Explanation, AuditEvent, AuditSink, Explainer, Passage, PolicyRetriever, Simulator


# Pool kind -> search topic. English on purpose: it is matched against the corpus language,
# whatever language the operator's UI uses.
_TOPIC = {"beds": "bed capacity escalation", "nurses": "nursing staffing", "doctors": "medical staffing"}


def default_agents() -> list[Agent]:
    return [ERAgent(), BedAgent(), StaffAgent(), ORAgent(), AppointmentAgent(), ResourceAgent(), FinanceAgent()]


class Orchestrator:
    def __init__(self, settings: Settings | None = None, *, agents: Sequence[Agent] | None = None,
                 simulator: Simulator | None = None, explainer: Explainer | None = None,
                 retriever: PolicyRetriever | None = None,
                 audit: AuditSink | None = None, arbitrator: Arbitrator | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.settings = settings or Settings()
        self.agents = list(agents) if agents is not None else default_agents()
        self.simulator = simulator
        self.retriever = retriever
        self.explainer = explainer or TemplateExplainer()
        self.audit = audit or InMemoryAudit()
        self.arbitrator = arbitrator or Arbitrator(self.settings)
        self.clock = clock

    def _log(self, action: str, version: str, **detail) -> None:
        self.audit.record(AuditEvent("agent-orchestrator", action, self.clock(), version, to_jsonable(detail)))

    async def _run_agent(self, agent: Agent, inputs: SharedInputs) -> AgentReport:
        try:
            return await asyncio.wait_for(agent.propose(inputs, self.settings), self.settings.agent_timeout_s)
        except Exception as e:          # one failing agent degrades the decision, never aborts it
            return AgentReport(agent.name, error=f"{type(e).__name__}: {e}" or "timeout")

    async def _score(self, inputs: SharedInputs, p: Proposal) -> Proposal:
        if self.simulator is None:
            return p
        try:
            return p.with_impact(await self.simulator.evaluate(inputs.twin, [p]))
        except Exception:
            return p

    async def _policies(self, inputs: SharedInputs, version: str) -> PolicyBundle:
        """Inputs' policies plus retrieved ones; on conflict the documented (retrieved) value wins."""
        if self.retriever is None:
            return inputs.policies
        units = sorted({p.unit for p in inputs.twin.pools.values()})
        try:
            found = await self.retriever.values(units, inputs.twin.as_of)
        except Exception as e:        # no policy => constraints fail closed downstream
            self._log("policy.retrieval_failed", version, error=f"{type(e).__name__}: {e}")
            return inputs.policies
        merged = dict(inputs.policies.values)
        for k, v in found.values.items():
            if k in merged and merged[k].value != v.value:
                self._log("policy.conflict", version, key=k, input=merged[k], retrieved=v)
            merged[k] = v
        return PolicyBundle(merged)

    async def _passages(self, card_pool: str | None) -> tuple[Passage, ...]:
        if self.retriever is None or card_pool is None:
            return ()
        unit, kind = card_pool.split(":", 1)
        try:
            return tuple(await self.retriever.search(f"{unit} {_TOPIC.get(kind, kind)}", k=3))
        except Exception:
            return ()

    async def run(self, inputs: SharedInputs, context: str = "", selected_beds: int | None = None) -> Decision:
        """`context` (scenario, policy revision, run number...) is part of the decision id."""
        version = f"{__version__}|twin:{inputs.twin.version}|forecast:{inputs.forecast.model_version}"
        self._log("run.started", version)
        inputs = dataclasses.replace(inputs, policies=await self._policies(inputs, version))

        reports = tuple(await asyncio.gather(*(self._run_agent(a, inputs) for a in self.agents)))
        self.unrelated_suggestions: list[dict] = []
        scenario_unit = inputs.scenario_unit or "ICU"
        if scenario_unit in {"ER", "ICU", "WARD"}:
            # Clinic appointment moves do not address hospital bed or ER demand. Keep them
            # out of arbitration, the card, and persisted decisions; previews may show them
            # separately as unrelated suggestions.
            from dataclasses import replace
            filtered_reports = []
            for report in reports:
                proposals = []
                for proposal in report.proposals:
                    relevant = []
                    for action in proposal.actions:
                        if isinstance(action, Reschedule) and action.from_slot.domain == "CLINIC":
                            self.unrelated_suggestions.append({"proposal_id": proposal.id, "agent": proposal.agent,
                                                               "action": to_jsonable(action)})
                        else:
                            relevant.append(action)
                    if relevant:
                        proposals.append(replace(proposal, actions=tuple(relevant)))
                filtered_reports.append(replace(report, proposals=tuple(proposals)))
            reports = tuple(filtered_reports)
        for r in reports:
            self._log("agent.completed" if not r.error else "agent.failed", version, agent=r.agent,
                      proposals=[p.id for p in r.proposals], notes=r.notes, error=r.error)

        unique = {p.id: p for r in reports for p in r.proposals}
        scored = await asyncio.gather(*(self._score(inputs, p) for p in unique.values()))
        resolution = self.arbitrator.resolve(inputs.twin, inputs.policies, scored)

        from .bed_flow import ScenarioFlow
        from .transfer_review import review_transfers
        review = (review_transfers(self.simulator, inputs, resolution, self.arbitrator)
                  if isinstance(self.simulator, ScenarioFlow) else None)
        if selected_beds is not None:
            options = review["options"] if review else ()
            if type(selected_beds) is not int or selected_beds not in [o["beds"] for o in options]:
                raise ValueError("Selected transfer quantity is unavailable. Run preview again.")
            review["selected_beds"] = selected_beds
            for action in review.get("selected_actions", ()):
                action["delta"] = selected_beds if action["delta"] > 0 else -selected_beds
            if selected_beds != review["review_quantity"]:
                revised = []
                for p in resolution.accepted:
                    if p.id not in review["proposal_ids"]:
                        revised.append(p)
                    elif selected_beds:
                        from .messages import Msg
                        actions = tuple(dataclasses.replace(a, delta=selected_beds if a.delta > 0 else -selected_beds) for a in p.actions)
                        chosen = dataclasses.replace(p, actions=actions, impact=None,
                            title=Msg("transfer.selected", n=selected_beds),
                            rationale=(Msg("transfer.selected", n=selected_beds),),
                            unmet=p.unmet + review["review_quantity"] - selected_beds)
                        revised.append(await self._score(inputs, chosen))
                gated = self.arbitrator.resolve(inputs.twin, inputs.policies, revised)
                if gated.rejected:
                    raise ValueError("Selected transfer failed its constraints. Run preview again.")
                resolution = dataclasses.replace(resolution, accepted=gated.accepted)
        joint = None
        if self.simulator and resolution.accepted:
            try:
                joint = await self.simulator.evaluate(inputs.twin, resolution.accepted)
            except Exception:
                joint = None

        decision_id = "dec-" + hashlib.sha1(
            (inputs.twin.version + "|" + context + "|" + ",".join(sorted(p.id for p in resolution.accepted))).encode()
        ).hexdigest()[:10]
        card = build_card(decision_id, inputs, self.settings, reports,
                          resolution.accepted, resolution.rejected, joint, review)
        needs_approval = any(isinstance(a, (PoolAdjustment, Reschedule))
                             for p in resolution.accepted for a in p.actions)
        if review:
            explanation = Explanation(review["summary"][self.settings.language], "template", True)
        else:
            explanation = await self.explainer.explain({**to_jsonable(card), "needs_human_approval": needs_approval},
                                                       self.settings.language)

        sim_run = inputs.simulation.run_id if inputs.simulation else "none"
        decision = Decision(
            id=decision_id, created_at=self.clock(),
            versions={"engine": __version__, "twin": inputs.twin.version,
                      "forecast_model": inputs.forecast.model_version, "simulation_baseline": sim_run},
            accepted=resolution.accepted, rejected=resolution.rejected, reports=reports,
            joint_impact=joint,
            rollback_actions=tuple(a for p in reversed(resolution.accepted) for a in p.inverse()),
            card=card, explanation=explanation,
            policy_passages=await self._passages(card.critical_bottleneck))
        self._log("arbitration.completed", version, decision=decision_id,
                  accepted=[p.id for p in resolution.accepted],
                  rejected={r.proposal.id: r.reasons for r in resolution.rejected})
        return decision
