import json
import unittest
from urllib.error import HTTPError

import luxembourgish_employers as lu

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in lu.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class UniversityTest(unittest.TestCase):
    def test_the_task_comes_before_the_contract_facts(self):
        row = {"id": 9, "link": "https://www.uni.lu/en/jobs/9", "title": {"rendered": "Doctoral Researcher &#8211; Touch"}, "date": "2098-12-01T10:00:00",
               "content": {"rendered": f"<p>Menu</p><h2>Job details</h2><p>Contract: 36 months</p><h2>Your role</h2><p>{BODY}</p>"}}
        config = employer("unilu")
        url = f"{config['url']}?jobs-profile={lu.DOCTORAL_CANDIDATE}&per_page=50&page=1&_fields=id,link,title,date,content"
        (ad,), listed, _ = lu.university_ads(reader({url: json.dumps([row])}), config, TODAY)
        self.assertEqual((ad["job_id"], ad["title"], ad["_posted"], listed), ("lu_unilu_9", "Doctoral Researcher – Touch", "2098-12-01", 1))
        self.assertTrue(ad["description"].startswith("We study tactile sensing"))
        self.assertTrue(ad["description"].endswith("Contract: 36 months"))


if __name__ == "__main__":
    unittest.main()
