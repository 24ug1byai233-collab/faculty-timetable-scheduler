"""Genetic timetable optimizer with deterministic constraint repair."""

from __future__ import annotations

import random
import statistics
from collections import Counter
from typing import Any

from timetable import (
    BREAKS,
    MAX_DAILY_PERIODS,
    PERIODS,
    SLOT_BY_DAY_PERIOD,
    SLOT_BY_ID,
    SchedulingError,
    active_slots,
    active_weekdays,
    build_events,
    is_main_subject,
    timetable_rows,
    validate_timetable,
)

Gene = tuple[str, str, str]
Chromosome = list[Gene]


def _domains(
    events: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    settings: dict[str, Any],
) -> list[list[Gene]]:
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    domains: list[list[Gene]] = []
    slots = active_slots(settings)
    for event in events:
        suitable_rooms = [
            room["room_id"]
            for room in rooms
            if room.get("room_type") == event["room_type"]
            and int(room.get("capacity", 0)) >= int(event.get("class_size", 0))
        ]
        if not suitable_rooms:
            raise SchedulingError(
                f"{event['subject_code']}: no {event['room_type'].lower()} can hold "
                f"{event.get('class_size', 0)} students."
            )
        duration = int(event.get("duration", 1))
        domain: list[Gene] = []
        for faculty_id in event["eligible_faculty"]:
            faculty = faculty_by_id[faculty_id]
            available = set(faculty.get("available_slots", []))
            for slot in slots:
                if (
                    settings.get("enable_saturday_rule", True)
                    and slot["day"] == "Saturday"
                    and is_main_subject(event)
                ):
                    continue
                period_number = int(slot["period_number"])
                if period_number + duration - 1 > len({s["period_number"] for s in slots}):
                    continue
                occupied_slot_ids = [
                    SLOT_BY_DAY_PERIOD[(slot["day"], period)]
                    for period in range(period_number, period_number + duration)
                ]
                if any(
                    period_number
                    <= break_info["after_period"]
                    < period_number + duration - 1
                    for break_info in BREAKS
                ):
                    continue
                if available and not set(occupied_slot_ids).issubset(available):
                    continue
                for room_id in suitable_rooms:
                    domain.append((slot["slot_id"], faculty_id, room_id))
        if not domain:
            raise SchedulingError(
                f"{event['subject_code']}: no available faculty, time, and suitable room "
                "combination exists."
            )
        domains.append(domain)
    return domains


def _section_period_hours(events: list[dict[str, Any]]) -> Counter[str]:
    """Count section periods, coalescing the paired ML/DCN lab block."""
    totals: Counter[str] = Counter()
    paired_labs: set[tuple[str, str]] = set()
    for event in events:
        section = event["section"]
        duration = int(event.get("duration", 1))
        if event.get("course_type") == "Lab" and event.get("batch"):
            key = (section, event["batch"])
            if key in paired_labs:
                continue
            paired_labs.add(key)
        totals[section] += duration
    return totals


def _daily_targets(
    events: list[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[tuple[str, str], int]:
    """Set a daily capacity, not a required load, so sections may finish early."""
    sections = list(dict.fromkeys(event["section"] for event in events))
    capacity = min(MAX_DAILY_PERIODS, len(PERIODS))
    return {
        (section, day): capacity
        for section in sections
        for day in active_weekdays(settings)
    }


def _lab_pair(
    event: dict[str, Any],
    existing_rows: list[dict[str, Any]],
) -> bool:
    return (
        event.get("course_type") == "Lab"
        and bool(existing_rows)
        and all(row.get("course_type") == "Lab" for row in existing_rows)
        and len({row.get("batch", "") for row in existing_rows}) == 1
        and event.get("batch") == existing_rows[0].get("batch")
        and len({row["subject_code"] for row in existing_rows} | {event["subject_code"]}) > 1
    )


def _day_assignments(
    events: list[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, str] | None:
    """Assign each event to a day before periods are placed."""
    targets = _daily_targets(events, settings)
    days = active_weekdays(settings)
    assignments: dict[str, str] = {}
    section_units: dict[str, list[list[dict[str, Any]]]] = {}

    for event in events:
        section = event["section"]
        section_units.setdefault(section, [])
        if event.get("course_type") == "Lab" and event.get("batch"):
            batch_key = (section, event.get("batch"))
            unit = next(
                (
                    existing
                    for existing in section_units[section]
                    if existing
                    and existing[0].get("course_type") == "Lab"
                    and (section, existing[0].get("batch")) == batch_key
                ),
                None,
            )
            if unit is None:
                section_units[section].append([event])
            else:
                unit.append(event)
        else:
            section_units[section].append([event])

    for section, units in section_units.items():
        units.sort(
            key=lambda unit: (
                -sum(int(event.get("duration", 1)) for event in unit),
                unit[0]["subject_code"],
            )
        )
        day_loads: Counter[str] = Counter()
        subject_days: Counter[tuple[str, str]] = Counter()
        unit_assignments: dict[str, str] = {}

        def assign(unit_index: int) -> bool:
            if unit_index >= len(units):
                return True
            unit = units[unit_index]
            duration = (
                2
                if len(unit) > 1
                and all(event.get("course_type") == "Lab" for event in unit)
                else sum(int(event.get("duration", 1)) for event in unit)
            )
            candidate_days = []
            for day in days:
                if (
                    settings.get("enable_saturday_rule", True)
                    and day == "Saturday"
                    and any(is_main_subject(event) for event in unit)
                ):
                    continue
                if day_loads[day] + duration > targets[(section, day)]:
                    continue
                if any(
                    subject_days[(day, event["subject_code"])]
                    for event in unit
                ):
                    continue
                candidate_days.append(day)
            candidate_days.sort(
                key=lambda day: (
                    day_loads[day],
                    days.index(day),
                )
            )
            for day in candidate_days:
                for event in unit:
                    subject_days[(day, event["subject_code"])] += 1
                day_loads[day] += duration
                for event in unit:
                    unit_assignments[event["event_id"]] = day
                if assign(unit_index + 1):
                    return True
                for event in unit:
                    subject_days[(day, event["subject_code"])] -= 1
                    unit_assignments.pop(event["event_id"], None)
                day_loads[day] -= duration
            return False

        if not assign(0):
            return None
        assignments.update(unit_assignments)
    return assignments


def _backtracking_schedule(
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    settings: dict[str, Any],
    node_limit: int = 500_000,
    event_days: dict[str, str] | None = None,
) -> Chromosome | None:
    """Find a valid morning-first seed for the genetic population."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    targets = _daily_targets(events, settings)
    section_hours = _section_period_hours(events)
    if any(total > 42 for total in section_hours.values()):
        return None

    loads: Counter[str] = Counter()
    subject_totals: Counter[str] = Counter()
    subject_day_counts: Counter[tuple[str, str, str]] = Counter()
    used_faculty: set[tuple[str, str]] = set()
    used_rooms: set[tuple[str, str]] = set()
    used_sections: set[tuple[str, str]] = set()
    section_slot_events: dict[tuple[str, str], list[dict[str, Any]]] = {}
    section_period_counts: dict[tuple[str, str, int], int] = Counter()
    section_day_periods: dict[tuple[str, str], set[int]] = {}
    chosen: list[Gene | None] = [None] * len(events)
    remaining = set(range(len(events)))
    visited = 0

    def legal_choices(event_index: int) -> list[Gene]:
        event = events[event_index]
        duration = int(event.get("duration", 1))
        choices: list[Gene] = []
        for gene in domains[event_index]:
            slot_id, faculty_id, room_id = gene
            slot = SLOT_BY_ID[slot_id]
            day = str(slot["day"])
            if event_days and event_days[event["event_id"]] != day:
                continue
            period_number = int(slot["period_number"])
            target = targets[(event["section"], day)]
            used_periods = section_day_periods.setdefault(
                (event["section"], day), set()
            )
            existing = section_slot_events.get(
                (event["section"], slot_id),
                [],
            )
            if subject_day_counts[
                (event["section"], day, event["subject_code"])
            ]:
                continue
            if existing:
                if not _lab_pair(event, existing):
                    continue
            elif period_number != len(used_periods) + 1:
                continue
            occupied_slot_ids = [
                SLOT_BY_DAY_PERIOD[(day, period)]
                for period in range(period_number, period_number + duration)
            ]
            if any(
                (event["section"], occupied) in used_sections
                for occupied in occupied_slot_ids
            ) and not existing:
                continue
            if period_number + duration - 1 > target:
                continue
            if any(
                (faculty_id, occupied) in used_faculty
                for occupied in occupied_slot_ids
            ):
                continue
            if any((room_id, occupied) in used_rooms for occupied in occupied_slot_ids):
                continue
            if loads[faculty_id] + duration > int(
                faculty_by_id[faculty_id]["max_weekly_workload"]
            ):
                continue
            if (
                settings.get("enable_saturday_rule", True)
                and day == "Saturday"
                and is_main_subject(event)
            ):
                continue
            choices.append(gene)
        return choices

    def search() -> bool:
        nonlocal visited
        if not remaining:
            return True
        if visited >= node_limit:
            return False
        visited += 1

        best_index = -1
        best_choices: list[Gene] | None = None
        for index in sorted(remaining):
            choices = legal_choices(index)
            if not choices:
                continue
            event_key = (
                len(choices),
                -int(events[index].get("duration", 1)),
                events[index]["subject_code"],
                events[index]["event_id"],
            )
            if best_choices is None or event_key < (
                len(best_choices),
                -int(events[best_index].get("duration", 1)),
                events[best_index]["subject_code"],
                events[best_index]["event_id"],
            ):
                best_index, best_choices = index, choices

        if best_choices is None:
            return False

        assert best_choices is not None
        event = events[best_index]
        duration = int(event.get("duration", 1))
        best_choices.sort(
            key=lambda gene: (
                len(
                    section_day_periods.get(
                        (event["section"], SLOT_BY_ID[gene[0]]["day"]),
                        set(),
                    )
                ),
                active_weekdays(settings).index(SLOT_BY_ID[gene[0]]["day"]),
                subject_day_counts[
                    (
                        event["section"],
                        SLOT_BY_ID[gene[0]]["day"],
                        event["subject_code"],
                    )
                ],
                subject_totals[event["subject_code"]],
                loads[gene[1]],
                SLOT_BY_ID[gene[0]]["period_number"],
                gene[1],
                gene[2],
            )
        )
        remaining.remove(best_index)
        for gene in best_choices:
            slot_id, faculty_id, room_id = gene
            slot = SLOT_BY_ID[slot_id]
            day = str(slot["day"])
            period_number = int(slot["period_number"])
            occupied_periods = range(period_number, period_number + duration)
            occupied_slot_ids = [
                SLOT_BY_DAY_PERIOD[(day, period)] for period in occupied_periods
            ]
            chosen[best_index] = gene
            loads[faculty_id] += duration
            subject_totals[event["subject_code"]] += 1
            subject_day_counts[
                (event["section"], day, event["subject_code"])
            ] += 1
            used_periods = section_day_periods[(event["section"], day)]
            for occupied_period in occupied_periods:
                key = (event["section"], day, occupied_period)
                section_period_counts[key] += 1
                used_periods.add(occupied_period)
            section_slot_events.setdefault(
                (event["section"], slot_id), []
            ).append(event)
            for occupied in occupied_slot_ids:
                used_faculty.add((faculty_id, occupied))
                used_rooms.add((room_id, occupied))
                used_sections.add((event["section"], occupied))
            if search():
                return True
            for occupied in occupied_slot_ids:
                used_faculty.remove((faculty_id, occupied))
                used_rooms.remove((room_id, occupied))
                used_sections.remove((event["section"], occupied))
            section_slot_events[(event["section"], slot_id)].pop()
            for occupied_period in occupied_periods:
                key = (event["section"], day, occupied_period)
                section_period_counts[key] -= 1
                if section_period_counts[key] == 0:
                    used_periods.remove(occupied_period)
            loads[faculty_id] -= duration
            subject_day_counts[
                (event["section"], day, event["subject_code"])
            ] -= 1
            subject_totals[event["subject_code"]] -= 1
            chosen[best_index] = None
        remaining.add(best_index)
        return False

    if search():
        return [gene for gene in chosen if gene is not None]
    return None


def _greedy_seed(
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    settings: dict[str, Any],
    enforce_subject_rules: bool = True,
    rng: random.Random | None = None,
) -> Chromosome | None:
    """Build a legal, morning-first seed using constrained earliest-slot placement."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    loads: Counter[str] = Counter()
    used_faculty: set[tuple[str, str]] = set()
    used_rooms: set[tuple[str, str]] = set()
    used_sections: set[tuple[str, str]] = set()
    subject_day_counts: Counter[tuple[str, str, str]] = Counter()
    section_slot_events: dict[tuple[str, str], list[dict[str, Any]]] = {}
    section_day_periods: dict[tuple[str, str], set[int]] = {}
    targets = _daily_targets(events, settings)
    chosen: list[Gene | None] = [None] * len(events)
    rng = rng or random.Random()
    section_order = list(dict.fromkeys(event["section"] for event in events))
    rng.shuffle(section_order)
    for section in section_order:
        section_indices = [
            index
            for index, event in enumerate(events)
            if event["section"] == section
        ]
        section_indices.sort(
            key=lambda index: (
                -int(events[index].get("duration", 1)),
                events[index].get("course_type") != "Lab",
                events[index]["subject_code"],
                rng.random(),
            )
        )
        for event_index in section_indices:
            event = events[event_index]
            duration = int(event.get("duration", 1))
            candidates = sorted(
                domains[event_index],
                key=lambda gene: (
                    len(
                        section_day_periods.get(
                            (event["section"], SLOT_BY_ID[gene[0]]["day"]),
                            set(),
                        )
                    ),
                    active_weekdays(settings).index(SLOT_BY_ID[gene[0]]["day"]),
                    SLOT_BY_ID[gene[0]]["period_number"],
                    loads[gene[1]],
                    gene[1],
                    gene[2],
                    rng.random(),
                ),
            )
            selected: Gene | None = None
            for gene in candidates:
                slot_id, faculty_id, room_id = gene
                slot = SLOT_BY_ID[slot_id]
                day = str(slot["day"])
                period_number = int(slot["period_number"])
                if period_number + duration - 1 > targets[(section, day)]:
                    continue
                occupied_slot_ids = [
                    SLOT_BY_DAY_PERIOD[(day, period)]
                    for period in range(period_number, period_number + duration)
                ]
                used_periods = section_day_periods.setdefault(
                    (section, day), set()
                )
                existing = section_slot_events.get((section, slot_id), [])
                if (
                    enforce_subject_rules
                    and subject_day_counts[
                        (section, day, event["subject_code"])
                    ]
                ):
                    continue
                if existing:
                    if not _lab_pair(event, existing):
                        continue
                elif period_number != len(used_periods) + 1:
                    continue
                if any(
                    (section, occupied) in used_sections
                    for occupied in occupied_slot_ids
                ) and not existing:
                    continue
                if any(
                    (faculty_id, occupied) in used_faculty
                    for occupied in occupied_slot_ids
                ):
                    continue
                if any(
                    (room_id, occupied) in used_rooms
                    for occupied in occupied_slot_ids
                ):
                    continue
                if loads[faculty_id] + duration > int(
                    faculty_by_id[faculty_id]["max_weekly_workload"]
                ):
                    continue
                if (
                    enforce_subject_rules
                    and
                    settings.get("enable_saturday_rule", True)
                    and day == "Saturday"
                    and is_main_subject(event)
                ):
                    continue
                selected = gene
                break
            if selected is None:
                return None
            slot_id, faculty_id, room_id = selected
            slot = SLOT_BY_ID[slot_id]
            day = str(slot["day"])
            period_number = int(slot["period_number"])
            occupied_slot_ids = [
                SLOT_BY_DAY_PERIOD[(day, period)]
                for period in range(period_number, period_number + duration)
            ]
            chosen[event_index] = selected
            if enforce_subject_rules:
                subject_day_counts[
                    (section, day, event["subject_code"])
                ] += 1
            loads[faculty_id] += duration
            section_day_periods[(section, day)].update(
                range(period_number, period_number + duration)
            )
            section_slot_events.setdefault((section, slot_id), []).append(event)
            for occupied in occupied_slot_ids:
                used_faculty.add((faculty_id, occupied))
                used_rooms.add((room_id, occupied))
                used_sections.add((section, occupied))
    return [gene for gene in chosen if gene is not None]


def _repair_chromosome(
    chromosome: Chromosome,
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    settings: dict[str, Any],
    rng: random.Random,
) -> Chromosome | None:
    """Repair a crossed or mutated chromosome without allowing hard conflicts."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    targets = _daily_targets(events, settings)
    loads: Counter[str] = Counter()
    used_faculty: set[tuple[str, str]] = set()
    used_rooms: set[tuple[str, str]] = set()
    section_slot_events: dict[tuple[str, str], list[dict[str, Any]]] = {}
    section_day_periods: dict[tuple[str, str], set[int]] = {}
    subject_day_counts: Counter[tuple[str, str, str]] = Counter()
    repaired: Chromosome = []

    event_order = list(range(len(events)))
    rng.shuffle(event_order)
    for event_index in event_order:
        event = events[event_index]
        duration = int(event.get("duration", 1))
        candidates = [chromosome[event_index]]
        candidates.extend(rng.sample(domains[event_index], min(24, len(domains[event_index]))))
        selected: Gene | None = None
        for gene in candidates:
            slot_id, faculty_id, room_id = gene
            slot = SLOT_BY_ID[slot_id]
            day = str(slot["day"])
            period_number = int(slot["period_number"])
            used_periods = section_day_periods.setdefault(
                (event["section"], day), set()
            )
            existing = section_slot_events.get((event["section"], slot_id), [])
            if subject_day_counts[
                (event["section"], day, event["subject_code"])
            ]:
                continue
            if existing:
                if not _lab_pair(event, existing):
                    continue
            elif period_number != len(used_periods) + 1:
                continue
            if period_number + duration - 1 > targets[(event["section"], day)]:
                continue
            occupied_slot_ids = [
                SLOT_BY_DAY_PERIOD[(day, period)]
                for period in range(period_number, period_number + duration)
            ]
            if any(
                (faculty_id, occupied) in used_faculty
                for occupied in occupied_slot_ids
            ):
                continue
            if any((room_id, occupied) in used_rooms for occupied in occupied_slot_ids):
                continue
            if loads[faculty_id] + duration > int(
                faculty_by_id[faculty_id]["max_weekly_workload"]
            ):
                continue
            if (
                settings.get("enable_saturday_rule", True)
                and day == "Saturday"
                and is_main_subject(event)
            ):
                continue
            available = faculty_by_id[faculty_id].get("available_slots", [])
            if available and not set(occupied_slot_ids).issubset(set(available)):
                continue
            selected = gene
            break
        if selected is None:
            return None

        slot_id, faculty_id, room_id = selected
        slot = SLOT_BY_ID[slot_id]
        day = str(slot["day"])
        period_number = int(slot["period_number"])
        occupied_slot_ids = [
            SLOT_BY_DAY_PERIOD[(day, period)]
            for period in range(period_number, period_number + duration)
        ]
        repaired.append(selected)
        subject_day_counts[
            (event["section"], day, event["subject_code"])
        ] += 1
        loads[faculty_id] += duration
        section_day_periods[(event["section"], day)].update(
            range(period_number, period_number + duration)
        )
        section_slot_events.setdefault((event["section"], slot_id), []).append(event)
        for occupied in occupied_slot_ids:
            used_faculty.add((faculty_id, occupied))
            used_rooms.add((room_id, occupied))
    return repaired


def _fitness_details(
    chromosome: Chromosome,
    events: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    settings: dict[str, Any],
) -> tuple[float, list[dict[str, str]]]:
    rows = timetable_rows(events, chromosome, faculties, rooms)
    issues = validate_timetable(rows, faculties, rooms, subjects, settings)
    if issues:
        return 0.0, issues

    section_periods: dict[tuple[str, str], set[int]] = {}
    faculty_loads: Counter[str] = Counter()
    subject_day_counts: Counter[tuple[str, str, str]] = Counter()
    for row in rows:
        section_periods.setdefault(
            (row["section"], row["day"]), set()
        ).update(
            range(row["period_number"], row["end_period_number"] + 1)
        )
        faculty_loads[row["faculty_id"]] += int(row["duration"])
        subject_day_counts[
            (row["section"], row["day"], row["subject_code"])
        ] += 1

    gap_penalty = 0
    for periods in section_periods.values():
        if periods:
            gap_penalty += max(periods) - len(periods)
    load_values = [
        faculty_loads[faculty["faculty_id"]]
        for faculty in faculties
    ]
    load_variance = statistics.pstdev(load_values) if len(load_values) > 1 else 0.0
    repeat_penalty = sum(count - 1 for count in subject_day_counts.values())
    fitness = 100.0 - gap_penalty * 5.0 - load_variance * 2.0 - repeat_penalty * 1.5
    return max(0.0, fitness), []


def _tournament(
    population: list[Chromosome],
    scores: dict[int, float],
    rng: random.Random,
) -> Chromosome:
    candidates = rng.sample(range(len(population)), min(4, len(population)))
    winner = max(candidates, key=lambda index: scores[index])
    return population[winner][:]


def _crossover(
    parent_a: Chromosome,
    parent_b: Chromosome,
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    settings: dict[str, Any],
    rng: random.Random,
) -> Chromosome:
    cut = rng.randint(1, max(1, len(parent_a) - 1))
    child = parent_a[:cut] + parent_b[cut:]
    repaired = _repair_chromosome(
        child,
        events,
        domains,
        faculties,
        settings,
        rng,
    )
    return repaired if repaired is not None else parent_a[:]


def _mutate(
    chromosome: Chromosome,
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    settings: dict[str, Any],
    rng: random.Random,
) -> Chromosome:
    mutated = chromosome[:]
    event_index = rng.randrange(len(mutated))
    mutated[event_index] = rng.choice(domains[event_index])
    repaired = _repair_chromosome(
        mutated,
        events,
        domains,
        faculties,
        settings,
        rng,
    )
    return repaired if repaired is not None else chromosome[:]


def _genetic_search(
    seed: Chromosome,
    events: list[dict[str, Any]],
    domains: list[list[Gene]],
    faculties: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    settings: dict[str, Any],
    population_size: int,
    generations: int,
    rng: random.Random,
) -> tuple[Chromosome, float, int]:
    population = [seed[:]]
    while len(population) < population_size:
        population.append(_mutate(seed, events, domains, faculties, settings, rng))

    best = seed[:]
    best_fitness = 0.0
    for generation in range(generations):
        scores: dict[int, float] = {}
        for index, chromosome in enumerate(population):
            score, issues = _fitness_details(
                chromosome,
                events,
                faculties,
                rooms,
                subjects,
                settings,
            )
            scores[index] = score
            if not issues and score > best_fitness:
                best, best_fitness = chromosome[:], score
        ranked = sorted(range(len(population)), key=lambda index: scores[index], reverse=True)
        elite = [population[index][:] for index in ranked[:2]]
        next_population = elite
        while len(next_population) < population_size:
            parent_a = _tournament(population, scores, rng)
            parent_b = _tournament(population, scores, rng)
            child = _crossover(
                parent_a,
                parent_b,
                events,
                domains,
                faculties,
                settings,
                rng,
            )
            if rng.random() < 0.25:
                child = _mutate(
                    child,
                    events,
                    domains,
                    faculties,
                    settings,
                    rng,
                )
            score, issues = _fitness_details(
                child,
                events,
                faculties,
                rooms,
                subjects,
                settings,
            )
            next_population.append(child if not issues else seed[:])
            if not issues and score > best_fitness:
                best, best_fitness = child[:], score
        population = next_population
    return best, best_fitness, generations


def generate_timetable_result(
    faculties: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    population_size: int = 48,
    generations: int = 50,
    seed: int | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a valid timetable and return fitness and conflict diagnostics."""
    settings = settings or {}
    if not subjects:
        raise SchedulingError("Add at least one subject before generating a timetable.")
    if not faculties:
        raise SchedulingError("Add at least one faculty member before generating a timetable.")
    if not rooms:
        raise SchedulingError("Add at least one classroom before generating a timetable.")

    events = build_events(subjects, faculties)
    minimum = int(settings.get("minimum_weekly_workload", 0))
    if settings.get("enforce_minimum_weekly_workload", False) and minimum > 0:
        eligible_loads: Counter[str] = Counter()
        for event in events:
            for faculty_id in event["eligible_faculty"]:
                eligible_loads[faculty_id] += int(event.get("duration", 1))
        under_minimum = [
            f"{faculty['name']} (up to {eligible_loads[faculty['faculty_id']]} periods)"
            for faculty in faculties
            if eligible_loads[faculty["faculty_id"]] < minimum
        ]
        if under_minimum:
            listed = ", ".join(under_minimum[:5])
            if len(under_minimum) > 5:
                listed += f", and {len(under_minimum) - 5} more"
            raise SchedulingError(
                f"The {minimum}-period faculty minimum is not achievable with the "
                f"current subject assignments: {listed}. Lower the minimum or reassign "
                "subjects to these faculty members."
            )
    domains = _domains(events, faculties, rooms, settings)
    rng = random.Random(seed)
    seed_chromosome = None
    for attempt in range(200):
        candidate = _greedy_seed(
            events,
            domains,
            faculties,
            settings,
            enforce_subject_rules=True,
            rng=random.Random(rng.randrange(2**32)),
        )
        if candidate is not None and not validate_timetable(
            timetable_rows(events, candidate, faculties, rooms),
            faculties,
            rooms,
            subjects,
            settings,
        ):
            seed_chromosome = candidate
            break
    if seed_chromosome is None:
        event_days = _day_assignments(events, settings)
        seed_chromosome = _backtracking_schedule(
            events,
            domains,
            faculties,
            settings,
            node_limit=20_000,
            event_days=event_days,
        )
    if seed_chromosome is None:
        raise SchedulingError(
            "No clash-free, morning-first timetable was found. Check faculty availability, "
            "maximum workloads, room types, subject hours, and selected sections."
        )
    seed_issues = validate_timetable(
        timetable_rows(events, seed_chromosome, faculties, rooms),
        faculties,
        rooms,
        subjects,
        settings,
    )
    if seed_issues:
        details = "; ".join(issue["message"] for issue in seed_issues[:3])
        raise SchedulingError(f"No timetable satisfies the current constraints: {details}")

    population_size = max(12, min(int(population_size), 72))
    generations = max(1, min(int(generations), 100))
    best, fitness_score, completed_generations = _genetic_search(
        seed_chromosome,
        events,
        domains,
        faculties,
        rooms,
        subjects,
        settings,
        population_size,
        generations,
        rng,
    )
    rows = timetable_rows(events, best, faculties, rooms)
    issues = validate_timetable(rows, faculties, rooms, subjects, settings)
    if issues:
        rows = timetable_rows(events, seed_chromosome, faculties, rooms)
        issues = validate_timetable(rows, faculties, rooms, subjects, settings)
        fitness_score, _ = _fitness_details(
            seed_chromosome,
            events,
            faculties,
            rooms,
            subjects,
            settings,
        )
    if issues:
        details = "; ".join(issue["message"] for issue in issues[:3])
        raise SchedulingError(f"The scheduler produced an invalid timetable: {details}")
    return {
        "rows": rows,
        "fitness_score": round(fitness_score, 2),
        "conflicts": issues,
        "population_size": population_size,
        "generations": completed_generations,
        "method": "genetic_algorithm",
        "selection": "tournament",
        "crossover": "one-point with repair",
        "mutation": "random gene with repair",
    }


def generate_timetable(
    faculties: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    population_size: int = 48,
    generations: int = 50,
    seed: int | None = None,
    settings: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Generate a valid timetable, preserving the existing rows-only API."""
    return generate_timetable_result(
        faculties,
        subjects,
        rooms,
        population_size=population_size,
        generations=generations,
        seed=seed,
        settings=settings,
    )["rows"]
