"""Smart-contract rules for the ledger.

A "contract" here is a function that checks the rules first and only then lets a
transaction be mined. The current state (who is a registered issuer, which
credentials exist or were revoked, which resume hash is registered, who agreed
to share a resume) is always rebuilt by replaying the chain, so the blockchain
itself is the source of truth.
"""
import uuid

from blockchain import canonical, sha256_hex


class ContractError(Exception):
    """Raised when a contract rule rejects a transaction."""


class State:
    """Everything the contracts need to know, rebuilt from the chain."""

    def __init__(self, chain):
        self.issuers = {}      # username -> {"org", "block"}
        self.credentials = {}  # credential_id -> record
        self.resumes = {}      # candidate username -> latest registered resume
        self.consents = {}     # candidate username -> True/False
        self.matches = []      # recorded rankings
        for block_index, _block_hash, tx in chain.iter_txs():
            kind, payload, actor = tx["type"], tx["payload"], tx["actor"]
            if kind == "ISSUER_REGISTER":
                self.issuers.setdefault(actor, {"org": payload["org"], "block": block_index})
            elif kind == "CREDENTIAL_ISSUE" and actor in self.issuers:
                self.credentials[payload["credential_id"]] = {
                    "issuer": actor, "holder": payload["holder"], "hash": payload["cred_hash"],
                    "block": block_index, "revoked": False, "revoked_block": None,
                }
            elif kind == "CREDENTIAL_REVOKE":
                rec = self.credentials.get(payload["credential_id"])
                if rec and rec["issuer"] == actor:
                    rec["revoked"] = True
                    rec["revoked_block"] = block_index
            elif kind == "RESUME_REGISTER":
                self.resumes[actor] = {"hash": payload["resume_hash"], "version": payload["version"], "block": block_index}
            elif kind == "CONSENT":
                self.consents[actor] = bool(payload["allow"])
            elif kind == "MATCH_RECORD":
                self.matches.append(dict(payload, employer=actor, block=block_index))


def credential_digest(credential_id, issuer, holder, title, details, issued_at):
    return sha256_hex(canonical({
        "credential_id": credential_id, "issuer": issuer, "holder": holder,
        "title": title, "details": details, "issued_at": issued_at,
    }))


# ------------------------------------------------------------------ contracts
def register_issuer(chain, username, role, org):
    if role != "issuer":
        raise ContractError("Only issuer accounts can be registered as credential issuers.")
    with chain.lock:
        if username in State(chain).issuers:
            raise ContractError("This issuer is already registered.")
        return chain.add_transaction("ISSUER_REGISTER", username, {"org": org})


def issue_credential(chain, issuer, issuer_role, holder, holder_role, title, details, issued_at):
    if issuer_role != "issuer":
        raise ContractError("Only issuers can issue credentials.")
    if holder_role != "candidate":
        raise ContractError("Credentials can only be issued to candidates.")
    if not title.strip():
        raise ContractError("A credential needs a title.")
    with chain.lock:
        if issuer not in State(chain).issuers:
            raise ContractError("The issuer is not registered on the blockchain.")
        credential_id = "CRED-" + uuid.uuid4().hex[:10].upper()
        digest = credential_digest(credential_id, issuer, holder, title, details, issued_at)
        info = chain.add_transaction("CREDENTIAL_ISSUE", issuer, {
            "credential_id": credential_id, "holder": holder, "title": title, "cred_hash": digest,
        })
        return credential_id, digest, info


def revoke_credential(chain, username, credential_id):
    with chain.lock:
        rec = State(chain).credentials.get(credential_id)
        if rec is None:
            raise ContractError("That credential does not exist on the blockchain.")
        if rec["issuer"] != username:
            raise ContractError("Only the issuer of a credential can revoke it.")
        if rec["revoked"]:
            raise ContractError("That credential is already revoked.")
        return chain.add_transaction("CREDENTIAL_REVOKE", username, {"credential_id": credential_id})


def register_resume(chain, username, role, resume_hash, version):
    if role != "candidate":
        raise ContractError("Only candidates can register resumes.")
    return chain.add_transaction("RESUME_REGISTER", username, {"resume_hash": resume_hash, "version": version})


def set_consent(chain, username, role, allow):
    if role != "candidate":
        raise ContractError("Only candidates can share or hide their resume.")
    return chain.add_transaction("CONSENT", username, {"allow": bool(allow)})


def can_view_candidate(state, viewer_role, candidate_username):
    """Consent contract: employers may only see candidates who agreed to share."""
    return viewer_role == "employer" and state.consents.get(candidate_username, False)


def record_match(chain, username, role, job_id, job_text, ranking):
    if role != "employer":
        raise ContractError("Only employers can record a ranking.")
    ranking_hash = sha256_hex(canonical([[name, round(score, 1)] for name, score in ranking]))
    return chain.add_transaction("MATCH_RECORD", username, {
        "job_id": job_id, "job_hash": sha256_hex(job_text),
        "ranking_hash": ranking_hash, "candidates": len(ranking),
    })


# --------------------------------------------------------------- verification
def verify_credential(state, row):
    """Compare a stored credential with its on-chain record."""
    rec = state.credentials.get(row["credential_id"])
    if rec is None:
        return {"status": "not_found"}
    digest = credential_digest(row["credential_id"], row["issuer_username"], row["holder_username"],
                               row["title"], row["details"], row["issued_at"])
    out = {"block": rec["block"], "chain_hash": rec["hash"], "current_hash": digest,
           "revoked_block": rec["revoked_block"]}
    if digest != rec["hash"] or rec["issuer"] != row["issuer_username"] or rec["holder"] != row["holder_username"]:
        out["status"] = "tampered"
    elif rec["revoked"]:
        out["status"] = "revoked"
    else:
        out["status"] = "valid"
    return out


def verify_resume(state, username, text):
    """Hash the resume as stored now and compare it with the hash registered on-chain."""
    rec = state.resumes.get(username)
    if rec is None:
        return {"status": "unregistered"}
    current = sha256_hex(text)
    return {"status": "intact" if current == rec["hash"] else "tampered",
            "chain_hash": rec["hash"], "current_hash": current,
            "block": rec["block"], "version": rec["version"]}
