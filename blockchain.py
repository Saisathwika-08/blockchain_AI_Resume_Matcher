"""A small but real blockchain: SHA-256 hash-linked blocks secured by proof-of-work.

Every transaction is mined into its own block and the chain is saved to a JSON
file, so the ledger survives restarts and any edit made to it by hand is
detected the next time the chain is validated.
"""
import hashlib
import json
import os
import threading
from datetime import datetime, timezone

DIFFICULTY = 3  # number of leading zeros a block hash must start with
GENESIS_PREVIOUS = "0" * 64


class ChainError(Exception):
    """Raised when the ledger cannot accept a transaction."""


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    """Stable JSON text, so the same data always produces the same hash."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def block_hash(block):
    body = {k: block[k] for k in ("index", "timestamp", "transactions", "previous_hash", "nonce")}
    return sha256_hex(canonical(body))


class Blockchain:
    def __init__(self, path, difficulty=DIFFICULTY):
        self.path = path
        self.difficulty = difficulty
        self.lock = threading.RLock()
        self.chain = []
        self.reload()

    # ------------------------------------------------------------------ storage
    def reload(self):
        """Re-read the ledger from disk (so manual edits are noticed)."""
        with self.lock:
            if os.path.exists(self.path):
                with open(self.path, encoding="utf-8") as f:
                    self.chain = json.load(f)
            else:
                self.chain = []
            if not self.chain:
                genesis = self._make_tx("GENESIS", "system", {"message": "Blockchain AI Resume and Job Matcher ledger"})
                self._append_block([genesis])

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.chain, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------- transactions
    @staticmethod
    def _make_tx(tx_type, actor, payload):
        tx = {"type": tx_type, "actor": actor, "payload": payload, "timestamp": now_iso()}
        tx["tx_id"] = sha256_hex(canonical(tx))
        return tx

    def _append_block(self, transactions):
        previous = self.chain[-1] if self.chain else None
        block = {
            "index": len(self.chain),
            "timestamp": now_iso(),
            "transactions": transactions,
            "previous_hash": previous["hash"] if previous else GENESIS_PREVIOUS,
            "nonce": 0,
        }
        prefix = "0" * self.difficulty
        while True:  # proof-of-work
            digest = block_hash(block)
            if digest.startswith(prefix):
                break
            block["nonce"] += 1
        block["hash"] = digest
        self.chain.append(block)
        self._save()
        return block

    def add_transaction(self, tx_type, actor, payload):
        """Mine one transaction into a new block. Refuses if the ledger is already broken."""
        with self.lock:
            ok, problems = self.validate()
            if not ok:
                raise ChainError("The ledger failed validation, so new transactions are refused: " + problems[0])
            block = self._append_block([self._make_tx(tx_type, actor, payload)])
            tx = block["transactions"][0]
            return {"block": block["index"], "hash": block["hash"], "tx_id": tx["tx_id"]}

    # ---------------------------------------------------------------- reading
    def iter_txs(self):
        for block in self.chain:
            for tx in block["transactions"]:
                yield block["index"], block["hash"], tx

    def validate(self):
        """Check every block's hash, proof-of-work and link to the previous block."""
        problems = []
        prefix = "0" * self.difficulty
        for i, block in enumerate(self.chain):
            try:
                if block["index"] != i:
                    problems.append(f"Block {i}: wrong position in the chain")
                if block_hash(block) != block["hash"]:
                    problems.append(f"Block {i}: contents no longer match its hash (the block was edited)")
                if not block["hash"].startswith(prefix):
                    problems.append(f"Block {i}: proof-of-work is missing")
                expected_prev = self.chain[i - 1]["hash"] if i else GENESIS_PREVIOUS
                if block["previous_hash"] != expected_prev:
                    problems.append(f"Block {i}: link to the previous block is broken")
            except (KeyError, TypeError):
                problems.append(f"Block {i}: malformed block")
        return (not problems), problems
