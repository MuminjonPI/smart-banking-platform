import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, date
from enum import Enum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from base64 import b64encode
import hashlib


class AssetStatus(str, Enum):
    REGISTERED = "REGISTERED"
    ASSIGNED = "ASSIGNED"
    IN_REPAIR = "IN_REPAIR"
    LOST = "LOST"
    WRITTEN_OFF = "WRITTEN_OFF"


class OwnerType(str, Enum):
    EMPLOYEE = "EMPLOYEE"
    DEPARTMENT = "DEPARTMENT"
    BRANCH = "BRANCH"


ALLOWED_TRANSITIONS = {
    AssetStatus.REGISTERED: {AssetStatus.ASSIGNED, AssetStatus.IN_REPAIR, AssetStatus.LOST, AssetStatus.WRITTEN_OFF},
    AssetStatus.ASSIGNED: {AssetStatus.REGISTERED, AssetStatus.IN_REPAIR, AssetStatus.LOST, AssetStatus.WRITTEN_OFF},
    AssetStatus.IN_REPAIR: {AssetStatus.REGISTERED, AssetStatus.ASSIGNED, AssetStatus.LOST, AssetStatus.WRITTEN_OFF},
    AssetStatus.LOST: set(),
    AssetStatus.WRITTEN_OFF: set(),
}


@dataclass
class AssetService:
    db_path: str = "assets.db"

    def __post_init__(self):
        self._init_db()

    def _conn(self):
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        return c

    def _init_db(self):
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    description TEXT
                );
                CREATE TABLE IF NOT EXISTS owners (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_type TEXT NOT NULL,
                    label TEXT NOT NULL,
                    external_code TEXT,
                    UNIQUE(owner_type, label)
                );
                CREATE TABLE IF NOT EXISTS assets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL,
                    category_id INTEGER NOT NULL,
                    serial_number TEXT UNIQUE NOT NULL,
                    description TEXT,
                    image_url TEXT,
                    purchase_date TEXT,
                    expected_lifecycle_years INTEGER,
                    status TEXT NOT NULL DEFAULT 'REGISTERED',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(category_id) REFERENCES categories(id)
                );
                CREATE TABLE IF NOT EXISTS assignments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    asset_id INTEGER NOT NULL,
                    owner_type TEXT NOT NULL,
                    owner_id INTEGER NOT NULL,
                    assigned_at TEXT NOT NULL,
                    returned_at TEXT,
                    active INTEGER NOT NULL DEFAULT 1,
                    note TEXT,
                    FOREIGN KEY(asset_id) REFERENCES assets(id)
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    asset_id INTEGER,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    reason TEXT,
                    details TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _log(self, conn, action, actor, asset_id=None, reason=None, details=None):
        conn.execute(
            "INSERT INTO audit_logs(asset_id,action,actor,reason,details,created_at) VALUES(?,?,?,?,?,?)",
            (asset_id, action, actor, reason, details, datetime.utcnow().isoformat()),
        )

    def add_category(self, name, description=None):
        with self._conn() as conn:
            cur = conn.execute("INSERT INTO categories(name,description) VALUES(?,?)", (name, description))
            return {"id": cur.lastrowid, "name": name, "description": description}

    def add_owner(self, owner_type, label, external_code=None):
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO owners(owner_type,label,external_code) VALUES(?,?,?)",
                (owner_type, label, external_code),
            )
            return {"id": cur.lastrowid, "owner_type": owner_type, "label": label, "external_code": external_code}

    def add_asset(self, payload):
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO assets(name,type,category_id,serial_number,description,image_url,purchase_date,expected_lifecycle_years,status,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    payload["name"], payload["type"], payload["category_id"], payload["serial_number"],
                    payload.get("description"), payload.get("image_url"), payload.get("purchase_date"),
                    payload.get("expected_lifecycle_years"), AssetStatus.REGISTERED.value, datetime.utcnow().isoformat(),
                ),
            )
            self._log(conn, "ASSET_CREATED", "admin", cur.lastrowid, details=payload["serial_number"])
            row = conn.execute("SELECT * FROM assets WHERE id=?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_asset(self, asset_id):
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            return dict(row) if row else None

    def list_assets(self, status=None, q=None):
        sql = "SELECT * FROM assets WHERE 1=1"
        params = []
        if status:
            sql += " AND status=?"
            params.append(status)
        if q:
            sql += " AND (name LIKE ? OR serial_number LIKE ?)"
            params += [f"%{q}%", f"%{q}%"]
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC", params).fetchall()
            return [dict(r) for r in rows]

    def assign_asset(self, asset_id, owner_type, owner_id, actor, note=None):
        with self._conn() as conn:
            asset = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("Asset not found")
            if asset["status"] in [AssetStatus.LOST.value, AssetStatus.WRITTEN_OFF.value]:
                raise ValueError("Asset cannot be reassigned")
            owner = conn.execute("SELECT * FROM owners WHERE id=? AND owner_type=?", (owner_id, owner_type)).fetchone()
            if not owner:
                raise ValueError("Owner not found")

            conn.execute("UPDATE assignments SET active=0, returned_at=? WHERE asset_id=? AND active=1", (datetime.utcnow().isoformat(), asset_id))
            cur = conn.execute(
                "INSERT INTO assignments(asset_id,owner_type,owner_id,assigned_at,active,note) VALUES(?,?,?,?,1,?)",
                (asset_id, owner_type, owner_id, datetime.utcnow().isoformat(), note),
            )
            conn.execute("UPDATE assets SET status=? WHERE id=?", (AssetStatus.ASSIGNED.value, asset_id))
            self._log(conn, "ASSET_ASSIGNED", actor, asset_id, details=f"{owner_type}:{owner_id}")
            return dict(conn.execute("SELECT * FROM assignments WHERE id=?", (cur.lastrowid,)).fetchone())

    def change_status(self, asset_id, new_status, actor, reason=None):
        new_status_e = AssetStatus(new_status)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                raise ValueError("Asset not found")
            cur_status = AssetStatus(row["status"])
            if new_status_e != cur_status and new_status_e not in ALLOWED_TRANSITIONS[cur_status]:
                raise ValueError("Invalid status transition")
            conn.execute("UPDATE assets SET status=? WHERE id=?", (new_status_e.value, asset_id))
            if new_status_e != AssetStatus.ASSIGNED:
                conn.execute("UPDATE assignments SET active=0, returned_at=? WHERE asset_id=? AND active=1", (datetime.utcnow().isoformat(), asset_id))
            self._log(conn, "STATUS_CHANGED", actor, asset_id, reason=reason, details=f"to={new_status}")
            refreshed = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            return dict(refreshed)

    def return_asset(self, asset_id, actor, note=None):
        with self._conn() as conn:
            active = conn.execute("SELECT * FROM assignments WHERE asset_id=? AND active=1", (asset_id,)).fetchone()
            if not active:
                raise ValueError("No active assignment")
            conn.execute("UPDATE assignments SET active=0, returned_at=?, note=? WHERE id=?", (datetime.utcnow().isoformat(), note, active["id"]))
            conn.execute("UPDATE assets SET status=? WHERE id=?", (AssetStatus.REGISTERED.value, asset_id))
            self._log(conn, "ASSET_RETURNED", actor, asset_id, details=note)
            return dict(conn.execute("SELECT * FROM assignments WHERE id=?", (active["id"],)).fetchone())

    def history(self, asset_id):
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM assignments WHERE asset_id=? ORDER BY assigned_at DESC", (asset_id,)).fetchall()
            return [dict(r) for r in rows]

    def audit(self):
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def analytics(self):
        with self._conn() as conn:
            by_status = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM assets GROUP BY status").fetchall()}
            by_category = {r[0]: r[1] for r in conn.execute("SELECT c.name, COUNT(a.id) FROM categories c LEFT JOIN assets a ON a.category_id=c.id GROUP BY c.name").fetchall()}
            outdated = []
            rows = conn.execute("SELECT id,purchase_date,expected_lifecycle_years FROM assets WHERE purchase_date IS NOT NULL AND expected_lifecycle_years IS NOT NULL").fetchall()
            this_year = date.today().year
            for r in rows:
                try:
                    purchase_year = date.fromisoformat(r[1]).year
                except (TypeError, ValueError):
                    continue
                if this_year - purchase_year >= r[2]:
                    outdated.append(r[0])
            return {"by_status": by_status, "by_category": by_category, "outdated_asset_ids": outdated}

    def recommend_category(self, description):
        d = description.lower()
        if any(k in d for k in ["laptop", "server", "monitor", "terminal"]):
            return "IT"
        if any(k in d for k in ["camera", "security", "alarm", "access"]):
            return "Security"
        if any(k in d for k in ["desk", "chair", "printer", "paper", "office"]):
            return "Office"
        return "General"

    def qr_svg_data_url(self, asset_id):
        asset = self.get_asset(asset_id)
        if not asset:
            raise ValueError("Asset not found")
        payload = f"{asset['serial_number']}|{asset['name']}|{asset['status']}"
        bits = bin(int(hashlib.sha256(payload.encode()).hexdigest(), 16))[2:].zfill(21 * 21)[: 21 * 21]
        s = ['<svg xmlns="http://www.w3.org/2000/svg" width="210" height="210">', '<rect width="100%" height="100%" fill="white"/>']
        idx = 0
        for y in range(21):
            for x in range(21):
                if bits[idx] == "1":
                    s.append(f'<rect x="{x*10}" y="{y*10}" width="10" height="10" fill="black"/>')
                idx += 1
        s.append("</svg>")
        svg = "".join(s).encode()
        return "data:image/svg+xml;base64," + b64encode(svg).decode()


service = AssetService()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload):
        data = json.dumps(payload, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length).decode() or "{}")

    def do_GET(self):
        p = urlparse(self.path)
        try:
            if p.path == "/health":
                return self._send(200, {"ok": True})
            if p.path == "/assets":
                q = parse_qs(p.query)
                return self._send(200, service.list_assets(status=q.get("status", [None])[0], q=q.get("q", [None])[0]))
            if p.path == "/analytics":
                return self._send(200, service.analytics())
            if p.path == "/audit":
                return self._send(200, service.audit())
            if p.path.startswith("/assets/") and p.path.endswith("/history"):
                aid = int(p.path.split("/")[2])
                return self._send(200, service.history(aid))
            if p.path.startswith("/assets/") and p.path.endswith("/qr"):
                aid = int(p.path.split("/")[2])
                return self._send(200, {"qr_data_url": service.qr_svg_data_url(aid)})
            return self._send(404, {"error": "Not found"})
        except Exception as e:
            return self._send(400, {"error": str(e)})

    def do_POST(self):
        p = urlparse(self.path)
        body = self._json_body()
        try:
            if p.path == "/categories":
                return self._send(201, service.add_category(body["name"], body.get("description")))
            if p.path == "/owners":
                return self._send(201, service.add_owner(body["owner_type"], body["label"], body.get("external_code")))
            if p.path == "/assets":
                return self._send(201, service.add_asset(body))
            if p.path.startswith("/assets/") and p.path.endswith("/assign"):
                aid = int(p.path.split("/")[2])
                return self._send(200, service.assign_asset(aid, body["owner_type"], body["owner_id"], body.get("actor", "admin"), body.get("note")))
            if p.path.startswith("/assets/") and p.path.endswith("/return"):
                aid = int(p.path.split("/")[2])
                return self._send(200, service.return_asset(aid, body.get("actor", "admin"), body.get("note")))
            if p.path.startswith("/assets/") and p.path.endswith("/status"):
                aid = int(p.path.split("/")[2])
                return self._send(200, service.change_status(aid, body["new_status"], body.get("actor", "admin"), body.get("reason")))
            if p.path == "/ai/recommend-category":
                return self._send(200, {"recommended_category": service.recommend_category(body["description"])})
            return self._send(404, {"error": "Not found"})
        except Exception as e:
            return self._send(400, {"error": str(e)})


def run(host="0.0.0.0", port=8000):
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Asset service running on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    run()
