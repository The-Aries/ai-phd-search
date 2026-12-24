"""PhD vacancies in Ireland from jobs.ac.uk and from institutions whose own lists can be read."""

import functools
from zoneinfo import ZoneInfo

import european_employers
from european_employers import configured, discover
from recruiting_boards import cards

SOURCE = "irish_employer"
TIMEZONE = ZoneInfo("Europe/Dublin")

EMPLOYERS = configured("ie", SOURCE, (
    # The board's facet covers the island; ads in Northern Ireland belong to the United Kingdom.
    cards("jobsac", "jobs.ac.uk", "", "https://www.jobs.ac.uk/search/?locationFacet%5B0%5D=ireland&jobTypeFacet%5B0%5D=phds&pageSize=100",
          ".j-search-result__result", r"/job/(\w+)/", doctoral_view=True, institution=".j-search-result__employer", place=r"Location:\s*([^,]+?)\s*(?:,|Salary)",
          closed=r"Location:\s*(?:[\w ,-]*\b)?(?:Belfast|Londonderry|Derry|Coleraine|Jordanstown|Newtownabbey|Northern Ireland)\b",
          body="#job-description, .enhanced-content, main, body", date_scope="body", drop="header, footer, nav", empty="0 jobs|No jobs|no results"),
    cards("ucc", "University College Cork", "Cork", "https://www.ucc.ie/en/hr/vacancies/research/", "a[href*='full-details-']", r"full-details-(\d+)",
          body="main, #content, body", drop="header, footer, nav"),
    cards("tyndall", "Tyndall National Institute", "Cork", "https://www.tyndall.ie/careers/", "a[href*='/job/']", r"/job/([\w-]+)/$"),
))

overview = functools.partial(european_employers.overview, country="Ireland")
