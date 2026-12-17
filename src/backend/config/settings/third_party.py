import os
from pathlib import Path

import environ

# Base dir and env
BASE_DIR = Path(__file__).resolve().parents[4]
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=True)

# Django REST
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.AllowAny",),
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ),
    "DEFAULT_RENDERER_CLASSES": (
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "DriveBC Timelapse API",
    "DESCRIPTION": "DriveBC Timelapse API",
    "VERSION": "1.0.0",
    "SWAGGER_UI_DIST": "SIDECAR",
}

# Huey
HUEY = {
    "connection": {
        "host": env("REDIS_HOST"),
        "port": env("REDIS_PORT"),
    },
    "immediate": False,
    "consumer": {
        "flush_locks": True,
        "workers": 4,
        "worker_type": "thread",
    }
}

# Wagtail
WAGTAIL_SITE_NAME = 'DriveBC'
WAGTAILEMBEDS_RESPONSIVE_HTML = True
WAGTAILADMIN_BASE_URL = env("FRONTEND_BASE_URL", default="http://localhost:3000/").rstrip("/")
# Documents link straight to /django-media/, which is public. Wagtail's own
# serve view lives under /drivebc-cms/, which nginx limits to government IPs.
# The headers that keep uploads from running script are set by serve_media.
WAGTAILDOCS_SERVE_METHOD = 'direct'
WAGTAILDOCS_EXTENSIONS = [
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'odt', 'ods', 'odp', 'csv', 'txt', 'zip',
    'jpg', 'jpeg', 'png', 'gif', 'webp',
]

# reCAPTCHA
DRF_RECAPTCHA_SECRET_KEY = env("DJANGO_RECAPTCHA_SECRET_KEY")

# On windows, GDAL and GEOS require explicit paths to the dlls
if os.name == "nt":
    GEOS_LIBRARY_PATH = env("GEOS_LIBRARY_PATH")
    GDAL_LIBRARY_PATH = env("GDAL_LIBRARY_PATH")

# Allauth
KEYCLOAK_CLIENT_ID = env("BCEID_CLIENT_ID")
KEYCLOAK_SECRET = env("BCEID_SECRET")
KEYCLOAK_URL = env("BCEID_URL")

ACCOUNT_ADAPTER = 'apps.authentication.adapters.AccountAdapter'
ALLAUTH_TRUSTED_PROXY_COUNT = 1

# need our own adapter to override various redirect url methods following
# login or logout

SOCIALACCOUNT_PROVIDERS = {
    'openid_connect': {
        'APPS': [
            {
                'provider_id': 'idir',
                'name': 'Azure IDIR via Keycloak',
                'client_id': KEYCLOAK_CLIENT_ID,
                'secret': KEYCLOAK_SECRET,
                'settings': {
                    'server_url': KEYCLOAK_URL,
                    'auth_params': {
                        'kc_idp_hint': 'azureidir',
                    },
                },
            },
            {
                'provider_id': 'otp',
                'name': 'One-time password via Keycloak',
                'client_id': KEYCLOAK_CLIENT_ID,
                'secret': KEYCLOAK_SECRET,
                'settings': {
                    'server_url': KEYCLOAK_URL,
                    'auth_params': {
                        'kc_idp_hint': 'otp',
                    },
                },
            },
        ],
        'EMAIL_AUTHENTICATION_AUTO_CONNECT': True,
        'EMAIL_AUTHENTICATION': True,
        'STORE_TOKENS': True,
    },
}

SOCIALACCOUNT_ADAPTER = 'apps.authentication.adapters.SocialAdapter'
ACCOUNT_EMAIL_VERIFICATION = "none"

# no local signup or password login; users sign in only via OTP/IDIR
SOCIALACCOUNT_ONLY = True
SOCIALACCOUNT_LOGIN_ON_GET = False
SOCIALACCOUNT_EMAIL_VERIFICATION = "none"
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_STORE_TOKENS = True
