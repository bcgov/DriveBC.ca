import os

from apps.authentication.models import DriveBCUser
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.management.base import BaseCommand, CommandError

ROW = '{username:<40} {email:<40} {joined:<10} {last_login:<10} {flags}'


def password_accounts():
    '''
    Accounts with a usable password.

    Users sign in only through Keycloak, and accounts it creates have no
    password, so these were made by the old local signup page, the startup
    superuser, or by hand. Social logins are linked to existing accounts by
    email, so one made with someone else's email captures that person's
    first sign-in. If it also has a Keycloak login, that has already
    happened and whoever set the password can still sign in to it.
    '''
    return (
        DriveBCUser.objects
        .exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX)
        .exclude(password='')
        .prefetch_related('socialaccount_set')
        .order_by('date_joined')
    )


class Command(BaseCommand):
    help = ('List accounts that have a password, flagging any that also have '
            'a Keycloak login, and optionally disable their passwords')

    def add_arguments(self, parser):
        parser.add_argument('--disable', nargs='+', metavar='USERNAME',
                            help='Set an unusable password on these listed accounts')

    def handle(self, *args, **options):
        accounts = password_accounts()

        if options['disable']:
            self.disable(accounts, options['disable'])
            return

        startup_superuser = os.getenv('DJANGO_SUPERUSER_USERNAME')
        self.stdout.write(ROW.format(username='username', email='email', joined='joined',
                                     last_login='last login', flags='flags'))
        for user in accounts:
            flags = [name for name, on in (
                ('KEYCLOAK-LINKED', bool(user.socialaccount_set.all())),
                ('startup-superuser', user.username == startup_superuser),
                ('superuser', user.is_superuser),
                ('staff', user.is_staff),
                ('inactive', not user.is_active),
            ) if on]
            self.stdout.write(ROW.format(
                username=user.username,
                email=user.email,
                joined=f'{user.date_joined:%Y-%m-%d}',
                last_login=f'{user.last_login:%Y-%m-%d}' if user.last_login else 'never',
                flags=','.join(flags),
            ))
        self.stdout.write(f'{accounts.count()} account(s)')

    def disable(self, accounts, usernames):
        startup_superuser = os.getenv('DJANGO_SUPERUSER_USERNAME')
        users = list(accounts.filter(username__in=usernames))
        missing = set(usernames) - {user.username for user in users}
        if missing:
            raise CommandError(
                'No usable password on these accounts, so nothing was changed: '
                + ', '.join(sorted(missing)))

        for user in users:
            user.set_unusable_password()
            user.save(update_fields=['password'])
            self.stdout.write(f'Disabled password for {user.username}')
            if user.username == startup_superuser:
                self.stdout.write('  This is the startup superuser; start.sh will not reset it.')
