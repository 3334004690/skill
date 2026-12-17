"""Cross-process record of video submissions. Do not persist keys, prompts or URLs."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


DIRECTORY = Path.home() / ".aimaxhug"
REQUEST_ID = re.compile(r"vid_[0-9a-f]{48}")


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def request_id_for(body, new_after=None):
    """Rechecking docs, prices or availability never mints another paid request."""
    if new_after is not None and not REQUEST_ID.fullmatch(new_after):
        raise ValueError("--new-after 需要上次返回的完整 request_id")
    return "vid_" + digest(["video", body, new_after])[:48]


class Submission:
    def __init__(self, client, request_id):
        if not REQUEST_ID.fullmatch(request_id):
            raise ValueError("视频请求号无效")
        self.request_id = request_id
        self.scope = digest(["local-video-account", client._api_key.strip()])

    @contextmanager
    def _db(self):
        DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(DIRECTORY / "video-requests.sqlite3"), timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                scope TEXT NOT NULL, request_id TEXT NOT NULL, body_hash TEXT NOT NULL,
                task_id TEXT, correction TEXT, alias_of TEXT, PRIMARY KEY (scope, request_id)
            )""")
            yield db

    def claim(self, body, new_after=None, correction=None):
        """Commit before POST. A crash leaves an uncertain request, never permission to resend."""
        fingerprint = digest(body)
        with self._db() as db:
            if correction:
                # Only a recorded rejection can be corrected, once, under its original ID.
                updated = db.execute("""UPDATE requests SET correction=NULL, body_hash=?
                    WHERE scope=? AND request_id=? AND correction=? AND task_id IS NULL""",
                    (fingerprint, self.scope, self.request_id, correction))
                if updated.rowcount:
                    # A fresh preview of the corrected body must resolve to this same task
                    # even when a caller drops --after-400 or the correction was automatic.
                    alias = request_id_for(body)
                    if alias != self.request_id:
                        claimed = db.execute("""INSERT OR IGNORE INTO requests
                            (scope,request_id,body_hash,alias_of) VALUES (?,?,?,?)""",
                            (self.scope, alias, fingerprint, self.request_id))
                        if not claimed.rowcount:
                            raise ValueError("纠正后的参数已有请求记录，请先查询对应任务")
                    return True
                row = db.execute("SELECT body_hash FROM requests WHERE scope=? AND request_id=?",
                                 (self.scope, self.request_id)).fetchone()
                if not row or row[0] != fingerprint:
                    raise ValueError("未找到可用的 400 纠正记录，禁止补发")
                return False
            if new_after:
                row = db.execute("SELECT body_hash FROM requests WHERE scope=? AND request_id=? AND alias_of IS NULL",
                                 (self.scope, new_after)).fetchone()
                if not row or row[0] != fingerprint:
                    raise ValueError("请使用本账号上次相同参数的请求号，禁止自行编造重新生成授权")
            inserted = db.execute("INSERT OR IGNORE INTO requests(scope,request_id,body_hash) VALUES (?,?,?)",
                                  (self.scope, self.request_id, fingerprint))
            return inserted.rowcount == 1

    def allow_correction(self, proof):
        with self._db() as db:
            db.execute("UPDATE requests SET correction=? WHERE scope=? AND request_id=? AND task_id IS NULL",
                       (proof, self.scope, self.request_id))

    def task(self):
        with self._db() as db:
            row = db.execute("SELECT task_id,alias_of FROM requests WHERE scope=? AND request_id=?",
                             (self.scope, self.request_id)).fetchone()
            if row and row[1]:
                self.request_id = row[1]
                row = db.execute("SELECT task_id FROM requests WHERE scope=? AND request_id=?",
                                 (self.scope, self.request_id)).fetchone()
            return row[0] if row else None

    def remember(self, task_id):
        with self._db() as db:
            db.execute("UPDATE requests SET task_id=?,correction=NULL WHERE scope=? AND request_id=?",
                       (task_id, self.scope, self.request_id))
