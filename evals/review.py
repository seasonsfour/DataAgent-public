"""Export an immutable case sheet, then reconcile human labels by case and reviewer."""
import argparse
import base64
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "business_review_v1.jsonl"
SPLITS = ("dev", "holdout")
SNAPSHOT = "demo-a-2026h1-v1"
GAP = "demo-a-2026h1-gap-v1"
FIELDS = ("id", "split", "category", "workspace", "dataset", "snapshot", "semantic_version",
          "context", "question", "expected_route", "expected_policy", "required_keywords",
          "reference_sql", "params", "expected_columns", "expected_units", "expected_chart",
          "ordered", "limit", "truncated", "expected_rows")
HEADER = (*FIELDS, "case_sha256", "reviewer", "decision", "notes")


def digest(case):
    return hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def load_cases(path=CASES):
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if (len({c["id"] for c in cases}) != len(cases)
            or len({(c["question"], json.dumps(c["context"])) for c in cases}) != len(cases)):
        raise ValueError("Duplicate case id or question/context")
    for split, counts in zip(SPLITS, [(25, 13, 10, 12), (25, 12, 10, 13)]):
        expected = dict(zip(("single", "filters", "dialogue", "boundary"), counts))
        if Counter(c["category"] for c in cases if c["split"] == split) != expected:
            raise ValueError(f"Unexpected category counts in {split}")
    for c in cases:
        if (c["split"] not in SPLITS or c["version"] != 1 or c["semantic_version"] != 1
                or c["workspace"] != "workspace-a" or c["dataset"] != "dataset-a"
                or c["snapshot"] not in (SNAPSHOT, GAP)
                or bool(c["context"]) != (c["category"] == "dialogue")
                or c["expected_route"] not in ("query", "clarify", "unsupported")):
            raise ValueError(f"Invalid case metadata: {c['id']}")
        for turn in c["context"]:
            if not (turn["question"] and bool(turn.get("confirmed_plan")) != bool(turn.get("clarification"))):
                raise ValueError(f"Incomplete conversation: {c['id']}")
        if c["expected_route"] == "query":
            if (not c["reference_sql"].startswith("SELECT ") or not c["params"]
                    or not c["expected_columns"] or not c["expected_units"]
                    or c["expected_chart"] not in ("metric", "bar", "line", "table")
                    or not isinstance(c["expected_rows"], list) or not 1 <= c["limit"] <= 200
                    or not isinstance(c["ordered"], bool)):
                raise ValueError(f"Incomplete query label: {c['id']}")
        elif not c["expected_policy"] or not c["required_keywords"] or c.get("reference_sql"):
            raise ValueError(f"Incomplete policy label: {c['id']}")
    return cases


def frozen(case):
    def cell(value):
        if isinstance(value, str):
            return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
        if isinstance(value, bool):
            return str(value).upper()  # Preserve spreadsheet boolean round trips.
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    return {**{f: cell(case.get(f, "")) for f in FIELDS}, "case_sha256": digest(case)}


def export(cases, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, HEADER)
        writer.writeheader()
        writer.writerows(map(frozen, cases))


def export_html(cases, path):
    """Keep exact CSV cells alongside typed cases, independent of JS number formatting."""
    data = {"version": digest(cases), "cases": cases, "header": HEADER,
            "cells": [[frozen_row[k] for k in HEADER[:-3]] for frozen_row in map(frozen, cases)]}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = (ROOT / "review.html").read_text(encoding="utf-8")
    script = template.split("<script>", 1)[1].split("</script>", 1)[0]
    signature = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    page = template.replace("__SCRIPT_HASH__", signature).replace("__REVIEW_PAYLOAD__", payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="\n", encoding="utf-8") as stream:
        stream.write(page)


def summarize(cases, paths=()):
    labels = {c["id"]: frozen(c) for c in cases}
    votes = defaultdict(dict)
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != list(HEADER):
                raise ValueError(f"Unexpected columns in {path.name}")
            for row in reader:
                key = row["id"]
                if (key not in labels or None in row or None in row.values()
                        or any(row[k] != v for k, v in labels[key].items())):
                    raise ValueError(f"Unknown or modified case {key} in {path.name}")
                reviewer = row["reviewer"].strip().casefold()
                decision = row["decision"].strip().lower()
                notes = row["notes"].strip()
                if not (reviewer or decision or notes):
                    continue
                if not reviewer or decision not in ("approve", "revise") or (decision == "revise" and not notes):
                    raise ValueError(f"Missing reviewer, decision or revision notes for {key}")
                if reviewer in votes[key]:
                    raise ValueError(f"Duplicate reviewer for {key}")
                votes[key][reviewer] = decision
    by_split = {}
    for split in SPLITS:
        ids = [c["id"] for c in cases if c["split"] == split]
        status = {"total": len(ids), "pending": 0, "approved": 0, "revise": [], "conflicts": []}
        for key in ids:
            decisions = set(votes[key].values())
            if len(decisions) > 1:
                status["conflicts"].append(key)
            elif "revise" in decisions:
                status["revise"].append(key)
            else:
                status["approved" if decisions else "pending"] += 1
        by_split[split] = status
    approved = sum(r["approved"] for r in by_split.values())
    return {"total": len(cases), "approved": approved, "all_approved": approved == len(cases),
            "distinct_reviewers": len({name for entries in votes.values() for name in entries}),
            "splits": by_split}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    writers = {"export": export, "html": export_html}
    for name in writers:
        sheet = sub.add_parser(name)
        sheet.add_argument("path", type=Path)
        sheet.add_argument("--split", choices=SPLITS)
    report = sub.add_parser("summarize")
    report.add_argument("sheets", nargs="+", type=Path)
    report.add_argument("--require-approved", action="store_true")
    args = parser.parse_args()
    cases = load_cases()
    if args.command in writers:
        writers[args.command]([c for c in cases if not args.split or c["split"] == args.split], args.path)
    else:
        result = summarize(cases, args.sheets)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.require_approved and not result["all_approved"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
