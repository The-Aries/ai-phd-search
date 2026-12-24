"""PhD vacancies in Spain from research centres and from universities whose calls can be read."""

import functools
from zoneinfo import ZoneInfo

import european_employers
from european_employers import configured, discover
from recruiting_boards import cards

SOURCE = "spanish_employer"
TIMEZONE = ZoneInfo("Europe/Madrid")

EMPLOYERS = configured("es", SOURCE, (
    cards("csic", "Spanish National Research Council (CSIC)", "", "https://sede.csic.gob.es/tramites/convocatorias-de-personal", ".views-row",
          r"/convocatoria/(\d+)", title=".views-field-title", page="?page={}", pages=4, recent=True, ended=r"Plazo de presentación\s+Cerrado"),
    cards("uam", "Autonomous University of Madrid", "Madrid", "https://www.uam.es/uam/en/investigacion/ofertas-empleo", "a.uam-becas-card",
          r"/ofertas?-empleo/([\w.-]+)$", title="p, h2, h3, .uam-becas-title", closes=r"\d - (\d\d/\d\d/20\d\d)", closed=r"^(?:Cerrada|En evaluación|Resuelt[oa]|Finalizad[oa])"),
    cards("upc", "Polytechnic University of Catalonia", "Barcelona", "https://talenthub.upc.edu/en/jobs/r1", "a[href*='/jobs/r1/']",
          r"/jobs/r1/(?!r1-all)([\w-]+)/", doctoral_view=True, archive=True),
    cards("bsc", "Barcelona Supercomputing Center", "Barcelona", "https://www.bsc.es/join-us/job-opportunities", ".bscw2-job-offers-list-jo",
          r"/job-opportunities/(\w+)$", closing=".bscw2-job-offers-list-jo-closing-date", page="?page={}", body="#content"),
    cards("icn2", "Catalan Institute of Nanoscience and Nanotechnology", "Barcelona", "https://jobs.icn2.cat/", "li", r"/job-openings/(\d+)/"),
    cards("iciq", "Institute of Chemical Research of Catalonia", "Tarragona", "https://careers.iciq.org/jobs", "a[href*='/jobs/']", r"/jobs/(\d+)-"),
    cards("ibec", "Institute for Bioengineering of Catalonia", "Barcelona",
          "https://ibecbarcelona.eu/careers-at-ibec/jobs/jobs-scientific-and-technical-job-opportunities/", "article.post-item",
          r"^https://ibecbarcelona\.eu/([\w-]+)/$", title="h2, h3, h4", closing=".hover-excerpt", archive=True, body="main, #content, body",
          drop="header, footer, nav"),
    cards("isglobal", "Barcelona Institute for Global Health", "Barcelona", "https://jobs.isglobal.org/jobs", "a[href*='/jobs/']", r"/jobs/(\d+)-"),
    cards("icfo", "Institute of Photonic Sciences (ICFO)", "Barcelona", "https://jobs.icfo.eu/index.php", "li.job", r"detail=(\d+)", body="body",
          drop="header, footer, nav"),
    cards("ifae", "Institute for High Energy Physics", "Barcelona", "https://www.ifae.es/careers/jobs/", "a[href*='/careers/jobs/20']",
          r"/careers/jobs/20\d\d/\d+/([\w-]+)", title_end=r"\s+(?:Ref:|Closing date:)", body="main, body", drop="header, footer, nav"),
    cards("citius", "CiTIUS, University of Santiago de Compostela", "Santiago de Compostela", "https://citius.gal/en/talent/job-offers/",
          "a[href*='/job-offers/']", r"/job-offers/([\w-]*call[\w-]*|convocatoria[\w-]+)/$", closes=r"20\d\d - (\w+ \d+, 20\d\d)", archive=True,
          doctoral_text=r"(?i)pre-?doctoral|ph\.?d (?:student|candidate)"),
    cards("imdeamat", "IMDEA Materials", "Madrid", "https://jobs.materials.imdea.org/", ".card-body", r"/offer/view\?id=(\d+)", title="small",
          ended=r"not possible to apply", body="main, body", drop="header, footer, nav"),
    cards("biomagune", "CIC biomaGUNE", "San Sebastián", "https://www.cicbiomagune.es/job-offers", "a[href*='/job-offer-detail']", r"id=(\d+)",
          body="main, body", drop="header, footer, nav"),
    cards("crg", "Centre for Genomic Regulation", "Barcelona", "https://recruitment.crg.eu/content/jobs/open-positions", ".clickable",
          r"/position/([^/]+)$", body=".main"),
    cards("nanogune", "CIC nanoGUNE", "San Sebastián", "https://www.nanogune.eu/en/nanogune/join-us", "a[href*='/open-position/']", r"/open-position/(\d+)-"),
))

overview = functools.partial(european_employers.overview, country="Spain")
