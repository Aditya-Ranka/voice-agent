"""Decides which technician goes where. No model and no database, only rules.

Hard rules: one job per technician per slot, and the technician has the skill.
Order of claims: booked visits keep their slot, then customers who asked for a slot
that was full, then the waiting list, longest wait first.
"""

from dataclasses import dataclass

from ortools.sat.python import cp_model

SLOTS = ["9-11", "11-1", "2-4", "4-6"]


@dataclass(frozen=True)
class Technician:
    id: int
    skills: frozenset[str]
    slots: frozenset[str]


@dataclass(frozen=True)
class Job:
    id: str
    appliance: str
    slot: str | None = None  # The slot they hold now. None for the waiting list.
    technician: int | None = None
    wish: str | None = None  # A different slot to move to, if there is room.


Place = tuple[int, str]  # Technician ID and slot


def solve(jobs: list[Job], technicians: list[Technician]) -> dict[str, Place]:
    """Place as many jobs as possible. Jobs left out of the result could not be placed.

    Within each group, jobs earlier in the list come first. Each claim is accepted only if
    everyone accepted before it still fits, so a later customer can never push one out.
    """
    accepted: dict[str, tuple[Job, list[str]]] = {}
    plan: dict[str, Place] = {}

    def claim(job: Job, slots: list[str]) -> None:
        nonlocal plan
        attempt = {**accepted, job.id: (job, slots)}
        if (found := _assign(attempt, technicians)) is not None:
            accepted[job.id] = (job, slots)
            plan = found

    for job in jobs:
        if job.slot:
            claim(job, [job.slot])
    for job in jobs:
        if job.wish:
            claim(job, [job.wish])
    for job in jobs:
        if not job.slot and job.id not in accepted:
            claim(job, SLOTS)
    return plan


def _assign(claims: dict[str, tuple[Job, list[str]]], technicians: list[Technician]) -> dict[str, Place] | None:
    """Give every claim a technician and slot, or return None if they do not all fit."""
    model = cp_model.CpModel()
    choices: dict[tuple[str, int, str], cp_model.IntVar] = {}
    costs = []
    for rank, (job, slots) in enumerate(claims.values()):
        options = []
        for tech in technicians:
            if job.appliance not in tech.skills:
                continue
            for slot in slots:
                if slot not in tech.slots:
                    continue
                chosen = model.new_bool_var(f"{job.id} {tech.id} {slot}")
                choices[job.id, tech.id, slot] = chosen
                options.append(chosen)
                # Keep the technician if we can, and give earlier claims the earlier slots.
                changed = job.technician is not None and tech.id != job.technician
                costs.append(chosen * (1000 * changed + (len(claims) - rank) * SLOTS.index(slot)))
        model.add_exactly_one(options)  # With no options this cannot be met, so we return None.
    for tech in technicians:
        for slot in tech.slots:
            model.add_at_most_one(v for (_, t, s), v in choices.items() if (t, s) == (tech.id, slot))
    model.minimize(sum(costs))

    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1  # One worker and a fixed seed: same input, same schedule.
    solver.parameters.random_seed = 0
    if solver.solve(model) != cp_model.OPTIMAL:
        return None
    return {job: (tech, slot) for (job, tech, slot), chosen in choices.items() if solver.value(chosen)}
