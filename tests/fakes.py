"""Finti server HTTP per testare senza rete."""
import json as _json


class FakeResponse:
    def __init__(self, status=200, json=None, text=None, content=None):
        self.status_code = status
        self._json = json
        self.text = text if text is not None else (_json.dumps(json) if json is not None else "")
        self.content = content if content is not None else self.text.encode()

    def json(self):
        if self._json is None:
            return _json.loads(self.text)
        return self._json


class FakeCookies(dict):
    pass


class FakeSession:
    """routes: lista di (metodo, sottostringa_url, risposta | callable(url, kwargs) | lista di risposte)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.headers = {}
        self.cookies = FakeCookies(access_token_web="x")

    def _handle(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for m, frag, resp in self.routes:
            if m == method and frag in url:
                if callable(resp):
                    return resp(url, kw)
                if isinstance(resp, list):
                    return resp.pop(0) if len(resp) > 1 else resp[0]
                return resp
        return FakeResponse(404, text="not found")

    def get(self, url, **kw):
        return self._handle("GET", url, **kw)

    def post(self, url, **kw):
        return self._handle("POST", url, **kw)


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def send(self, text, photo_url=None, button=None):
        self.sent.append({"text": text, "photo": photo_url, "button": button})
        return True
