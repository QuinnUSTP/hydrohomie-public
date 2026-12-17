from django.urls import path, re_path
from django.views.generic import RedirectView

from . import appapi, deviceapi, pwa, residentapi, seo, sosapi, views
from pages.api import ingest

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("sitemap.xml", seo.sitemap_xml, name="sitemap"),
    path("robots.txt", seo.robots_txt, name="robots"),
    path("health/", views.health, name="health"),
    path("app", RedirectView.as_view(url="/app/"), name="app-redirect"),
    path("app/", pwa.serve_pwa, name="app"),
    re_path(r"^app/(?P<path>.+)$", pwa.serve_pwa),
    path("api/app/health", appapi.health, name="app-health"),
    path("api/app/state", appapi.state, name="app-state"),
    path("api/app/me", sosapi.me, name="app-me"),
    path("api/app/auth/login", residentapi.login, name="app-login"),
    path("api/app/auth/register", residentapi.register, name="app-register"),
    path("api/app/auth/logout", residentapi.logout, name="app-logout"),
    path("api/app/sos", sosapi.create, name="app-sos"),
    re_path(r"^api/app/sos/(?P<pk>\d+)/(?P<action>location|cancel|found)$", sosapi.update, name="app-sos-action"),
    path("<slug:slug>/", views.info_page, name="info"),
    path("api/ingest/", ingest, name="ingest"),
    path("api/device/v1/enroll/", deviceapi.enroll, name="device-enroll"),
    path("api/device/v1/ping/", deviceapi.ping, name="device-ping"),
    path("api/device/v1/sos/", sosapi.device_list, name="device-sos"),
    path("api/device/v1/residents/", sosapi.device_residents, name="device-residents"),
    re_path(r"^api/device/v1/sos/(?P<pk>\d+)/status/$", sosapi.device_status, name="device-sos-status"),
]
