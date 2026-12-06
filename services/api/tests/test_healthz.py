from fastapi.testclient import TestClient

from ptp_api.main import create_app


def test_healthz_reports_ok_with_service_version() -> None:
    client = TestClient(create_app())

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}
