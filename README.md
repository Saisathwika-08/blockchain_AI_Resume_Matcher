# Blockchain AI Resume & Job Matcher

A working web app. Credentials and resume fingerprints are recorded on a blockchain ledger, and an AI pipeline parses resumes and jobs, builds embeddings and ranks the best matches.

## Run it

You need Python 3.9 or newer.

```
cd resume-matcher
pip install -r requirements.txt
python seed.py          # optional: loads demo users, resumes, credentials and jobs
python app.py
```

Open http://127.0.0.1:5000

Demo accounts (password for all: `demo1234`):

| Username | Role | Name |
|---|---|---|
| university, certhub | Issuer | Demo University, TechCert Academy |
| alice, bob, carol | Candidate | Alice Johnson, Bob Kumar, Carol Singh |
| acme | Employer | Acme Technologies |

`python seed.py --reset` deletes all data (database and ledger) so you can start clean, then run `python seed.py` again.

## A 2-minute demo script

1. Sign in as **acme**, open "Machine Learning Engineer", and read the ranked candidates: fit score, breakdown, matched and missing skills, and the trust column (integrity badge and verified credentials).
2. Click "Record this ranking on the blockchain", then open **Blockchain explorer** and show the new block.
3. Sign in as **alice**. Show the resume's hash on chain, then press **Demo: simulate tampering**. The badge turns to Tampered.
4. Sign in as **acme** again and reopen the job. Alice is now under "Excluded by the integrity check".
5. Sign in as **university** and revoke one of Alice's credentials. Open **Verify a credential** (no sign-in needed) and enter its ID to see it marked Revoked.

## How it maps to the presentation

| Presentation | Where in the code |
|---|---|
| Verify credentials | `contracts.py` (`issue_credential`, `revoke_credential`, `verify_credential`) |
| Store hashed resumes | `contracts.py` (`register_resume`, `verify_resume`); only the SHA-256 hash is on-chain |
| Smart contracts | `contracts.py`: rules checked before a transaction is mined (registered issuers only, only the issuer can revoke, consent before employers see a resume) |
| Parsing | `matcher.py` (`parse_profile`: skills, years of experience, education) |
| Embeddings | `matcher.py` (`TfidfEmbedder`: TF-IDF vectors with canonical skill tokens and shared concept tokens) |
| Ranking | `matcher.py` (`score_pair`: 40% similarity, 40% skill coverage, 12% experience, 8% education) |
| The ledger itself | `blockchain.py`: SHA-256 hash-linked blocks, proof-of-work, validation |

## Files

```
app.py            web app (routes, database, roles)
blockchain.py     the ledger
contracts.py      smart-contract rules and verification
matcher.py        parsing, embeddings, ranking, file reading
seed.py           demo data
templates/        HTML pages          static/style.css   look and feel
tests/            python -m unittest discover -s tests -v
data/             created at first run: app.db (users, resumes, jobs) and chain.json (the ledger)
```

## Good to know (honest limits)

- The blockchain is a **single-node simulation** written in Python. The hashing, proof-of-work, block linking and validation are real, and editing `data/chain.json` by hand is detected (try it: change anything and open the explorer). It is not a public network such as Ethereum or Polygon, so there are no wallets, gas fees or multiple nodes. Say "prototype" or "permissioned ledger" when presenting.
- Transactions are authorised by the app's sign-in, not by digital signatures. A production version would sign each transaction with the user's private key.
- Anyone can register as an issuer, to keep the demo simple. In production a governing body would approve issuers.
- The default embeddings are TF-IDF vectors with skill and concept expansion, which need no downloads and run anywhere. For neural embeddings, `pip install sentence-transformers` and start with `EMBEDDING_BACKEND=sbert python app.py` (this optional path is not enabled by default).
- Resume files are read from `.txt`, `.pdf` (text-based, not scanned images) and `.docx`.
- Run it locally or on a trusted network. For a public deployment, use a production web server and HTTPS.

## Look

White pages and Times New Roman, like the presentation. To use the deck's exact sizes (headings 26 pt, subheadings 24 pt, body 20 pt), change the three variables at the top of `static/style.css`: `--h1: 26pt; --h3: 24pt; --body: 20pt;`.
