"""Authentication views for the Conversations core app."""

from django.http import HttpResponseRedirect
from django.middleware.csrf import get_token

from lasuite.oidc_login.views import (
    OIDCAuthenticationCallbackView as LaSuiteOIDCAuthenticationCallbackView,
)
from lasuite.oidc_login.views import OIDCLogoutCallbackView as LaSuiteOIDCLogoutCallbackView
from lasuite.oidc_login.views import OIDCLogoutView as LaSuiteOIDCLogoutView

from core.authentication.backends import OIDCRoleAccessDenied

# Frontend path shown to users whose account is not allowed to access the app.
# Keep the trailing slash: the frontend is a Next.js static export with
# trailingSlash=true, so the canonical URL is /unauthorized/. Redirecting to the
# bare path makes the frontend nginx issue a directory redirect that leaks its
# internal listen port (e.g. :8080) and breaks behind the TLS ingress.
ACCESS_DENIED_PATH = "/unauthorized/"


class OIDCAuthenticationCallbackView(LaSuiteOIDCAuthenticationCallbackView):
    """Callback view that turns a role-based access denial into a friendly redirect.

    When the backend rejects a user for lacking a required role, the resulting
    exception bubbles up through the auth flow (it would otherwise surface as a
    raw 400). We intercept it here and redirect to the frontend access-denied
    page, instead of the default failure URL which is the app root and would
    bounce the user straight back into the login loop.
    """

    def get(self, request):
        """Handle the OIDC callback, redirecting denied users to the access-denied page."""
        try:
            return super().get(request)
        except OIDCRoleAccessDenied:
            # The denied user has no Django login, so no page has set the CSRF
            # cookie yet: set it now so the access-denied page can POST the
            # logout form that ends their identity provider session.
            get_token(request)
            return HttpResponseRedirect(f"{self.failure_url.rstrip('/')}{ACCESS_DENIED_PATH}")


class OIDCLogoutView(LaSuiteOIDCLogoutView):
    """Logout view that also ends the identity provider session of a denied user.

    A user denied by the access policy never gets a Django login, but the OIDC
    flow has already stored their ID token in the session and the identity
    provider session stays open. The parent view only logs out authenticated
    users, so signing in again would silently reuse the denied account. When an
    ID token is in the session, send the user to the provider's logout endpoint
    anyway so they can sign in with another account.
    """

    def post(self, request):
        """Start the provider logout for a denied user, else defer to the parent."""
        if not request.user.is_authenticated and request.session.get("oidc_id_token"):
            logout_response = self.construct_oidc_logout_response(request)
            if logout_response is not None:
                request.session.modified = True
                request.session.save()
                return logout_response
        return super().post(request)


class OIDCLogoutCallbackView(LaSuiteOIDCLogoutCallbackView):
    """Logout callback that clears the session of a denied user.

    The parent view only cleans up authenticated sessions; a denied user's
    session would keep their ID token after the provider logout. The session is
    flushed only when the callback carries the state stored by OIDCLogoutView:
    an anonymous session may also hold an outstanding login state, which a
    request with a missing or unknown state must not wipe.
    """

    def get(self, request):
        """Flush a denied user's session on a valid state, else defer to the parent."""
        if not request.user.is_authenticated:
            state = request.GET.get("state")
            if state and state in request.session.get("oidc_states", {}):
                request.session.flush()
            return HttpResponseRedirect(self.redirect_url)
        return super().get(request)
