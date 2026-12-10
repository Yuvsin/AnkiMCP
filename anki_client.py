import requests

ANKI_URL = "http://127.0.0.1:8765"


def anki_request(action: str, params: dict | None = None):
    payload = {"action": action, "version": 6, "params": params or {}}
    try:
        response = requests.post(ANKI_URL, json=payload, timeout=10)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(
            f"AnkiConnect {action} request failed. Check that Anki Desktop is open "
            f"and AnkiConnect is listening at {ANKI_URL}. {exc}"
        ) from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(f"AnkiConnect returned invalid JSON for {action}.") from exc

    if not isinstance(data, dict) or not {"error", "result"} <= data.keys():
        raise RuntimeError(f"Invalid AnkiConnect response for {action}.")
    if data["error"] is not None:
        raise RuntimeError(f"AnkiConnect {action}: {data['error']}")
    return data["result"]
