"""Load demo data: python seed.py   (add --reset to start from an empty ledger first)

Accounts (password for all: demo1234)
  issuers:    university, certhub
  candidates: alice, bob, carol
  employer:   acme
"""
import os
import sys

if "--reset" in sys.argv:
    from app import CHAIN_PATH, DB_PATH
    for path in (DB_PATH, CHAIN_PATH):
        if os.path.exists(path):
            os.remove(path)
    print("Removed the old database and ledger. Run python seed.py again to load demo data.")
    sys.exit(0)

import app as web  # noqa: E402

PASSWORD = "demo1234"

RESUMES = {
    "alice": """Alice Johnson - Machine Learning Engineer
Summary: ML engineer with 3 years of experience building NLP and deep learning models.
Skills: Python, PyTorch, scikit-learn, NLP, SQL, Docker, AWS, Git.
Experience: Built text classification and search ranking models. Deployed models with Docker on AWS.
Education: B.Tech in Computer Science, Demo University.
Certifications: Machine Learning Specialization, TechCert Academy.""",
    "bob": """Bob Kumar - Full Stack Developer
Summary: Web developer with 2 years of experience building single-page apps and REST APIs.
Skills: JavaScript, React, Node.js, MongoDB, HTML, CSS, REST APIs, Git.
Experience: Built an e-commerce dashboard in React with a Node.js and MongoDB backend.
Education: B.Tech in Information Technology, Demo University.
Certifications: AWS Certified Cloud Practitioner.""",
    "carol": """Carol Singh - Blockchain Developer
Summary: Blockchain developer with 4 years of experience writing and auditing smart contracts.
Skills: Solidity, Ethereum, smart contracts, Web3, Python, JavaScript, Hyperledger, Git.
Experience: Built token and escrow contracts on Ethereum and a Hyperledger supply-chain prototype.
Education: M.Tech in Computer Science, Demo University.
Certifications: Certified Blockchain Developer, TechCert Academy.""",
}

CREDENTIALS = [
    ("university", "alice", "B.Tech in Computer Science", "Graduated 2023"),
    ("certhub", "alice", "Machine Learning Specialization", "Completed 2024"),
    ("university", "bob", "B.Tech in Information Technology", "Graduated 2024"),
    ("university", "carol", "M.Tech in Computer Science", "Graduated 2022"),
    ("certhub", "carol", "Certified Blockchain Developer", "Completed 2023"),
]

JOBS = [
    ("Machine Learning Engineer",
     "We are hiring a Machine Learning Engineer to build NLP models. Required: Python, PyTorch, NLP, SQL and Docker. "
     "2+ years of experience. Bachelor's degree in computer science."),
    ("Full Stack Developer",
     "Full Stack Developer for our web platform. Required: JavaScript, React, Node.js, MongoDB, REST APIs and Git. "
     "2 years of experience. Bachelor's degree."),
    ("Blockchain Developer",
     "Blockchain Developer to write smart contracts. Required: Solidity, Ethereum, smart contracts, Web3 and Python. "
     "3+ years of experience. Master's degree preferred."),
]


def main():
    with web.app.app_context():
        db = web.get_db()
        users = {}

        def ensure(username, role, name):
            row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            users[username] = row or web.create_user(username, PASSWORD, role, name)

        ensure("university", "issuer", "Demo University")
        ensure("certhub", "issuer", "TechCert Academy")
        ensure("acme", "employer", "Acme Technologies")
        for username, name in (("alice", "Alice Johnson"), ("bob", "Bob Kumar"), ("carol", "Carol Singh")):
            ensure(username, "candidate", name)
            if web.latest_resume(users[username]["id"]) is None:
                web.save_resume(users[username], RESUMES[username], "demo-resume.txt", share=True)

        have = {r["title"] + r["holder_username"] for r in web.credentials_where("1=1", (), web.ct.State(web.chain))}
        for issuer, holder, title, details in CREDENTIALS:
            if title + holder not in have:
                web.issue_credential(users[issuer], holder, title, details)

        if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0:
            for title, description in JOBS:
                db.execute("INSERT INTO jobs(employer_id, title, company, description, created_at) VALUES(?,?,?,?,?)",
                           (users["acme"]["id"], title, "Acme Technologies", description, web.now_iso()))
            db.commit()
    print("Demo data loaded. Sign in with any of: university, certhub, alice, bob, carol, acme  (password: demo1234)")


if __name__ == "__main__":
    main()
