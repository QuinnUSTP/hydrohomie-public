from django.urls import path
from . import deviceapi, seo, views
from pages.api import ingest

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("sitemap.xml", seo.sitemap_xml, name="sitemap"),
    path("robots.txt", seo.robots_txt, name="robots"),
    path("health/", views.health, name="health"),
    path("<slug:slug>/", views.info_page, name="info"),
    path("api/ingest/", ingest, name="ingest"),
    path("api/device/v1/enroll/", deviceapi.enroll, name="device-enroll"),
    path("api/device/v1/ping/", deviceapi.ping, name="device-ping"),
]
