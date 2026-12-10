"""M4: write the synthetic manuals of the controlled evaluation dataset (decisions D2).

Three manuals (OM-A, OM-C, OM-D) of an invented helicopter operator, with evidence planted for
the assessment cases in evals/datasets/assessment_cases.json: covered, partial, contradicted
and missing obligations; evidence in one section, spread across manuals, behind a typed
cross-reference, or under a condition. All text is invented (CLAUDE.md hard rules). Every
expected outcome is fixed in the cases file and approved by the owner, never taken from system
output.

Usage (from the repo root; python-docx comes with the worker's environment):
  uv run --project ai-worker python evals/m4_manuals.py <output folder> [--paths <file.json>]
--paths also writes every section path each manual contains, for evals/eval_dataset.py.
"""

import argparse
import json
from pathlib import Path

from synthetic_manuals import write_manual

# (level, text) per numbered paragraph; level None = unnumbered text; a list = a table.
# Comments name the case (C..) or requirement (EVAL-...) an item is planted for.
OM_A = [
    (0, "Administration and Control"),
    (1, "Amendments"),
    (2, "Amendments to this manual are approved by the Quality Manager before distribution."),
    (2, "Each manual holder inserts an amendment within 7 days of receiving it."),
    (0, "Organisation and Responsibilities"),
    (1, "Management"),
    (
        2,
        "The Accountable Manager ensures that every operation can be financed and carried out "
        "to the standard required by the Authority.",
    ),
    (2, "The Nominated Person Flight Operations supervises crew scheduling and flight safety."),
    (0, "Operating Procedures"),
    (1, "Fuel Policy"),
    (None, "The commander is responsible for the fuel plan of every flight."),
    (  # C01 covered
        2,
        "Final reserve fuel is sufficient for 30 minutes of flight at holding speed at 1,500 ft "
        "above the destination.",
    ),
    (2, "Contingency fuel is 5% of the planned trip fuel."),  # C02: no minimum stated
    (2, "Alternate fuel is carried whenever the flight plan requires a destination alternate."),
    (2, "Fuel checks in flight."),
    (3, "The commander checks the fuel remaining at least every 30 minutes."),
    (
        3,
        "When the fuel remaining falls below the planned value, the commander plans a landing "
        "at the nearest suitable site.",
    ),
    (2, "Extra fuel may be added at the commander's discretion for expected delays."),
    (  # C04: the reference to follow
        2,
        "Fuel records (fuel plan, fuel uplift and in-flight fuel checks) are retained as stated "
        "in Part A 4.1.c.",
    ),
    (1, "Ground Handling"),
    (2, "Refuelling."),
    (  # C03 contradicted: the requirement asks for rotors stopped
        3,
        "Refuelling with passengers on board is permitted with the rotors turning, provided "
        "that the commander remains at the controls.",
    ),
    (3, "A fire guard with a suitable extinguisher stands by during every refuelling."),  # C03
    (2, "The fuel uplift of each refuelling is recorded in the journey log."),
    (1, "Night Operations"),
    (  # C06, first of two manuals
        2,
        "Night vision goggles (NVG) are used only by crew members who completed NVG training.",
    ),
    (2, "Recurrent NVG training follows Part D 2.2.b."),  # C09: the reference to follow
    (2, "Before each flight the NVG are inspected for damage and their batteries are checked."),
    (0, "Flight and Duty Time Limitations"),
    (1, "Limits"),
    (2, "The maximum flight duty period is 14 hours."),  # C05 contradicted: 13 required
    (2, "Before each flight duty period a crew member has a rest period of at least 12 hours."),
    (2, "A crew member flies no more than 100 hours in any 28 consecutive days."),
    (2, "Each crew member has at least 4 days off in every calendar month."),
    (2, "Commander's discretion."),
    (  # C11, condition
        3,
        "In unforeseen circumstances that arise after reporting for duty, the commander may "
        "extend the flight duty period by up to 2 hours.",
    ),
    (  # C11
        3,
        "Each extension is reported in writing to the Nominated Person Flight Operations "
        "within 24 hours.",
    ),
    (2, "Standby at the operator's premises counts as duty."),
    (0, "Records"),
    (1, "Retention"),
    (2, "Journey logs are retained for 24 months after the flight."),
    (2, "Flight time and duty time records are retained for 24 months."),  # C08, first manual
    (2, "Fuel records are retained for 3 months."),  # C04 evidence (reached from 2.1.f)
    (  # C10 evidence (reached from Part D 3.1.a); checking records are not mentioned
        2,
        "Training records of each crew member are retained for 3 years after the crew member "
        "leaves the operator.",
    ),
    (2, "Mass and balance documentation is retained for 3 months."),
    (1, "Documents Carried"),
    (2, "The following documents are carried on every flight:"),  # C07: no copy of the AOC
    (3, "The flight manual of the helicopter."),
    (3, "The journey log."),  # C07
    (3, "The certificate of registration and the certificate of airworthiness."),
]

OM_C = [
    (0, "General"),
    (1, "Area of Operation"),
    (2, "Operations are conducted within the national airspace by day and at night with NVG."),
    (0, "Night Flight Procedures"),
    (1, "Preparation"),
    (  # C06, second manual
        2,
        "Before each NVG flight the commander checks that the cockpit and cabin lighting is "
        "NVG compatible.",
    ),
    (2, "The transition from unaided to aided flight is made in stabilised level flight."),
    (1, "Charts"),
    (2, "Current aeronautical charts for the planned route are carried on every flight."),  # C07
    (0, "Medical Transport Operations"),
    (1, "Shifts"),
    (2, "A medical transport shift lasts no more than 24 hours."),
    (2, "Rest records of shift crews are retained for 12 months."),  # C08 contradicted: 24
]

OM_D = [
    (0, "Training Programmes"),
    (1, "Conversion"),
    (2, "A new pilot completes the operator conversion course before line flying."),
    (2, "Instructors hold an instructor rating and are approved by the Head of Training."),
    (1, "Checking"),
    (2, "Each pilot completes a line check every 12 months."),  # C12: the checker not stated
    (2, "Each pilot completes two proficiency checks every 12 months, one in a simulator."),
    (
        2,
        "A pilot carries passengers only after 3 take-offs and 3 landings within the previous "
        "90 days.",
    ),
    (0, "Specialised Training"),
    (1, "Crew Resource Management"),
    (2, "CRM training is given every 12 months to all crew members."),
    (2, "The CRM syllabus is:"),
    ([["Topic", "Hours"], ["Communication", "2"], ["Workload", "1"], ["Decision making", "2"]]),
    (1, "NVG Training"),
    (2, "Initial NVG training consists of 4 hours of ground school and 3 training flights."),
    (2, "Recurrent NVG training is completed every 12 months."),  # C09 evidence (from OM-A)
    (2, "A pilot flies NVG operations only after 3 NVG flights within the previous 90 days."),
    (1, "Emergency Equipment"),
    (2, "Emergency and safety equipment training is completed every 12 months."),
    (0, "Records"),
    (1, "Training Records"),
    (2, "Training records are retained as stated in Part A 4.1.d."),  # C10: the reference
]

# doc_type, file name, content, number of the first chapter (OM-A starts at 0, like the M0 corpus)
MANUALS = [
    ("OM-A", "m4-om-a.docx", OM_A, 0),
    ("OM-C", "m4-om-c.docx", OM_C, 1),
    ("OM-D", "m4-om-d.docx", OM_D, 1),
]

ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]


def section_paths(content: list, chapter_start: int) -> list[str]:
    """The path of every numbered paragraph, as Word numbers it: 2.1.f, 3.1.e.ii, 4.2.a.(A)."""
    counters = [chapter_start - 1, 0, 0, 0, 0]
    labels = [
        str,
        str,
        lambda n: chr(ord("a") + n - 1),
        lambda n: ROMAN[n - 1],
        lambda n: f"({chr(ord('A') + n - 1)})",
    ]
    paths = []
    for item in content:
        if isinstance(item, list) or item[0] is None:
            continue
        level = item[0]
        counters[level] += 1
        counters[level + 1 :] = [0] * (len(counters) - level - 1)
        paths.append(".".join(labels[i](counters[i]) for i in range(level + 1)))
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the M4 synthetic manuals")
    parser.add_argument("folder")
    parser.add_argument("--paths", help="also write every section path per manual to this file")
    args = parser.parse_args()
    folder = Path(args.folder)
    folder.mkdir(parents=True, exist_ok=True)
    for doc_type, name, content, start in MANUALS:
        write_manual(folder / name, doc_type, content, chapter_start=start)
        print(f"written: {folder / name} ({doc_type})")
    if args.paths:
        paths = {doc_type: section_paths(c, start) for doc_type, _, c, start in MANUALS}
        Path(args.paths).write_text(json.dumps(paths, indent=1), encoding="utf-8")
        print(f"written: {args.paths}")


if __name__ == "__main__":
    main()
