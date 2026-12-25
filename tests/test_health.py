from app.main import app


def test_health(client):
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.headers["X-Request-ID"]


def test_openapi_document_builds():
    assert "/reconciliation/batches" in app.openapi()["paths"]
