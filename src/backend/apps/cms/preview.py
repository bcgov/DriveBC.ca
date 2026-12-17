'''
Signed preview links for CMS drafts.

"Copy Preview URL" gives editors a frontend link they can share with people
who have no CMS login. The link carries a token tied to one page, so drafts
can't be read by guessing a slug or listing pages.
'''
from django.core import signing

PREVIEW_SALT = 'apps.cms.preview'
PREVIEW_MAX_AGE = 60 * 60 * 24 * 14  # two weeks


def make_preview_token(page):
    return signing.TimestampSigner(salt=PREVIEW_SALT).sign(str(page.pk))


def is_valid_preview_token(token, page):
    if not token:
        return False

    try:
        value = signing.TimestampSigner(salt=PREVIEW_SALT).unsign(token, max_age=PREVIEW_MAX_AGE)
    except signing.BadSignature:  # includes SignatureExpired
        return False

    return value == str(page.pk)
