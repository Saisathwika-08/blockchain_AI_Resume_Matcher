"""End-to-end tests. Run from the project folder:  python -m unittest discover -s tests -v"""
import json
import os
import re
import sys
import tempfile
import unittest

DATA = tempfile.mkdtemp(prefix="resume_app_test_")
os.environ["RESUME_APP_DATA"] = DATA
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import app as web  # noqa: E402
import matcher as mt  # noqa: E402


class Client:
    """A browser-like session with CSRF handled."""

    def __init__(self):
        self.c = web.app.test_client()

    def post(self, url, data=None, **kw):
        with self.c.session_transaction() as s:
            s["csrf"] = "test-token"
        return self.c.post(url, data=dict(data or {}, csrf_token="test-token"), follow_redirects=True, **kw)

    def get(self, url):
        return self.c.get(url, follow_redirects=True)

    def text(self, resp):
        return resp.get_data(as_text=True)


def register(role, username, name):
    cl = Client()
    resp = cl.post("/register", {"role": role, "username": username, "display_name": name, "password": "secret1"})
    assert resp.status_code == 200 and "Account created" in cl.text(resp), cl.text(resp)[:500]
    return cl


RESUME = """Alice Johnson - Machine Learning Engineer
3 years of experience building NLP models. Skills: Python, PyTorch, SQL, Docker.
Education: B.Tech in Computer Science, Demo University."""
JOB = "Machine Learning Engineer. Required: Python, PyTorch, NLP, SQL. 2+ years of experience. Bachelor's degree."


class MatcherTests(unittest.TestCase):
    def test_skill_extraction_is_precise(self):
        skills = mt.extract_skills("Wrote JavaScript and Node.js; ML in Python; used SQL and MySQL.")
        self.assertIn("javascript", skills)
        self.assertNotIn("java", skills)
        self.assertIn("machine learning", skills)
        self.assertIn("mysql", skills)

    def test_years_and_education(self):
        self.assertEqual(mt.parse_years("3+ years of professional experience"), 3.0)
        self.assertEqual(mt.parse_years("B.Tech, 4 years"), 0.0)
        self.assertEqual(mt.parse_education("M.Tech in CS")[0], 3)

    def test_better_resume_ranks_first(self):
        weak = "Front-end developer with React, CSS and HTML. 2 years of experience. B.Tech."
        ranked = mt.match_candidates(JOB, [{"key": "weak", "text": weak}, {"key": "strong", "text": RESUME}])
        self.assertEqual(ranked[0]["item"]["key"], "strong")
        self.assertGreater(ranked[0]["score"], ranked[1]["score"] + 20)


class AppFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uni = register("issuer", "uni", "Demo University")
        cls.alice = register("candidate", "alice", "Alice Johnson")
        cls.acme = register("employer", "acme", "Acme Technologies")

    def test_1_issuer_registered_on_chain(self):
        types = [tx["type"] for _i, _h, tx in web.chain.iter_txs()]
        self.assertIn("ISSUER_REGISTER", types)

    def test_2_resume_hash_registered(self):
        resp = self.alice.post("/candidate/resume", {"text": RESUME, "share": "1"})
        body = self.alice.text(resp)
        self.assertIn("registered on the blockchain", body)
        self.assertIn("Integrity intact", body)
        self.assertIn("NLP", body.upper())

    def test_3_credential_issue_and_public_verify(self):
        resp = self.uni.post("/issuer/issue", {"holder": "alice", "title": "B.Tech in Computer Science", "details": "2023"})
        cred_id = re.search(r"CRED-[0-9A-F]{10}", self.uni.text(resp)).group(0)
        public = Client()
        page = public.text(public.get(f"/verify?id={cred_id}"))
        self.assertIn("Verified", page)
        self.assertIn("Demo University", page)
        self.assertIn("Verified", self.alice.text(self.alice.get("/candidate")))
        type(self).cred_id = cred_id

    def test_4_employer_ranking(self):
        resp = self.acme.post("/employer/jobs", {"title": "Machine Learning Engineer", "description": JOB})
        body = self.acme.text(resp)
        self.assertIn("Alice Johnson", body)
        self.assertIn("1 of 1 credentials verified", body)
        self.assertIn("Integrity intact", body)
        type(self).job_url = "/employer/jobs/1"
        rec = self.acme.post(self.job_url + "/record")
        self.assertIn("recorded in block", self.acme.text(rec))
        self.assertIn("MATCH_RECORD", [tx["type"] for _i, _h, tx in web.chain.iter_txs()])

    def test_5_candidate_sees_job_match(self):
        body = self.alice.text(self.alice.get("/candidate"))
        self.assertIn("Machine Learning Engineer", body)

    def test_6_consent_hides_candidate(self):
        self.alice.post("/candidate/share", {"allow": "0"})
        body = self.acme.text(self.acme.get("/employer/jobs/1"))
        self.assertNotIn("Alice Johnson", body)
        self.assertEqual(self.acme.get("/employer/candidate/alice").status_code, 403)
        self.alice.post("/candidate/share", {"allow": "1"})
        self.assertIn("Alice Johnson", self.acme.text(self.acme.get("/employer/jobs/1")))

    def test_7_role_rules(self):
        self.assertEqual(self.alice.get("/issuer").status_code, 403)
        self.assertEqual(self.acme.get("/candidate").status_code, 403)
        self.assertEqual(Client().get("/candidate").status_code, 200)  # redirected to sign-in
        resp = self.alice.c.post("/candidate/share", data={"allow": "0"})  # no CSRF token
        self.assertEqual(resp.status_code, 400)

    def test_8_revocation(self):
        self.uni.post(f"/issuer/revoke/{self.cred_id}")
        public = Client()
        self.assertIn("Revoked", public.text(public.get(f"/verify?id={self.cred_id}")))
        self.assertIn("Revoked", self.acme.text(self.acme.get("/employer/candidate/alice")))

    def test_9_resume_tampering_detected(self):
        self.alice.post("/demo/tamper-resume")
        self.assertIn("Tampered", self.alice.text(self.alice.get("/candidate")))
        body = self.acme.text(self.acme.get("/employer/jobs/1"))
        self.assertIn("Excluded by the integrity check", body)
        # re-uploading registers a new version and clears the problem
        self.alice.post("/candidate/resume", {"text": RESUME, "share": "1"})
        self.assertIn("Integrity intact", self.alice.text(self.alice.get("/candidate")))

    def test_zz_ledger_tampering_detected(self):  # runs last: it deliberately breaks the ledger
        ok, _ = web.chain.validate()
        self.assertTrue(ok)
        with open(web.CHAIN_PATH, encoding="utf-8") as f:
            data = json.load(f)
        data[1]["transactions"][0]["payload"]["org"] = "Fake University"
        with open(web.CHAIN_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
        page = Client().text(Client().get("/chain"))
        self.assertIn("Validation failed", page)
        self.assertIn("was edited", page)
        resp = self.uni.post("/issuer/issue", {"holder": "alice", "title": "Another", "details": ""})
        self.assertIn("refused", self.uni.text(resp))


if __name__ == "__main__":
    unittest.main()
