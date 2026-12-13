"""Separate per-process capabilities for the desktop window and phone relay."""
import os
import secrets
INTERNAL_TOKEN=secrets.token_urlsafe(32)
DESKTOP_TOKEN=secrets.token_urlsafe(32)

async def security_response_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    return response
def internal_headers():return {'X-Sakura-Internal':INTERNAL_TOKEN}
def is_internal(request):
    host=request.client.host if request.client else ''
    return host in ('127.0.0.1','::1') and secrets.compare_digest(request.headers.get('x-sakura-internal','').encode(),INTERNAL_TOKEN.encode())

def desktop_access_allowed(request):
    if os.environ.get('SAKURA_DESKTOP')!='1':return True
    host=request.client.host if request.client else ''
    return host in ('127.0.0.1','::1') and (is_internal(request) or
        secrets.compare_digest(request.headers.get('x-sakura-desktop','').encode(),DESKTOP_TOKEN.encode()))

def open_backend_identity(timeout):
    import gui_server
    from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):return None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    request=Request(f'http://{gui_server.HOST}:{gui_server.port}/api/identity',headers=internal_headers())
    return opener.open(request,timeout=timeout)

def install_desktop_access(profile, origin):
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
    backend=QUrl(origin)
    class DesktopRequests(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url=info.requestUrl()
            if url.scheme() in ('http','ws') and url.host()==backend.host() and url.port()==backend.port():
                info.setHttpHeader(b'X-Sakura-Desktop',DESKTOP_TOKEN.encode())
            elif any(bytes(key).lower()==b'x-sakura-desktop' for key in info.httpHeaders()):
                info.setHttpHeader(b'X-Sakura-Desktop',b'')
    interceptor=DesktopRequests(profile)
    profile.setUrlRequestInterceptor(interceptor)
    return interceptor
