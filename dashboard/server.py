"""Local dashboard for positions, doctoral programmes and the user's applications.

Usage: python dashboard/server.py [--data-dir DIR] [--port 8780]

It listens on this computer only. Positions come from jobs.db; what the user enters (status, next step,
notes, own closing date) is stored there too, in fields that the daily sync never writes.
"""
import argparse
import datetime
import functools
import hashlib
import json
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER.parent))

import ai_phd_search as app
import daily_sync
import doctoral_programmes

PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
CLOSED = {"deadline_passed", "removed", "applications_closed"}
NEW_DAYS = 7
PAGE_SIZE = 100
# Broad fields, guessed from words in English, German, Dutch, French, Italian, Spanish and the Nordic languages.
FIELDS = {
    "计算机与人工智能": r"comput|informati[ck]|informatique|software|artificial intel|künstliche intel|intelligence artif|intelligenza artif|machine learn|deep learn|\bA\.?I\b|\bKI\b|\bIA\b|data scien|algorithm|cyber|robot|language model|digital|数据",
    "工程": r"engineer|ingenieur|ingénieur|ingegneri|ingeni|teknik|technik|mechatron|mechani[ck]|elektro|electr[io]|energy|energie|manufactur|construction|bauwes|civil|aerospace|automoti|automation|semiconductor|photovolt|batter|sensor(?!y)|control system",
    "数学与物理": r"mathemat|matemati|mathémat|statisti|physi[ck]|physique|fisica|fysik|quantum|quant|photon|optic|optik|astro|particle|laser|cosmolog|teilchen",
    "化学与材料": r"chemi|chimi|kemi|scheikund|material|matériau|werkstoff|polymer|cataly|kataly|nano|crystal|corrosion|metall",
    "生物与医学": r"biolog|biomed|bioinf|biochem|biotech|medic|medizin|médec|clinic|klini|cancer|tumou?r|onkolog|oncolog|immun|gen[eo]m|genetic|genetik|cell|zell|protein|molecul|molekul|pharma|health|gesund|santé|salute|disease|krank|epidemi|virus|virol|microb|mikrob|cardi|kardi|nurs|patient|surgery|chirurg|dental|sport|veterin|stem cell|therap",
    "心理、认知与神经": r"psycholog|psykolog|psicolog|psychiat|neuro|cogniti|kognit|brain|gehirn|cerveau|\beeg\b|mental|behaviou?r",
    "环境、地球与农业": r"environmental|umwelt|environnement|ambient|miljö|miljø|climat|klima|ecolog|ökolog|ekolog|geolog|geograph|geoscien|geowiss|geophys|hydrolog|ocean|marine|water|wasser|soil|boden|agr[ioa]|forest|forst|plant|pflanz|food|lebensmittel|biodivers|sustainab|nachhaltig|carbon|atmospher|glaci|urban plan",
    "经济与管理": r"econom|ökonom|wirtschaft|ekonomi|business|management|finance|finanz|marketing|accounting|entrepreneur|supply chain|logisti|betriebs|innovation manag|labou?r market",
    "法律、政治与社会": r"\blaw\b|\blegal|recht|\bdroit\b|diritto|juridi|jurid|politic|politik|polic[yi]|govern|soci[oe]log|sozial|social|migration|gender|criminolog|kriminolog|international relation|public admin|anthropolog|demograph|media|communicat|kommunik",
    "人文、教育与艺术": r"histor|geschicht|philosoph|filosof|theolog|religio|linguist|sprach|literatur|littérat|letterat|languag|archaeolog|archäolog|archeolog|cultur|kultur|\barts?\b|kunst|musi[ck]|design|educat|bildung|pädagog|pedagog|didakti|teach|architect|architekt|architett|heritage|humanit|classic|egypt",
}
_FIELDS = {name: re.compile(words, re.I) for name, words in FIELDS.items()}


@functools.lru_cache(maxsize=20000)
def guess_fields(title, subjects="", text=""):
    """Broad fields of a position: every field that the title names, otherwise the most frequent one in the text."""
    head = f"{title} {subjects or ''}"
    found = [name for name, words in _FIELDS.items() if words.search(head)]
    if found:
        return found
    count, name = max((len(words.findall(text or "")), name) for name, words in _FIELDS.items())
    return [name] if count >= 3 else []


def interest_pattern(keywords):
    """Matches a text that holds one of the user's words; a Latin word must begin there, a short one stands alone."""
    parts = []
    for word in filter(None, (keyword.strip() for keyword in keywords)):
        found = re.escape(word)
        parts.append(rf"\b{found}\b" if word.isascii() and len(word) <= 3 else rf"\b{found}" if word[0].isascii() else found)
    return re.compile("|".join(parts), re.I) if parts else None


def programme_key(row):
    """Stays the same when a list is made again, as long as the name of the programme does."""
    name = "|".join(row[column] for column in ("region", "institution", "city", "field_code", "field"))
    return f"programme_{row['region']}_{hashlib.sha1(name.encode()).hexdigest()[:12]}"


class Refused(ValueError):
    """A request that cannot be carried out, with a message for the user."""


class Dashboard:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir).resolve()
        app.set_data_dir(self.data_dir)
        self.keywords_path = self.data_dir / "dashboard-keywords.json"
        with app.db_session():  # Creates tables that an older database does not have.
            pass

    # Reading ------------------------------------------------------------------

    def keywords(self):
        return json.loads(self.keywords_path.read_text(encoding="utf-8")) if self.keywords_path.exists() else []

    def jobs(self):
        today = datetime.date.today()
        with app.read_db_session() as conn:
            rows = app.all_jobs(conn)
        interest, first = interest_pattern(self.keywords()), {}
        for row in rows:
            row["region"] = app.job_region(row["source"]) or "uk"
            row["programme"] = row["source"].startswith("programme:")
            if not row["programme"]:
                first[row["region"]] = min(first.get(row["region"], "9"), row["created_at"][:10])
        fresh = (today - datetime.timedelta(days=NEW_DAYS - 1)).isoformat()
        result = []
        for row in rows:
            excerpt, subjects, added = row.pop("excerpt"), row.pop("subjects"), row.pop("created_at")[:10]
            row["closed"] = row.pop("ad_state") in CLOSED or bool(row["deadline"] and row["deadline"] < today.isoformat())
            row["tracked"] = row["status"] != "unreviewed" or bool(row["next_step"] or row["next_date"] or row["notes"])
            if row["closed"] and not row["tracked"]:
                continue
            row["fields"] = [] if row["programme"] else guess_fields(row["title"], subjects, excerpt)
            row["near"] = bool(interest and interest.search(row["title"]))
            # Positions of the first sync of a country are the starting point, not news.
            row["new"] = not row["programme"] and added > first[row["region"]] and added >= fresh
            for name in app.APPLICATION_FIELDS:
                row[name] = row[name] or ""
            result.append(row)
        return {"today": today.isoformat(), "jobs": result, "keywords": self.keywords(), "fields": list(FIELDS)}

    def job(self, job_id):
        with app.read_db_session() as conn:
            row = app.get_job(conn, job_id)
            if not row:
                raise Refused("没有找到这条记录")
            overview = app.job_overview(conn, row)
            return {**{name: row[name] for name in ("id", "title", "url", "institution", "location", "deadline", "status", "description", "reason", "research_notes")},
                    **app.get_application(conn, row["id"]), "timeline": app.get_timeline(conn, row["id"]),
                    "links": sorted({posting["url"] for posting in app.get_job_postings(conn, row["id"])} - {row["url"]}),
                    "overview": {name: overview.get(name) for name in ("start", "duration", "posted", "industry_signal")}}

    def programmes(self, region="", words="", institution="", near=False, dated=False, offset=0):
        today, interest = datetime.date.today().isoformat(), interest_pattern(self.keywords())
        with app.read_db_session() as conn:
            tracked = {row["id"]: row["status"] for row in app.all_jobs(conn) if row["source"].startswith("programme:")}
        rows = []
        for code in [region] if region else doctoral_programmes.REGIONS:
            if code not in doctoral_programmes.REGIONS:
                raise Refused("没有这个地区")
            rows += doctoral_programmes.search(code, words, institution, today if dated else None)
        if near:
            rows = [row for row in rows if interest and interest.search(row["field"])]
        # Open dates first, then unknown ones; dates that have passed come last.
        rows.sort(key=lambda row: (row["deadline"] != "" and row["deadline"] < today, row["deadline"] or "9999"))
        page = []
        for row in rows[offset:offset + PAGE_SIZE]:
            reason, address = doctoral_programmes.manual_checks(row["region"]).get(row["institution"], ("", ""))
            key = programme_key(row)
            page.append({**{name: row[name] for name in ("region", "institution", "city", "field", "deadline", "funding", "url", "note", "degrees", "year")},
                         "id": key, "status": tracked.get(key), "check_reason": reason, "check_url": address})
        return {"total": len(rows), "rows": page}

    def sources(self):
        """What the last sync of every region read, and the universities whose dates need a look by hand."""
        folder, regions = self.data_dir / "sync", []
        state = json.loads((folder / "state.json").read_text(encoding="utf-8")) if (folder / "state.json").exists() else {}
        old = {(region, name) for region, name, _ in daily_sync.stale(state, datetime.date.today())}
        for region in daily_sync.NAMES:
            module = app.dutch_employers if region == "nl" else app.EMPLOYER_REGIONS.get(region)
            names = {employer["key"]: employer["name"] for employer in getattr(module, "EMPLOYERS", ())}
            path = folder / f"{region}.log"
            found = daily_sync.read_log(path.read_text(encoding="utf-8"))[0] if path.exists() else {}
            regions.append({"region": region, "sources": len(found),
                            "time": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(" ", "minutes") if path.exists() else "",
                            "problems": [{"name": names.get(name, name), "outcome": outcome, "last": state.get(region, {}).get(name, ""), "stale": (region, name) in old}
                                         for name, outcome in found.items() if outcome != "complete"]})
        checks = [{"region": region, "institution": name, "reason": reason, "url": url}
                  for region in doctoral_programmes.REGIONS for name, (reason, url) in doctoral_programmes.manual_checks(region).items()]
        return {"regions": regions, "checks": checks}

    # Writing ------------------------------------------------------------------

    def save(self, job_id, changes):
        unknown = set(changes) - {"status", "deadline", *app.APPLICATION_FIELDS}
        if unknown or not changes or not all(isinstance(value, str) for value in changes.values()):
            raise Refused("无法识别要保存的内容")
        if changes.get("status", "unreviewed") not in app.VALID_STATUSES:
            raise Refused("没有这个状态")
        for name in ("deadline", "next_date"):
            if changes.get(name):
                try:
                    changes[name] = datetime.date.fromisoformat(changes[name]).isoformat()
                except ValueError:
                    raise Refused("日期格式不对") from None
        with app.db_session() as conn:
            row = app.get_job(conn, job_id)
            if not row:
                raise Refused("没有找到这条记录")
            fields = {name: changes[name] or None for name in ("status", "deadline") if name in changes and (changes[name] or None) != row[name]}
            if fields:
                app.update_job(conn, row["id"], **fields)
                app.lock_fields(conn, row["id"], fields)
                for name, value in fields.items():
                    app.add_timeline(conn, row["id"], f"{name}: {row[name] or '-'} -> {value or '-'}")
            plan = {name: changes[name].strip() for name in app.APPLICATION_FIELDS if name in changes}
            if plan:
                app.save_application(conn, row["id"], **plan)
        return self.job(job_id)

    def track_programme(self, key):
        """Copy a programme into the applications, so that it stays when the list is made again."""
        region = key.split("_")[1] if key.count("_") == 2 else ""
        row = next((row for row in doctoral_programmes.load(region) if programme_key(row) == key), None) if region in doctoral_programmes.REGIONS else None
        if not row:
            raise Refused("没有找到这个项目")
        with app.db_session() as conn:
            if not app.job_exists(conn, key):
                text = "\n".join(filter(None, (row["note"], row["funding"])))
                app.insert_job(conn, key, row["field"], row["url"], source=f"programme:{region}", description=text, status="shortlisted",
                               deadline=row["deadline"] or None, institution=row["institution"], location=row["city"], infer_deadline=False)
        return self.job(key)

    def save_keywords(self, keywords):
        if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
            raise Refused("无法识别关键词")
        words = list(dict.fromkeys(filter(None, (word.strip() for word in keywords))))
        self.keywords_path.write_text(json.dumps(words, ensure_ascii=False, indent=1), encoding="utf-8")
        return words


class Handler(BaseHTTPRequestHandler):
    dashboard = None

    def do_GET(self):
        self.answer(self.read)

    def do_POST(self):
        self.answer(self.write)

    def answer(self, action):
        # Another website must not reach this server through the user's browser.
        host = self.headers.get("Host", "")
        if host.rpartition(":")[0] not in ("127.0.0.1", "localhost") or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
            return self.send(403, {"error": "只允许从本机打开"})
        try:
            action(urlsplit(self.path))
        except (Refused, json.JSONDecodeError) as err:
            self.send(400, {"error": str(err)})
        except sqlite3.OperationalError as err:
            self.send(503, {"error": f"数据库正忙，没有保存，请稍后再试（{err}）"})

    def read(self, address):
        query = {name: values[0] for name, values in parse_qs(address.query).items()}
        if address.path in PAGES:
            name, kind = PAGES[address.path]
            return self.send(200, (FOLDER / name).read_bytes(), kind)
        if address.path == "/api/jobs":
            return self.send(200, self.dashboard.jobs())
        if address.path == "/api/job":
            return self.send(200, self.dashboard.job(query.get("id", "")))
        if address.path == "/api/programmes":
            offset = query.get("offset", "0")
            return self.send(200, self.dashboard.programmes(query.get("region", ""), query.get("words", ""), query.get("institution", ""),
                                                            "near" in query, "dated" in query, int(offset) if offset.isdecimal() else 0))
        if address.path == "/api/sources":
            return self.send(200, self.dashboard.sources())
        if address.path == "/favicon.ico":
            return self.send(200, b"", "image/x-icon")
        self.send(404, {"error": "没有这个页面"})

    def write(self, address):
        if self.headers.get_content_type() != "application/json":
            return self.send(415, {"error": "只接受 JSON"})
        data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20)))
        if not isinstance(data, dict):
            raise Refused("无法识别要保存的内容")
        if address.path == "/api/job":
            return self.send(200, self.dashboard.save(str(data.pop("id", "")), data))
        if address.path == "/api/programme":
            return self.send(200, self.dashboard.track_programme(str(data.get("id", ""))))
        if address.path == "/api/keywords":
            return self.send(200, self.dashboard.save_keywords(data.get("keywords")))
        self.send(404, {"error": "没有这个页面"})

    def send(self, status, body, kind="application/json"):
        payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        for name, value in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": len(payload), "Cache-Control": "no-store",
                            "Content-Security-Policy": "default-src 'self'", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}.items():
            self.send_header(name, str(value))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=FOLDER.parent)
    parser.add_argument("--port", type=int, default=8780)
    args = parser.parse_args()
    Handler.dashboard = Dashboard(args.data_dir)
    print(f"http://127.0.0.1:{args.port}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
