from io import StringIO

from allauth.socialaccount.models import SocialAccount
from apps.authentication.models import DriveBCUser
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase


class PasswordAccountsCommandTests(TestCase):
    def setUp(self):
        self.claimed = DriveBCUser.objects.create_user(
            username='claimed', email='victim@example.com', password='Str0ng-pass-123')

        self.keycloak = DriveBCUser.objects.create_user(
            username='keycloak@otp', email='keycloak@example.com')
        SocialAccount.objects.create(user=self.keycloak, provider='otp', uid='1')

        self.linked = DriveBCUser.objects.create_user(
            username='linked', email='linked@example.com', password='Str0ng-pass-123')
        SocialAccount.objects.create(user=self.linked, provider='otp', uid='2')

    def run_command(self, *args):
        out = StringIO()
        call_command('password_accounts', *args, stdout=out)
        return out.getvalue()

    def test_lists_only_accounts_with_a_usable_password(self):
        output = self.run_command()

        assert 'victim@example.com' in output
        assert 'linked@example.com' in output
        assert 'keycloak@example.com' not in output
        assert '2 account(s)' in output

    def test_flags_accounts_that_also_have_a_keycloak_login(self):
        lines = self.run_command().splitlines()

        linked = next(line for line in lines if 'linked@example.com' in line)
        claimed = next(line for line in lines if 'victim@example.com' in line)
        assert 'KEYCLOAK-LINKED' in linked
        assert 'KEYCLOAK-LINKED' not in claimed

    def test_disable_sets_unusable_password(self):
        self.run_command('--disable', 'claimed')

        self.claimed.refresh_from_db()
        assert not self.claimed.has_usable_password()
        assert 'victim@example.com' not in self.run_command()

    def test_disable_refuses_accounts_without_a_password(self):
        with self.assertRaises(CommandError):
            self.run_command('--disable', 'claimed', 'keycloak@otp')

        self.claimed.refresh_from_db()
        assert self.claimed.has_usable_password()
