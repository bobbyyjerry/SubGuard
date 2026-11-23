"""Serving SubGuard through Netlify while Flask runs on PythonAnywhere."""
import re

import pytest

ORIGIN = "https://bobbyyjerry.pythonanywhere.com"
PUBLIC = "subguard-demo.netlify.app"
PASSWORD = "a sample passphrase"
VIA_NETLIFY = {"X-SubGuard-Proxy": "netlify"}


@pytest.fixture
def secure_app(app):
    app.config.update(WTF_CSRF_ENABLED=True, PUBLIC_PROXY_HOST=PUBLIC)
    return app


def _token(client, path, headers):
    html = client.get(path, base_url=ORIGIN, headers=headers).get_data(as_text=True)
    return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)[1]


def _register(client, headers, referer):
    data = {"email": "owner@example.com", "password": PASSWORD, "confirm_password": PASSWORD,
            "csrf_token": _token(client, "/register", headers)}
    return client.post("/register", base_url=ORIGIN, data=data, headers={**headers, "Referer": referer})


def test_forms_work_through_netlify_and_redirects_stay_on_it(secure_app):
    client = secure_app.test_client()
    response = _register(client, VIA_NETLIFY, f"https://{PUBLIC}/register")
    assert response.status_code == 302
    # Relative redirect: the browser stays on the Netlify address.
    assert response.location == "/dashboard/"
    cookie = next(v for k, v in response.headers if k == "Set-Cookie" and v.startswith("session="))
    assert "Domain=" not in cookie  # the cookie belongs to whichever address the browser used

    # Signed in through Netlify; logging out also needs its CSRF token.
    page = client.get("/dashboard/", base_url=ORIGIN, headers=VIA_NETLIFY)
    assert page.status_code == 200 and b"Log out" in page.data
    token = _token(client, "/dashboard/", VIA_NETLIFY)
    logout = client.post("/logout", base_url=ORIGIN, data={"csrf_token": token},
                         headers={**VIA_NETLIFY, "Referer": f"https://{PUBLIC}/dashboard/"})
    assert logout.status_code == 302 and not logout.location.startswith("http")
    assert client.get("/settings/", base_url=ORIGIN, headers=VIA_NETLIFY).location.startswith("/login")


def test_direct_visits_to_pythonanywhere_still_work(secure_app):
    response = _register(secure_app.test_client(), {}, f"{ORIGIN}/register")
    assert response.status_code == 302


def test_csrf_still_refuses_other_sites(secure_app):
    # A form posted from another site is refused, through Netlify or not.
    assert _register(secure_app.test_client(), VIA_NETLIFY, "https://evil.example/").status_code == 400
    assert _register(secure_app.test_client(), {}, "https://evil.example/").status_code == 400
    # Without the marker, the Netlify address is not trusted.
    assert _register(secure_app.test_client(), {}, f"https://{PUBLIC}/register").status_code == 400


def test_marker_does_nothing_unless_the_public_host_is_set(app):
    app.config.update(WTF_CSRF_ENABLED=True, PUBLIC_PROXY_HOST=None)
    assert _register(app.test_client(), VIA_NETLIFY, f"https://{PUBLIC}/register").status_code == 400
    assert _register(app.test_client(), VIA_NETLIFY, f"{ORIGIN}/register").status_code == 302
