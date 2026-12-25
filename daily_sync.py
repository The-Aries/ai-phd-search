"""Refresh every scheduled region once and record which sources were read.

Usage: python daily_sync.py [--data-dir DIR] [--region CODE ...]

Regions run one after another, because a data directory admits one refresh at a time.
DIR/sync/ keeps the last log of each region, `state.json` and `status.md`. The exit code is 1
when a region ends without a result or when a source could not be read for STALE_DAYS days.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAMES = {"de": "Germany", "nl": "Netherlands", "ch": "Switzerland", "at": "Austria", "no": "Norway", "se": "Sweden",
         "dk": "Denmark", "fi": "Finland", "is": "Iceland", "lu": "Luxembourg", "be": "Belgium", "fr": "France",
         "ie": "Ireland", "es": "Spain", "it": "Italy", "pt": "Portugal"}
OPTIONS = {"de": ("--verify-details", "24", "--verify-official", "36")}
STALE_DAYS = 3
TIME_LIMIT = 90 * 60
_SOURCE = re.compile(r"^\[[^]]+\] ([^:]+): (complete|partial|failed), \d+ listed", re.M)
_BOARD = re.compile(r"^\[[^]]+\] ([^:]+): (\d+) (?:candidates|doctoral listings)", re.M)


def read_log(text):
    """Outcome of every source in the log of one region, and the number of new positions."""
    sources = dict(_SOURCE.findall(text))
    sources |= {name: "complete" if int(count) else "failed" for name, count in _BOARD.findall(text)}
    return sources, sum(map(int, re.findall(r"(\d+) new ingested", text)))


def run(region, folder, data_dir, time_limit=TIME_LIMIT):
    """Refresh one region; returns its log, also when the time limit ends it."""
    command = [sys.executable, str(ROOT / "ai_phd_search.py"), "--data-dir", str(data_dir), "scrape", "--region", region, *OPTIONS.get(region, ())]
    path = folder / f"{region}.log"
    with open(path, "w", encoding="utf-8") as log:
        try:
            subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=time_limit, check=False)
        except subprocess.TimeoutExpired:
            log.write(f"\nStopped after {time_limit} seconds\n")
    return path.read_text(encoding="utf-8")


def record(state, region, sources, today):
    """Keep the day on which each source was last read; a new source starts with today."""
    known = state.setdefault(region, {})
    for name, outcome in sources.items():
        if outcome != "failed" or name not in known:
            known[name] = today.isoformat()


def stale(state, today):
    limit = (today - datetime.timedelta(days=STALE_DAYS)).isoformat()
    return [(region, name, day) for region, known in state.items() for name, day in known.items() if day <= limit]


def report(rows, old, finished):
    """Status page: one line per region, then the sources that need attention."""
    lines = ["# Daily sync", "", f"Finished {finished}", "", "| Region | Sources read | Not or partly read | New positions |", "|---|---|---|---|"]
    for region, sources, new in rows:
        missing = [f"{name} ({outcome})" for name, outcome in sources.items() if outcome != "complete"]
        read = sum(outcome != "failed" for outcome in sources.values())
        lines.append(f"| {NAMES[region]} | {f'{read} of {len(sources)}' if sources else 'no result, see log'} | {', '.join(missing)} | {new} |")
    lines += ["", f"## Not read for {STALE_DAYS} days or more", ""]
    lines += [f"- {NAMES[region]}: {name}, last read {day}" for region, name, day in old] or ["None."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=ROOT)
    parser.add_argument("--region", action="append", choices=NAMES)
    args = parser.parse_args(argv)
    data_dir = args.data_dir.resolve()
    folder = data_dir / "sync"
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    rows = []
    for region in args.region or NAMES:
        sources, new = read_log(run(region, folder, data_dir))
        record(state, region, sources, datetime.date.today())
        state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
        rows.append((region, sources, new))
        print(f"{NAMES[region]}: {len(sources)} sources, {new} new", flush=True)
    old = stale(state, datetime.date.today())
    (folder / "status.md").write_text(report(rows, old, datetime.datetime.now().astimezone().isoformat(" ", "minutes")), encoding="utf-8")
    return int(bool(old) or any(not sources for _, sources, _ in rows))


if __name__ == "__main__":
    sys.exit(main())
