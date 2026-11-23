"""Serve SubGuard through a proxy on another address (for example Netlify).

Netlify forwards each request to PythonAnywhere, so Flask sees the
PythonAnywhere address as the host. Flask-WTF then refuses every form sent
over HTTPS, because the browser's Referer is the Netlify address.

When PUBLIC_PROXY_HOST is set and a request carries the marker header that
netlify/netlify.toml adds, Flask is told the visitor's real address instead.
Requests without the marker (visits straight to PythonAnywhere) are unchanged.
Someone sending the marker by hand can only claim the one configured address.
"""

PROXY_MARKER_HEADER = "HTTP_X_SUBGUARD_PROXY"
PROXY_MARKER_VALUE = "netlify"


class PublicHostMiddleware:
    def __init__(self, wsgi_app, flask_app):
        self.wsgi_app = wsgi_app
        self.flask_app = flask_app

    def __call__(self, environ, start_response):
        public_host = (self.flask_app.config.get("PUBLIC_PROXY_HOST") or "").strip().lower()
        if public_host and environ.get(PROXY_MARKER_HEADER, "").strip().lower() == PROXY_MARKER_VALUE:
            environ["HTTP_HOST"] = public_host
            environ["wsgi.url_scheme"] = "https"  # the public address is HTTPS only
        return self.wsgi_app(environ, start_response)
