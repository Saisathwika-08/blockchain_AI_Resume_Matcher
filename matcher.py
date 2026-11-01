"""The AI part: parsing, embeddings and ranking. Pure Python, no model downloads.

1. Parsing    - pull skills, years of experience and education level out of text.
2. Embedding  - turn each text into a TF-IDF vector. Skills are normalised to one
                canonical token (so "ML" and "machine learning" are the same) and
                related skills add shared "concept" tokens (so PyTorch and
                TensorFlow land close together).
3. Ranking    - combine vector similarity with skill coverage, experience and
                education into one fit score from 0 to 100.

A neural embedding model can be swapped in with EMBEDDING_BACKEND=sbert
(needs `pip install sentence-transformers`); see get_embedder().
"""
import io
import math
import os
import re
from collections import Counter

# ----------------------------------------------------------------- skills
SKILLS = {
    # languages
    "python": ["python3"], "java": [], "javascript": ["js", "ecmascript"], "typescript": [],
    "c++": ["cpp"], "c#": ["csharp"], "golang": [], "rust": [], "kotlin": [], "swift": [],
    "php": [], "ruby": [], "scala": [], "sql": [], "bash": ["shell scripting"], "solidity": [],
    # web
    "html": ["html5"], "css": ["css3"], "react": ["reactjs", "react.js"], "angular": ["angularjs"],
    "vue": ["vue.js", "vuejs"], "node.js": ["nodejs"], "express.js": ["expressjs"], "flask": [],
    "django": [], "fastapi": [], "spring boot": ["springboot"],
    "rest api": ["rest apis", "restful api", "restful apis", "restful services"], "graphql": [],
    # data and AI
    "machine learning": ["ml"], "deep learning": [], "nlp": ["natural language processing"],
    "computer vision": [], "pytorch": [], "tensorflow": [], "keras": [],
    "scikit-learn": ["sklearn"], "pandas": [], "numpy": [], "data analysis": ["data analytics"],
    "data science": [], "statistics": [], "tableau": [], "power bi": ["powerbi"],
    "apache spark": ["pyspark"], "hadoop": [], "llm": ["llms", "large language models"],
    "transformers": ["bert"], "data visualization": ["data visualisation"],
    "artificial intelligence": ["ai"],
    # databases
    "mysql": [], "postgresql": ["postgres"], "mongodb": [], "redis": [], "sqlite": [], "oracle": [],
    # cloud and devops
    "aws": ["amazon web services"], "azure": [], "gcp": ["google cloud"], "docker": [],
    "kubernetes": ["k8s"], "git": [], "ci/cd": ["cicd"], "jenkins": [], "linux": [],
    "terraform": [], "microservices": [],
    # blockchain
    "blockchain": [], "ethereum": [], "smart contracts": ["smart contract"],
    "web3": ["web3.js", "web3py"], "hyperledger": [], "polygon": [], "ipfs": [],
    "cryptography": [],
    # practice
    "agile": ["scrum"], "testing": ["unit testing", "pytest", "junit", "selenium"],
}

# Skills in the same group are "related": a close-but-not-exact match earns partial credit.
GROUPS = {
    "ml": ["machine learning", "deep learning", "nlp", "computer vision", "pytorch", "tensorflow",
           "keras", "scikit-learn", "llm", "transformers", "data science", "artificial intelligence"],
    "backend": ["node.js", "express.js", "flask", "django", "fastapi", "spring boot", "rest api", "graphql"],
    "frontend": ["html", "css", "javascript", "typescript", "react", "angular", "vue"],
    "databases": ["sql", "mysql", "postgresql", "mongodb", "redis", "sqlite", "oracle"],
    "cloud": ["aws", "azure", "gcp", "docker", "kubernetes", "ci/cd", "jenkins", "terraform", "linux"],
    "blockchain": ["blockchain", "ethereum", "solidity", "smart contracts", "web3", "hyperledger",
                   "polygon", "ipfs", "cryptography"],
    "data": ["apache spark", "hadoop", "pandas", "numpy", "data analysis", "tableau", "power bi",
             "data visualization", "statistics", "sql"],
}
GROUP_SETS = {name: set(members) for name, members in GROUPS.items()}


def _compile():
    out = {}
    for canon, aliases in SKILLS.items():
        out[canon] = [re.compile(r"(?<![a-z0-9+#])" + re.escape(a) + r"(?![a-z0-9+#])")
                      for a in {canon, *aliases}]
    return out


_PATTERNS = _compile()


def extract_skills(text):
    low = text.lower()
    return sorted(c for c, pats in _PATTERNS.items() if any(p.search(low) for p in pats))


# ------------------------------------------------------- years and education
_EXP_AFTER = re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+[a-z\-]+){0,3}?\s+experience", re.I)
_EXP_BEFORE = re.compile(r"experience\s*(?:of|:|-)?\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I)
_ANY_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I)

EDU_LEVELS = [
    (4, "Doctorate", ["phd", "ph.d", "doctorate"]),
    (3, "Master's", ["master", "masters", "m.tech", "mtech", "m.sc", "msc", "mba", "m.e."]),
    (2, "Bachelor's", ["bachelor", "bachelors", "b.tech", "btech", "b.e.", "b.sc", "bsc", "bca", "undergraduate"]),
    (1, "Diploma", ["diploma", "associate degree"]),
]


def parse_years(text, loose=False):
    found = [int(m) for m in _EXP_AFTER.findall(text) + _EXP_BEFORE.findall(text)]
    if not found and loose:  # job posts: "3+ years" is enough
        found = [int(m) for m in _ANY_YEARS.findall(text)]
    return float(max(found)) if found and max(found) <= 40 else 0.0


def parse_education(text):
    low = text.lower()
    for level, label, keys in EDU_LEVELS:
        for key in keys:
            if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", low):
                return level, label
    return 0, "Not stated"


def parse_profile(text, is_job=False):
    level, label = parse_education(text)
    return {"skills": extract_skills(text), "years": parse_years(text, loose=is_job),
            "education_level": level, "education": label}


# ------------------------------------------------------------- tokenizing
STOP = set("""a an the and or of to in for with on at by from as is are was were be been this that these those it
its our we you your their i he she they them his her will can may must should would could has have had do does did
not no nor so than then too very into over under about across per via etc such other more most any all each both
few new using use used""".split())
_TOKEN = re.compile(r"[a-z][a-z0-9+#]*(?:[.\-][a-z0-9+#]+)*")


def tokenize(text):
    return [t for t in _TOKEN.findall(text.lower()) if len(t) > 1 and t not in STOP]


def doc_tokens(text):
    """Plain words plus canonical skill tokens (double weight) plus concept tokens."""
    tokens = tokenize(text)
    skills = extract_skills(text)
    for skill in skills:
        tokens += ["skill:" + skill] * 2
    for name, members in GROUP_SETS.items():
        if members & set(skills):
            tokens.append("concept:" + name)
    return tokens


def claim_in_text(text, title):
    """Does the resume mention this credential (all the words of its title)?"""
    needed = set(tokenize(title))
    return bool(needed) and needed <= set(tokenize(text))


# ------------------------------------------------------------- embeddings
class TfidfEmbedder:
    name = "TF-IDF vectors with skill and concept expansion"

    def fit(self, texts):
        self.n = len(texts)
        df = Counter()
        for t in texts:
            df.update(set(doc_tokens(t)))
        self.idf = {tok: math.log((1 + self.n) / (1 + c)) + 1 for tok, c in df.items()}
        return self

    def transform(self, text):
        counts = Counter(doc_tokens(text))
        default_idf = math.log(1 + self.n) + 1
        vec = {tok: (1 + math.log(c)) * self.idf.get(tok, default_idf) for tok, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {k: v / norm for k, v in vec.items()}


class SbertEmbedder:
    """Optional neural embeddings (EMBEDDING_BACKEND=sbert). Not used by default."""
    name = "Sentence-Transformers all-MiniLM-L6-v2"

    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer("all-MiniLM-L6-v2")

    def fit(self, texts):
        return self

    def transform(self, text):
        return self.model.encode(text, normalize_embeddings=True).tolist()


def get_embedder():
    if os.environ.get("EMBEDDING_BACKEND", "").lower() == "sbert":
        try:
            return SbertEmbedder()
        except Exception:
            pass  # fall back to the built-in embedder
    return TfidfEmbedder()


def cosine(a, b):
    if isinstance(a, dict):
        if len(a) > len(b):
            a, b = b, a
        return sum(v * b.get(k, 0.0) for k, v in a.items())
    return sum(x * y for x, y in zip(a, b))


# ---------------------------------------------------------------- scoring
WEIGHTS = {"similarity": 0.40, "skills": 0.40, "experience": 0.12, "education": 0.08}
SIMILARITY_SCALE = 1.6  # raw cosine of two documents is small; scale it toward a 0-1 range


def score_pair(job, cand, cos):
    parts = {"similarity": min(1.0, max(0.0, cos) * SIMILARITY_SCALE)}
    required, have = set(job["skills"]), set(cand["skills"])
    matched = sorted(required & have)
    related, missing, credit = [], [], float(len(matched))
    for skill in sorted(required - have):
        if any(skill in members and (have & members) for members in GROUP_SETS.values()):
            related.append(skill)
            credit += 0.5
        else:
            missing.append(skill)
    if required:
        parts["skills"] = credit / len(required)
    if job["years"]:
        parts["experience"] = min(1.0, cand["years"] / job["years"])
    if job["education_level"]:
        parts["education"] = min(1.0, cand["education_level"] / job["education_level"])
    total_weight = sum(WEIGHTS[k] for k in parts)
    total = sum(WEIGHTS[k] * v for k, v in parts.items()) / total_weight
    return {
        "score": round(total * 100, 1),
        "parts": {k: (round(parts[k] * 100, 1) if k in parts else None) for k in WEIGHTS},
        "matched": matched, "related": related, "missing": missing,
    }


def match_candidates(job_text, candidates, embedder=None):
    """Rank candidates (dicts with a "text" key) for one job. Best first."""
    embedder = embedder or get_embedder()
    embedder.fit([job_text] + [c["text"] for c in candidates])
    job_vec, job = embedder.transform(job_text), parse_profile(job_text, is_job=True)
    out = []
    for c in candidates:
        result = score_pair(job, parse_profile(c["text"]), cosine(job_vec, embedder.transform(c["text"])))
        result["item"] = c
        result["profile"] = parse_profile(c["text"])
        out.append(result)
    return sorted(out, key=lambda r: r["score"], reverse=True)


def match_jobs(resume_text, jobs, embedder=None):
    """Rank jobs (dicts with a "text" key) for one resume. Best first."""
    embedder = embedder or get_embedder()
    embedder.fit([resume_text] + [j["text"] for j in jobs])
    resume_vec, resume = embedder.transform(resume_text), parse_profile(resume_text)
    out = []
    for j in jobs:
        result = score_pair(parse_profile(j["text"], is_job=True), resume,
                            cosine(resume_vec, embedder.transform(j["text"])))
        result["item"] = j
        out.append(result)
    return sorted(out, key=lambda r: r["score"], reverse=True)


# ------------------------------------------------------------- file input
def extract_text(filename, data):
    ext = os.path.splitext((filename or "").lower())[1]
    if ext in ("", ".txt", ".md"):
        return data.decode("utf-8", errors="replace")
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("PDF support needs pypdf: pip install pypdf")
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if ext == ".docx":
        try:
            import docx
        except ImportError:
            raise ValueError("Word support needs python-docx: pip install python-docx")
        return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    raise ValueError("Unsupported file type. Upload a .txt, .pdf or .docx file, or paste the text.")
