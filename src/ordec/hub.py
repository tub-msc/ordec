# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
JupyterHub single-user integration for the ORDeC web server.

When ordec is spawned by JupyterHub (e.g. via DockerSpawner, see support/hub/
in the repository), the hub routes ``/user/<name>/...`` to this server without
authenticating the requests itself. This module provides the pieces the
server needs to run behind the hub:

- **OAuth login against the hub**: browsers are redirected to the hub's
  OAuth authorize endpoint; the callback code is exchanged for a token,
  which identifies the hub user. Only the user this server was spawned for
  is accepted. Successful logins get a session cookie.
- **Auth-token handoff**: with a valid session cookie, the frontend fetches
  the ORDeC auth token from ``api/token`` (in classic standalone operation,
  the token travels in the URL fragment of the printed URL instead).
- **Activity reporting**: last-activity timestamps are POSTed to the hub so
  the idle culler (see support/hub/jupyterhub_config.py) can stop idle servers
  without misjudging long-lived websockets.

Everything here uses only the standard library; the ``jupyterhub`` package
is not required inside the user container. The HTTP-layer glue (routes,
responses, cookies on the wire) lives in server.py.
"""

import os
import json
import time
import base64
import hmac
import secrets
import threading
from datetime import datetime, timezone
from http.client import HTTPException
from http.cookies import SimpleCookie
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

STATE_TTL = 600  # seconds a pending OAuth state stays valid
# Bounds the in-memory session store. It only grows through logins that the hub
# authenticated, so this is an anti-accident limit, not the primary defense.
# (Pending OAuth states need no such bound: they are signed tokens, not rows.)
MAX_SESSIONS = 100


def url_path_join(*parts):
    """Join URL path segments with single slashes, keeping a leading slash."""
    stripped = [p.strip('/') for p in parts]
    joined = '/'.join(p for p in stripped if p)
    return '/' + joined if joined else '/'


# urlopen raises URLError (an OSError) for failed connections only. Errors while
# reading the response, e.g. RemoteDisconnected or TimeoutError, are not wrapped.
REQUEST_ERRORS = (OSError, HTTPException)


class HubAuthError(Exception):
    """OAuth code exchange or user lookup against the hub failed."""


class HubIntegration:
    COOKIE_SESSION = 'ordec-hub-session'
    COOKIE_STATE = 'ordec-hub-state'

    def __init__(self, *, prefix, api_url, api_token, client_id, user,
            callback_url=None, authorize_url=None, logout_url=None,
            activity_url=None, server_name='', activity_interval=300,
            scoreboard_url=None):
        """
        Args:
            prefix: URL path prefix this server is proxied under
                (JUPYTERHUB_SERVICE_PREFIX, e.g. "/user/alice/").
            api_url: hub-internal REST API base (JUPYTERHUB_API_URL).
            api_token: this server's hub API token; doubles as the OAuth
                client secret (JUPYTERHUB_API_TOKEN).
            client_id: OAuth client id (JUPYTERHUB_CLIENT_ID).
            user: the hub user this server belongs to; the only user
                accepted by the login (JUPYTERHUB_USER).
            callback_url: browser-facing OAuth callback path
                (JUPYTERHUB_OAUTH_CALLBACK_URL); defaults to
                prefix + "oauth_callback".
            authorize_url: browser-facing hub OAuth authorize endpoint.
            logout_url: browser-facing hub logout endpoint; the ORDeC UI's
                "End session" control navigates here.
            activity_url: hub endpoint for activity reports
                (JUPYTERHUB_ACTIVITY_URL); None disables reporting.
            server_name: named-server name, '' for the default server.
            activity_interval: seconds between activity reports.
            scoreboard_url: browser-facing URL of the competition
                scoreboard service, None when this deployment runs none;
                reported to the frontend, which only offers the competition
                course when there is one.
        """
        if not prefix.endswith('/'):
            prefix += '/'
        self.prefix = prefix
        self.api_url = api_url.rstrip('/')
        self.api_token = api_token
        self.client_id = client_id
        self.user = user
        self.callback_url = callback_url or (prefix + 'oauth_callback')
        self.authorize_url = authorize_url
        self.logout_url = logout_url
        self.activity_url = activity_url
        self.server_name = server_name
        self.activity_interval = activity_interval
        self.scoreboard_url = scoreboard_url

        self._lock = threading.Lock()
        # Signing key for OAuth state tokens; per process, since a state only
        # has to outlive one login (STATE_TTL).
        self._state_secret = secrets.token_bytes(32)
        self._sessions = {}  # session id -> username
        self._last_activity = time.time()
        self._reported_activity = 0.0

    @classmethod
    def from_env(cls, environ=None):
        """
        Build a HubIntegration from the JUPYTERHUB_* environment variables
        the hub sets for spawned servers. Returns None when not spawned by
        a hub (or when ORDEC_HUB_DISABLE is set); raises ValueError when the
        hub environment is present but incomplete.
        """
        if environ is None:
            environ = os.environ
        prefix = environ.get('JUPYTERHUB_SERVICE_PREFIX')
        api_token = environ.get('JUPYTERHUB_API_TOKEN')
        if not prefix or not api_token or environ.get('ORDEC_HUB_DISABLE'):
            return None
        # Without these, every login would fail much later with an opaque
        # error at the hub's authorize endpoint or in login_with_code;
        # a spawner that sets the two variables above always sets these too.
        client_id = environ.get('JUPYTERHUB_CLIENT_ID')
        user = environ.get('JUPYTERHUB_USER')
        if not client_id or not user:
            raise ValueError(
                "incomplete JupyterHub environment: JUPYTERHUB_CLIENT_ID "
                "and JUPYTERHUB_USER must be set alongside "
                "JUPYTERHUB_SERVICE_PREFIX/JUPYTERHUB_API_TOKEN")
        # Browser-facing hub endpoints: hub host (often empty = same host) +
        # hub base URL + hub path.
        hub_host = environ.get('JUPYTERHUB_HOST', '')
        base_url = environ.get('JUPYTERHUB_BASE_URL', '/')
        authorize_url = hub_host + url_path_join(
            base_url, 'hub/api/oauth2/authorize')
        logout_url = hub_host + url_path_join(base_url, 'hub/logout')
        return cls(
            prefix=prefix,
            api_url=environ.get('JUPYTERHUB_API_URL',
                'http://127.0.0.1:8081/hub/api'),
            api_token=api_token,
            client_id=client_id,
            user=user,
            callback_url=environ.get('JUPYTERHUB_OAUTH_CALLBACK_URL'),
            authorize_url=authorize_url,
            logout_url=logout_url,
            activity_url=environ.get('JUPYTERHUB_ACTIVITY_URL'),
            server_name=environ.get('JUPYTERHUB_SERVER_NAME', ''),
            # The flag is set by the spawner only when the hub runs the
            # scoreboard service (see support/hub/jupyterhub_config.py).
            scoreboard_url=(hub_host + url_path_join(base_url,
                'services/scoreboard') + '/')
                if environ.get('ORDEC_HUB_SCOREBOARD') else None,
        )

    # --- OAuth state (login CSRF protection) ---

    def new_state(self, next_url):
        """
        Mint the state for a pending OAuth login; the result goes into both
        the authorize redirect and the state cookie. next_url is where the
        browser goes after a successful callback.

        The state carries its own issue time and next_url, authenticated by
        HMAC, rather than naming a row in a server-side table. Minting one is
        unauthenticated (any page navigation does it), and a table would let a
        flood of such requests evict a real login's pending entry and break it.
        Nothing is stored, so there is nothing to evict or exhaust.
        """
        payload = f"{int(time.time())}:{next_url}".encode()
        body = base64.urlsafe_b64encode(payload).rstrip(b'=')
        return (body + b'.' + self._state_sig(body)).decode()

    def check_state(self, state):
        """
        Validate a state; returns its next_url, or None if the state was not
        issued here, is malformed, or has expired.

        Unlike a table entry a state is not consumed, so it stays valid for
        STATE_TTL. Replaying one is of no use by itself: the callback also
        requires the matching state cookie in the browser, and the hub accepts
        each OAuth code only once.
        """
        body, _, sig = state.encode().partition(b'.')
        if not hmac.compare_digest(sig, self._state_sig(body)):
            return None
        try:
            payload = base64.urlsafe_b64decode(
                body + b'=' * (-len(body) % 4)).decode()
            issued, next_url = payload.split(':', 1)
            if time.time() - int(issued) > STATE_TTL:
                return None
        except (ValueError, UnicodeDecodeError):
            return None
        return next_url or None

    def _state_sig(self, body):
        return base64.urlsafe_b64encode(
            hmac.digest(self._state_secret, body, 'sha256')).rstrip(b'=')

    def authorize_redirect_url(self, state):
        return self.authorize_url + '?' + urlencode({
            'client_id': self.client_id,
            'redirect_uri': self.callback_url,
            'response_type': 'code',
            'state': state,
        })

    # --- OAuth code exchange ---

    def login_with_code(self, code):
        """
        Exchange the OAuth authorization code for a token and resolve the
        user it belongs to. Returns the username; raises HubAuthError when
        the hub rejects the code or the user is not this server's user.
        """
        body = urlencode({
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': self.callback_url,
            'client_id': self.client_id,
            'client_secret': self.api_token,
        }).encode('ascii')
        req = Request(self.api_url + '/oauth2/token', data=body)
        req.add_header('Content-Type', 'application/x-www-form-urlencoded')
        try:
            with urlopen(req, timeout=10) as resp:
                access_token = json.loads(resp.read())['access_token']
        except (*REQUEST_ERRORS, KeyError, ValueError) as e:
            raise HubAuthError(f"OAuth code exchange failed: {e}") from e

        req = Request(self.api_url + '/user')
        req.add_header('Authorization', f'token {access_token}')
        try:
            with urlopen(req, timeout=10) as resp:
                username = json.loads(resp.read())['name']
        except (*REQUEST_ERRORS, KeyError, ValueError) as e:
            raise HubAuthError(f"hub user lookup failed: {e}") from e

        # Single-user gate, and it deliberately refuses hub admins as well. Do
        # not relax that (e.g. to make the admin panel's "access server" button
        # work): ORDeC renders participant-authored HTML from Reports as script
        # on this instance's origin, so in an admin's browser it would run
        # same-origin with /hub/admin, whose container mounts the docker socket.
        # Nothing else stops this: JupyterHub's built-in admin role holds
        # 'access:servers' and cannot be narrowed (load_roles refuses to
        # redefine it, and c.JupyterHub.admin_access is a no-op since
        # JupyterHub 2.0), so the hub does hand an admin a valid OAuth grant
        # for this instance. This check is the only guard, and it compares
        # identity, not scopes, so it holds however the hub hands out
        # 'access:servers' (admin role, shares, ...).
        if username != self.user:
            raise HubAuthError(
                f"user {username!r} is not authorized for this server")
        return username

    # --- Sessions ---

    def new_session(self, username):
        session_id = secrets.token_urlsafe(32)
        with self._lock:
            while len(self._sessions) >= MAX_SESSIONS:
                del self._sessions[next(iter(self._sessions))]
            self._sessions[session_id] = username
        return session_id

    def session_user_from_cookie(self, cookie_header):
        """Returns the authenticated username for a Cookie header, or None."""
        session_id = self.get_cookie(cookie_header, self.COOKIE_SESSION)
        if not session_id:
            return None
        with self._lock:
            return self._sessions.get(session_id)

    @staticmethod
    def get_cookie(cookie_header, name):
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(name)
        return morsel.value if morsel else None

    def cookie_str(self, name, value, secure, max_age=None):
        """Set-Cookie value scoped to this server's prefix."""
        parts = [f"{name}={value}", f"Path={self.prefix}",
            "HttpOnly", "SameSite=Lax"]
        if secure:
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        return "; ".join(parts)

    # --- Activity reporting ---

    def touch_activity(self):
        self._last_activity = time.time()

    def report_activity(self):
        """POST the last activity timestamp to the hub (if it advanced)."""
        if not self.activity_url:
            return
        last = self._last_activity
        if last <= self._reported_activity:
            return
        ts = datetime.fromtimestamp(last, timezone.utc).isoformat()
        payload = {
            'servers': {self.server_name: {'last_activity': ts}},
            'last_activity': ts,
        }
        req = Request(self.activity_url,
            data=json.dumps(payload).encode('utf8'))
        req.add_header('Authorization', f'token {self.api_token}')
        req.add_header('Content-Type', 'application/json')
        try:
            with urlopen(req, timeout=10):
                pass
        except REQUEST_ERRORS as e:
            # Non-fatal: the hub may be briefly unreachable; the next
            # interval retries. Worst case the idle culler acts on proxy
            # activity alone.
            print(f"hub activity report failed: {e}")
        else:
            self._reported_activity = last

    def start_activity_reporter(self):
        """Start the periodic activity reporter (daemon thread)."""
        if not self.activity_url:
            return
        def loop():
            # Initial report tells the hub the server is up and serving.
            self.report_activity()
            while True:
                time.sleep(self.activity_interval)
                self.report_activity()
        threading.Thread(target=loop, daemon=True,
            name='hub-activity-reporter').start()

    def service_url_bind(self, environ=None):
        """
        (hostname, port) to bind, from JUPYTERHUB_SERVICE_URL; None when the
        variable is absent.
        """
        if environ is None:
            environ = os.environ
        service_url = environ.get('JUPYTERHUB_SERVICE_URL')
        if not service_url:
            return None
        u = urlparse(service_url)
        return (u.hostname or '0.0.0.0', u.port or 8100)
