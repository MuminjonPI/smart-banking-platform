from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import AssetService, AssetStatus


def test_end_to_end_asset_lifecycle():
    db = Path("test_assets.db")
    if db.exists():
        db.unlink()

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
