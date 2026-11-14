import requests

ANKI_URL = "http://127.0.0.1:8765"

def anki_request(action, params = None):
  payload = {
    "action": action,
    "version": 6,
    "params": params or {}
  }

  response = requests.post(
    ANKI_URL,
    json=payload,
    timeout=10
  )

  response.raise_for_status()
  data = response.json()

  if data["error"] is not None:
    raise RuntimeError(data["error"])

  return data["result"]