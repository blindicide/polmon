"""Детерминированное планирование. Результат не является разрешением на запуск."""

from __future__ import annotations

from collections import Counter
from itertools import product
from math import prod
from typing import Annotated, Literal

from pydantic import Field, model_validator

from polmon.topology.io import dump_topology
from polmon.topology.models import DEFAULT_RESOURCES, IDENTIFIER, NodeClass, StrictModel, Topology

Capability = Literal[
    "ethernet", "arp", "icmp", "native_stack", "static_http", "namespace_console",
    "independent_kernel", "overlay", "guest_console", "snapshot"
]
COMMON = frozenset({"ethernet", "arp", "icmp"})
CAPABILITIES = {
    NodeClass.L0: COMMON,
    NodeClass.L1: COMMON | {"native_stack", "static_http", "namespace_console"},
    NodeClass.L2: COMMON | {"native_stack", "static_http", "independent_kernel", "overlay"},
}
EXACT_LIMIT = 65536
Amount = Annotated[int, Field(strict=True, ge=0, le=10**9)]
Identifier = Annotated[str, Field(pattern=IDENTIFIER.pattern)]


class Cost(StrictModel):
    memory_mb: Amount
    cpu_millicores: Amount
    disk_mb: Amount

    def vector(self) -> tuple[int, int, int]:
        return self.memory_mb, self.cpu_millicores, self.disk_mb


class Demand(StrictModel):
    id: Identifier
    required: set[Capability] = Field(default_factory=set)
    fixed: NodeClass | None = None
    costs: dict[NodeClass, Cost] = Field(default_factory=dict)


class PlanRequest(StrictModel):
    nodes: list[Demand] = Field(min_length=1, max_length=250)
    budget: Cost
    available: set[NodeClass] = Field(default_factory=lambda: {NodeClass.L0})
    capacities: dict[NodeClass, Amount] = Field(default_factory=dict)
    method: Literal["exact", "heuristic", "manual"] = "heuristic"
    topology: Topology | None = None

    @model_validator(mode="after")
    def check_nodes(self) -> PlanRequest:
        if len({node.id for node in self.nodes}) != len(self.nodes):
            raise ValueError("fidelity.duplicate_node")
        if self.method == "manual" and any(n.fixed is None for n in self.nodes):
            raise ValueError("fidelity.manual_assignment_required")
        if self.topology is not None:
            ids = {node.id for node in self.topology.nodes}
            if ids != {node.id for node in self.nodes}:
                raise ValueError("fidelity.topology_mismatch")
            if any(node.costs for node in self.nodes):
                raise ValueError("fidelity.topology_uses_declared_costs")
        return self


def plan(request: PlanRequest) -> dict:
    """Минимум суммы долей бюджета; сравнение без ошибок округления."""
    if request.topology and request.topology.diagram_only:
        return {"planning_only": True, "status": "unsupported", "reason": "diagram_only"}
    budget = request.budget.vector()
    denominator = prod(max(1, value) for value in budget)
    weights = tuple(denominator // max(1, value) for value in budget)
    capacities = {c: request.capacities.get(c, len(request.nodes)) for c in NodeClass}
    choices = {}
    rejected = {}
    definitions = {n.id: n for n in request.topology.nodes} if request.topology else {}
    requirements = {}
    for node in sorted(request.nodes, key=lambda n: n.id):
        definition = definitions.get(node.id)
        required = set(node.required)
        if definition and definition.services:
            required.add("static_http")
        requirements[node.id] = sorted(required)
        options = []
        rejected[node.id] = {}
        for cls in NodeClass:
            missing = required - CAPABILITIES[cls]
            if definition:
                if not definition.interfaces or (cls == NodeClass.L0 and
                                                 len(definition.interfaces) != 1):
                    missing.add("interface_count")
                if any(s.implementation != "static_http" or s.protocol != "tcp"
                       for s in definition.services):
                    missing.add("unsupported_service")
                if cls == NodeClass.L2 and definition.resources:
                    missing.add("custom_guest_resources")
                if cls == NodeClass.L2 and (
                    len(definition.interfaces) > 4 or len(definition.services) > 4
                ):
                    missing.add("guest_limits")
            if missing:
                rejected[node.id][cls] = sorted(missing)
            elif cls not in request.available or not capacities[cls]:
                rejected[node.id][cls] = ["unavailable"]
            elif node.fixed and cls != node.fixed:
                rejected[node.id][cls] = ["manual"]
            else:
                cost = (definition.resources if definition else node.costs.get(cls))
                cost = cost or DEFAULT_RESOURCES[cls]
                vector = cost.memory_mb, cost.cpu_millicores, cost.disk_mb
                score = sum(x * w for x, w in zip(vector, weights, strict=True))
                options.append((score, cls, vector))
        choices[node.id] = sorted(options)

    result = {
        "method": request.method,
        "rejected": rejected,
        "requirements": requirements,
        "planning_only": True,
        "combinations": prod(map(len, choices.values())),
    }
    if not result["combinations"]:
        return result | {"status": "infeasible", "reason": "no_candidate"}
    if request.method == "exact" and result["combinations"] > EXACT_LIMIT:
        return result | {"status": "not_run", "reason": "search_limit"}

    def priority(key):
        costs = choices[key]
        regret = costs[1][0] - costs[0][0] if len(costs) > 1 else 0
        return len(costs), -regret, key

    order = sorted(choices, key=priority)
    best = None
    best_score = None
    # Жадный вариант сначала закрепляет узлы с наименьшим числом вариантов.
    exhaustive = request.method != "heuristic"
    fixed = [k for k in order if len(choices[k]) == 1]
    varying = [k for k in order if len(choices[k]) > 1]

    def allocate(keys, options, totals, counts):
        selected = {}
        for key, candidates in zip(keys, options, strict=True):
            for score, cls, cost in candidates:
                if counts[cls] >= capacities[cls]:
                    continue
                updated = [a + b for a, b in zip(totals, cost, strict=True)]
                if any(a > b for a, b in zip(updated, budget, strict=True)):
                    continue
                totals[:] = updated
                counts[cls] += 1
                selected[key] = (score, cls, cost)
                break
            else:
                return None
        return selected

    base = [0, 0, 0]
    counts = Counter()
    pinned = allocate(fixed, (choices[k] for k in fixed), base, counts)
    if pinned is None:
        return result | {"status": "infeasible", "reason": "fixed_budget_or_capacity"}
    variants = [choices[k] for k in varying]
    attempts = (
        ([(item,) for item in row] for row in product(*variants)) if exhaustive else [variants]
    )
    for options in attempts:
        totals = base.copy()
        selected = allocate(varying, options, totals, counts.copy())
        if selected is None:
            continue
        score = sum(x * w for x, w in zip(totals, weights, strict=True))
        if best_score is None or score < best_score:
            best_score = score
            best = totals, pinned | selected
    if best is None:
        return result | {
            "status": "infeasible" if exhaustive else "no_solution_found",
            "reason": "budget_or_capacity",
        }
    totals, selected = best
    proposal = {}
    if request.topology is not None:
        document = request.topology.model_dump(mode="json", by_alias=True)
        for item in document["nodes"]:
            item["class"] = selected[item["id"]][1].value
        proposed = Topology.model_validate(document)
        proposal = {
            "topology_yaml": dump_topology(proposed),
            "execution_path": "vm_job" if any(n.node_class == NodeClass.L2 for n in proposed.nodes)
            else "deployment",
        }
    return result | {
        **proposal,
        "status": "feasible",
        "optimal": exhaustive,
        "objective": best_score / denominator,
        "estimated": dict(zip(Cost.model_fields, totals, strict=True)),
        "rationale": {
            key: "only_candidate" if key in fixed else (
                "global_minimum" if exhaustive else "lowest_remaining_cost"
            )
            for key in sorted(selected)
        },
        "allocation": {
            key: {
                "class": cls,
                "objective_share": score / denominator,
                "estimated": dict(zip(Cost.model_fields, cost, strict=True)),
            }
            for key, (score, cls, cost) in sorted(selected.items())
        },
    }
