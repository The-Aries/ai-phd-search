"""PhD vacancies in Portugal from research institutes whose own lists can be read.

Most Portuguese calls appear only on EURAXESS and ERACareers, which do not admit automated readers.
"""

import functools
from zoneinfo import ZoneInfo

import european_employers
from european_employers import configured, discover
from recruiting_boards import cards

SOURCE = "portuguese_employer"
TIMEZONE = ZoneInfo("Europe/Lisbon")

EMPLOYERS = configured("pt", SOURCE, (
    cards("up", "University of Porto", "Porto", "https://www.up.pt/portal/en/explore/about-uporto/recruitment-opportunities/", "a[href*='ver_noticia']",
          r"p_nr=(\d+)", body="#conteudoinner, #conteudo, body", drop="header, footer, nav"),
    cards("gimm", "Gulbenkian Institute for Molecular Medicine", "Lisbon", "https://gimm.pt/jobs/", "a[href*='gimm.pt/jobs/']", r"/jobs/([\w-]+)/$",
          title="h2, h3, h4", body="main, body", drop="header, footer, nav"),
    cards("ibet", "iBET", "Oeiras", "https://www.ibet.pt/careers/job-offers/opportunities/", "a[href*='/job-offers/opportunities/']",
          r"/opportunities/([\w-]+)/$", body="main, body", drop="header, footer, nav"),
    cards("isr", "Institute of Systems and Robotics, University of Coimbra", "Coimbra", "https://www.isr.uc.pt/opportunities?page=0", "[data-slot=card]",
          r"/jobs/(\d+)$", title="[data-slot=card-content]", closes=r"20\d\d - (\w+ \d+, 20\d\d)", archive=True, on_card=True),
    cards("inescid", "INESC-ID", "Lisbon", "https://www.inesc-id.pt/team/positions/", ".position-panel", r"/jobs/(\d+)$",
          title=".position-panel-header", closes=r"Deadline to apply:\s*(20\d\d-\d\d-\d\d)", on_card=True,
          doctoral=r"^(?:PhD|Doctoral|Research Grant \(BD\))"),
))

overview = functools.partial(european_employers.overview, country="Portugal")
