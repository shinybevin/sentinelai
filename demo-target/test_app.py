import pytest

from app import app


@pytest.fixture()
def client():
    app.config["TESTING"] = True

    with app.test_client() as client:
        yield client


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200


def test_inventory(client):
    response = client.get("/inventory")

    assert response.status_code == 200


def test_payment_without_discount_must_not_fail(client):
    response = client.get("/api/payment")

    assert response.status_code == 200


def test_payment_with_discount(client):
    response = client.post(
        "/api/payment",
        json={
            "amount": 100,
            "discount": 10
        }
    )

    assert response.status_code == 200
    assert response.json["total"] == 90
