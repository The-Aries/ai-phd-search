"""PhD vacancies in Luxembourg from the university and the public research institutes."""

import functools
import html
import json
from zoneinfo import ZoneInfo

import dutch_employers
import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, text_deadline
from recruiting_boards import cards

SOURCE = "luxembourgish_employer"
TIMEZONE = ZoneInfo("Europe/Luxembourg")
JOBS = "https://www.uni.lu/en/wp-json/wp/v2/jobs"
DOCTORAL_CANDIDATE = 507


def university_ads(read, config, today):
    """The university publishes its vacancies, with their text, through the public address of its website software."""
    result = []
    for page in range(1, dutch_employers.MAX_PAGES):
        rows = json.loads(read(f"{config['url']}?jobs-profile={DOCTORAL_CANDIDATE}&per_page=50&page={page}&_fields=id,link,title,date,content"))
        for row in rows:
            text = plain_text(row["content"]["rendered"])
            # Put the task before the table of contract facts and leave out the page's menu.
            facts, _, task = text.partition("\nYour role\n")
            text = f"{task}\n\n{facts.rpartition('Job details')[2].strip()}" if task else text
            result.append(posting(config, row["id"], row["link"], html.unescape(row["title"]["rendered"]), description=text,
                                  deadline=text_deadline(text), location=config["city"], _posted=row["date"][:10]))
        if len(rows) < 50:
            break
    if not result:
        raise ValueError("no vacancies recognized")
    return result, len(result), []


EMPLOYERS = configured("lu", SOURCE, (
    {"key": "unilu", "name": "University of Luxembourg", "city": "Esch-sur-Alzette", "url": JOBS, "scan": university_ads,
     "read_ad": lambda payload, config, url, title="", today=None: dutch_employers.read_ad(
         payload, {**config, "body": "main"}, url, title, today)},
    {"key": "liser", "name": "Luxembourg Institute of Socio-Economic Research (LISER)", "city": "Esch-sur-Alzette", "kind": "feed",
     "url": "https://jobs.liser.lu/googlefeed.xml"},
    cards("lih", "Luxembourg Institute of Health (LIH)", "Strassen", "https://www.lih.lu/en/jobs/", "a[href*='/job/?value=']", r"value=([^&]+)",
          body="main, #main, body", drop="header, footer, nav"),
))

overview = functools.partial(european_employers.overview, country="Luxembourg")
