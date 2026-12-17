'''
Checks for staff areas that require an IDIR sign-in.

A username ending in "azureidir" only shows how the account was first
created. These checks look at how the current session signed in: through the
"idir" Keycloak login, with Keycloak reporting Azure IDIR as the identity
provider. The "idir" and "otp" logins share one Keycloak client and the
identity provider hint can be changed by the user, so the provider name alone
isn't enough.
'''
from allauth.account.authentication import get_authentication_records
from allauth.socialaccount.models import SocialAccount

IDIR_PROVIDER = 'idir'
IDIR_IDENTITY_PROVIDER = 'azureidir'

_CACHE_ATTR = '_drivebc_is_idir_session'


def get_identity_provider(account):
    '''
    The identity provider Keycloak reported at the account's last login: the
    identity_provider claim, or the suffix of preferred_username
    ("name@azureidir") if the realm doesn't send that claim.
    '''

    data = account.extra_data if isinstance(account.extra_data, dict) else {}
    claim_sets = [c for c in (data.get('id_token'), data.get('userinfo')) if isinstance(c, dict)]

    for claims in claim_sets:
        if claims.get('identity_provider'):
            return claims['identity_provider']

    for claims in claim_sets:
        username = claims.get('preferred_username')
        if isinstance(username, str) and '@' in username:
            return username.rsplit('@', 1)[1]

    return None


def _check_idir_session(request):
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return False

    uids = {
        record.get('uid')
        for record in get_authentication_records(request, user)
        if record.get('method') == 'socialaccount' and record.get('provider') == IDIR_PROVIDER
    }
    if not uids:
        return False

    accounts = SocialAccount.objects.filter(user=user, provider=IDIR_PROVIDER, uid__in=uids)
    return any(get_identity_provider(account) == IDIR_IDENTITY_PROVIDER for account in accounts)


def is_idir_session(request):
    ''' True if the current session signed in with IDIR '''

    # Admin pages check permission several times per request
    user_pk = getattr(getattr(request, 'user', None), 'pk', None)
    cached = getattr(request, _CACHE_ATTR, None)
    if cached is None or cached[0] != user_pk:
        cached = (user_pk, _check_idir_session(request))
        setattr(request, _CACHE_ATTR, cached)

    return cached[1]
