"""Explicit team scope and an opt-in local SQLite snapshot cache."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat

from .lines import source_lines

APP_ID = 0x47524344
FORMAT = 3
DEFAULTS = {
    "max_files": 3000, "max_read_bytes": 16_000_000,
    "max_file_bytes": 192_000, "max_excerpt_bytes": 4000,
}


@dataclass(frozen=True)
class Policy:
    allow: tuple
    deny: tuple
    limits: dict
    digest: str
    cache: bool
    online: bool = False

    def permits(self, name):
        return (not self.allow or any(fnmatchcase(name, p) for p in self.allow)) and not any(
            fnmatchcase(name, p) for p in self.deny)


def load_policy(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(64_001)
    if len(raw) > 64_000:
        raise ValueError("policy must be at most 64 KB")
    def unique(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError(f"duplicate policy field: {key}")
            data[key] = value
        return data

    data = json.loads(raw, object_pairs_hook=unique)
    keys = {"version", "allow", "deny", "limits", "allow_cache", "allow_online"}
    if (not isinstance(data, dict) or data.keys() - keys or
            type(data.get("version")) is not int or data["version"] != 1):
        raise ValueError("expected a version 1 policy with known fields only")
    lists = []
    for name in ("allow", "deny"):
        values = data.get(name, [])
        if (not isinstance(values, list) or len(values) > 128 or
                any(not isinstance(p, str) or not p or len(p) > 256 for p in values)):
            raise ValueError(f"policy {name} must contain up to 128 nonempty glob strings")
        lists.append(tuple(values))
    limits = data.get("limits", {})
    if (not isinstance(limits, dict) or limits.keys() - DEFAULTS.keys() or
            any(type(n) is not int or n < 1 for n in limits.values())):
        raise ValueError("policy limits must be recognized positive integers")
    cache = data.get("allow_cache", False)
    if type(cache) is not bool:
        raise ValueError("policy allow_cache must be boolean")
    online = data.get("allow_online", False)
    if type(online) is not bool:
        raise ValueError("policy allow_online must be boolean")
    return Policy(*lists, limits, sha256(raw).hexdigest(), cache, online)


@contextmanager
def open_cache(path, scope):
    file = Path(path).absolute()
    parent = file.parent
    parent.mkdir(mode=0o700, exist_ok=True)
    directory = parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or (os.name == "posix" and (
            directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) & 0o077)):
        raise ValueError("cache needs a dedicated private directory (mode 0700 on POSIX)")
    try:
        fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (os.name == "posix" and (
                info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077)):
            raise ValueError("cache must be a private regular file")
    else:
        os.close(fd)
    db = sqlite3.connect(file, timeout=3)
    try:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE")
        app_id = db.execute("PRAGMA application_id").fetchone()[0]
        if app_id == 0 and not db.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone():
            db.execute(f"PRAGMA application_id = {APP_ID}")
            db.execute(f"PRAGMA user_version = {FORMAT}")
            db.execute("CREATE TABLE keyspace (scope TEXT NOT NULL)")
            db.execute("INSERT INTO keyspace VALUES (?)", (scope,))
            db.execute("CREATE TABLE cached (path TEXT PRIMARY KEY, stamp TEXT NOT NULL, payload TEXT NOT NULL)")
        elif app_id != APP_ID or db.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
            raise ValueError("not a compatible GREPCODE cache; choose a new cache path")
        elif db.execute("SELECT scope FROM keyspace").fetchone() != (scope,):
            raise ValueError("cache belongs to another root or policy; choose a new path")
        yield db
        db.commit()
    finally:
        db.close()


class Snapshots:
    def __init__(self, db, chunk_type):
        self.db, self.chunk_type = db, chunk_type
        self.hits = self.misses = 0
        self.kept = {}

    def remember(self, name, stamp):
        self.kept[name] = stamp

    def get(self, name, stamp, source, focus=None):
        self.remember(name, stamp)
        val = self.db.execute(
            "SELECT payload FROM cached WHERE path=? AND stamp=?", (name, str(stamp))
        ).fetchone()
        if val is None:
            self.misses += 1
            return None
        self.hits += 1
        lines = source_lines(source)
        rows = json.loads(val[0])
        chunks = []
        for start, end, symbol, terms, labels in rows:
            if not 1 <= start <= end <= len(lines):
                raise ValueError("invalid ranges in cache; choose a new cache path")
            if focus is not None and focus.isdisjoint(terms) and focus.isdisjoint(labels):
                continue
            chunks.append(self.chunk_type(name, start, end, "".join(lines[start - 1:end]),
                                          symbol, Counter(terms), frozenset(labels)))
        return chunks

    def put(self, name, stamp, chunks):
        self.remember(name, stamp)
        rows = [[c.start, c.end, c.symbol, dict(c.terms), sorted(c.labels)] for c in chunks]
        self.db.execute("INSERT OR REPLACE INTO cached VALUES (?, ?, ?)",
                        (name, str(stamp), json.dumps(rows, ensure_ascii=True, separators=(",", ":"))))

    def prune(self):
        existing = self.db.execute("SELECT path, stamp FROM cached").fetchall()
        self.db.executemany("DELETE FROM cached WHERE path=?",
                            ((name,) for name, stamp in existing if self.kept.get(name) != stamp))
