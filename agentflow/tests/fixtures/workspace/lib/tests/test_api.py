from fastapi.testclient import TestClient

client = TestClient(None)


def test_read() -> None:
    assert client.get("/v1/greetings/ann").status_code == 200
