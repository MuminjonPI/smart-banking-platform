from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import AssetService, AssetStatus


def test_end_to_end_asset_lifecycle(tmp_path):
    db = tmp_path / "test_assets.db"

    svc = AssetService(str(db))

    category = svc.add_category("IT", "IT equipment")
    owner = svc.add_owner("EMPLOYEE", "Alice Admin", "alice@example.com")

    asset = svc.add_asset(
        {
            "name": "ThinkPad X1",
            "type": "Laptop",
            "category_id": category["id"],
            "serial_number": "SN-001",
            "description": "Developer laptop",
            "purchase_date": "2020-01-01",
            "expected_lifecycle_years": 3,
        }
    )
    assigned = svc.assign_asset(asset["id"], "EMPLOYEE", owner["id"], actor="admin")
    assert assigned["active"] == 1

    updated = svc.change_status(asset["id"], AssetStatus.LOST.value, actor="admin", reason="Missing")
    assert updated["status"] == AssetStatus.LOST.value

    try:
        svc.assign_asset(asset["id"], "EMPLOYEE", owner["id"], actor="admin")
        assert False
    except ValueError:
        pass

    qr = svc.qr_svg_data_url(asset["id"])
    assert qr.startswith("data:image/svg+xml;base64,")

    analytics = svc.analytics()
    assert "by_status" in analytics
    assert asset["id"] in analytics["outdated_asset_ids"]


def test_foreign_keys_reject_unknown_category(tmp_path):
    db = tmp_path / "test_foreign_keys.db"

    svc = AssetService(str(db))

    try:
        svc.add_asset(
            {
                "name": "Orphan",
                "type": "Laptop",
                "category_id": 999,
                "serial_number": "SN-ORPHAN",
            }
        )
        assert False
    except sqlite3.IntegrityError as exc:
        assert "FOREIGN KEY constraint failed" in str(exc)


def test_non_assigned_status_closes_active_assignment(tmp_path):
    db = tmp_path / "test_assignment_status.db"

    svc = AssetService(str(db))
    category = svc.add_category("IT")
    owner = svc.add_owner("EMPLOYEE", "Bob")
    asset = svc.add_asset(
        {
            "name": "Laptop",
            "type": "Laptop",
            "category_id": category["id"],
            "serial_number": "SN-STATUS",
        }
    )

    svc.assign_asset(asset["id"], "EMPLOYEE", owner["id"], actor="admin")
    svc.change_status(asset["id"], AssetStatus.IN_REPAIR.value, actor="admin")

    history = svc.history(asset["id"])
    assert history[0]["active"] == 0
    assert history[0]["returned_at"] is not None

    try:
        svc.return_asset(asset["id"], actor="admin")
        assert False
    except ValueError:
        pass


def test_malformed_purchase_date_is_ignored_by_analytics(tmp_path):
    db = tmp_path / "test_malformed_date.db"

    svc = AssetService(str(db))
    category = svc.add_category("IT")
    asset = svc.add_asset(
        {
            "name": "Malformed date asset",
            "type": "Laptop",
            "category_id": category["id"],
            "serial_number": "SN-MALFORMED",
            "purchase_date": "not-a-date",
            "expected_lifecycle_years": 3,
        }
    )

    analytics = svc.analytics()
    assert asset["id"] not in analytics["outdated_asset_ids"]
