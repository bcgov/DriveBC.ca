import os
from io import BytesIO
from pathlib import Path

from apps.cms.models import (
    Advisory,
    Bulletin,
    EmergencyAlert,
    EmergencyAlertDetail,
    get_or_create_advisory_index,
    get_or_create_bulletin_index,
)
from apps.shared.enums import CacheKey
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.images import ImageFile
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from wagtail.images.models import Image
from wagtail.models import Page

# config/admin.py and apps/cms/urls.py only let in usernames ending in
# azureidir while FORCE_IDIR_AUTHENTICATION is on, and linking a sign-in to a
# user never renames it, so new admins get this suffix
IDIR_SUFFIX = '@azureidir'

# apps/cms/wagtail_hooks.py empties the CMS menu for anyone outside
# Moderators and Editors, superusers included
CMS_GROUP = 'Moderators'

# A page is sample content only with both the slug prefix and the marker, so
# --clear can't delete a page someone happened to call "Sample ...".  The
# marker is kept in search_description, which these page types don't show in
# the Wagtail editor (promote_panels is empty).
SAMPLE_SLUG_PREFIX = 'sample-'
SEED_MARKER = 'Created by seed_data'

SAMPLE_IMAGE_TITLE = 'Sample bulletin image'
SAMPLE_IMAGE_FILENAME = 'sample-bulletin.jpg'
# A webcam frame from the webcam tests, 800x450; bulletins need an image
SAMPLE_IMAGE_SOURCE = Path(__file__).resolve().parents[3] / 'webcam' / 'tests' / '228.jpg'

# Nothing clears the emergency alert lists when an alert is saved
CMS_CACHE_KEYS = [
    CacheKey.ADVISORY_LIST,
    CacheKey.BULLETIN_LIST,
    CacheKey.EMERGENCY_ALERT_LIST,
    CacheKey.EMERGENCY_ALERT_DETAIL_LIST,
]

NOT_REAL = ('<p>This is sample content for testing DriveBC. It is not real travel '
            'information.</p>')

# Polygons are (longitude, latitude) rings, closed when the geometry is built.
# An "update" is added to the body and published again, so the page shows as
# updated.
SAMPLE_ADVISORIES = [
    {
        'slug': 'sample-advisory-fraser-valley-rain',
        'title': 'Sample advisory: heavy rain in the Fraser Valley',
        'teaser': 'Heavy rain is expected on Highway 1 between Chilliwack and Hope.',
        'polygons': [[(-122.05, 49.05), (-121.35, 49.25), (-121.35, 49.45), (-121.60, 49.45),
                      (-122.05, 49.25)]],
        'body': [
            ('rich_text', NOT_REAL),
            ('subheading', 'What to expect'),
            ('rich_text', '<p>Standing water and reduced visibility on Highway 1. Allow extra '
                          'travel time and slow down.</p>'),
            ('callout', '<p>Check DriveBC before you leave for closures and delays.</p>'),
        ],
        'update': [
            ('subheading', 'Update'),
            ('rich_text', '<p>The rain warning has been extended through the weekend.</p>'),
        ],
    },
    {
        'slug': 'sample-advisory-coquihalla-snow',
        'title': 'Sample advisory: snow on the Coquihalla',
        'teaser': 'Snow is forecast for Highway 5 between Hope and Merritt.',
        'polygons': [[(-121.45, 49.40), (-121.20, 49.40), (-120.70, 50.05), (-120.70, 50.15),
                      (-120.90, 50.15), (-121.45, 49.55)]],
        'body': [
            ('rich_text', NOT_REAL),
            ('rich_text', '<p>Up to 25 cm of snow is expected over the summit. Winter tires or '
                          'chains are required.</p>'),
            ('callout', '<p>Commercial vehicles must carry chains on this route.</p>'),
        ],
    },
    {
        'slug': 'sample-advisory-sea-to-sky-rockfall',
        'title': 'Sample advisory: rockfall risk on the Sea to Sky',
        'teaser': '',  # the advisory list then shows the start of the body
        'polygons': [[(-123.25, 49.68), (-123.05, 49.68), (-122.88, 50.08), (-122.88, 50.16),
                      (-123.05, 50.16), (-123.25, 49.80)]],
        'body': [
            ('rich_text', NOT_REAL),
            ('rich_text', '<p>Rockfall is possible on Highway 99 between Squamish and Whistler '
                          'after recent freeze and thaw. Watch for debris on the road.</p>'),
        ],
    },
    {
        'slug': 'sample-advisory-central-interior-flooding',
        'title': 'Sample advisory: flooding near Prince George and Quesnel',
        'teaser': 'Spring runoff may flood low-lying roads in two areas.',
        'polygons': [
            [(-123.00, 53.80), (-122.50, 53.80), (-122.50, 54.02), (-123.00, 54.02)],
            [(-122.65, 52.88), (-122.35, 52.88), (-122.35, 53.08), (-122.65, 53.08)],
        ],
        'body': [
            ('rich_text', NOT_REAL),
            ('subheading', 'Areas affected'),
            ('rich_text', '<ul><li>Prince George and area</li><li>Quesnel and area</li></ul>'),
        ],
    },
    {
        'slug': 'sample-advisory-malahat-night-closures',
        'title': 'Sample advisory: night closures on the Malahat',
        'teaser': 'Highway 1 over the Malahat closes overnight for paving.',
        'polygons': [[(-123.62, 48.45), (-123.48, 48.45), (-123.48, 48.68), (-123.62, 48.68)]],
        'body': [
            ('rich_text', NOT_REAL),
            ('rich_text', '<p>Highway 1 is closed in both directions from 10 pm to 5 am, Sunday '
                          'to Thursday.</p>'),
        ],
    },
]

SAMPLE_BULLETINS = [
    {
        'slug': 'sample-bulletin-winter-tire-rules',
        'title': 'Sample bulletin: winter tire rules',
        'teaser': 'Most BC highways require winter tires from October 1 to March 31.',
        'body': [
            ('rich_text', NOT_REAL),
            ('subheading', 'Which tires count'),
            ('rich_text', '<ul><li>Tires with the mountain and snowflake symbol</li>'
                          '<li>Tires with the mud and snow symbol</li></ul>'),
            ('callout', '<p>Tread must be at least 3.5 mm deep.</p>'),
        ],
    },
    {
        'slug': 'sample-bulletin-highway-1-construction',
        'title': 'Sample bulletin: Highway 1 construction season',
        'teaser': 'Expect lane closures on Highway 1 through the summer.',
        'body': [
            ('rich_text', NOT_REAL),
            ('rich_text', '<p>Crews will be working on several sections of Highway 1. Plan ahead '
                          'and obey traffic control.</p>'),
        ],
        'update': [
            ('subheading', 'Update'),
            ('rich_text', '<p>Work near Revelstoke now runs until the end of September.</p>'),
        ],
    },
    {
        'slug': 'sample-bulletin-route-notifications',
        'title': 'Sample bulletin: get notified about your routes',
        'teaser': 'Save a route to get email when advisories affect it.',
        'body': [
            ('rich_text', NOT_REAL),
            ('rich_text', '<p>Sign in, save a route and turn on notifications to hear about '
                          'advisories along it.</p>'),
            ('callout', '<p>You can turn notifications off at any time.</p>'),
        ],
    },
]

SAMPLE_ALERT = {
    'slug': 'sample-emergency-alert',
    'title': 'Sample emergency alert',
    # The CMS allows 90 characters
    'alert': '<p>Sample emergency alert: this is test data, not a real emergency.</p>',
    'detail_slug': 'sample-emergency-alert-details',
    'detail_title': 'Sample emergency alert details',
    # The detail page only shows rich text blocks
    'detail_body': [
        ('rich_text', NOT_REAL),
        ('rich_text', '<p>In a real emergency this page explains what is happening and where '
                      'to find more information.</p>'),
    ],
}


def is_sample(page):
    return page.slug.startswith(SAMPLE_SLUG_PREFIX) and page.search_description == SEED_MARKER


def sample_pages(model):
    return model.objects.filter(slug__startswith=SAMPLE_SLUG_PREFIX, search_description=SEED_MARKER)


def multipolygon(rings):
    return MultiPolygon(*[Polygon(ring + [ring[0]]) for ring in rings], srid=4326)


def admin_emails():
    '''
    The distinct emails in DRIVEBC_ADMIN_EMAILS, lowercased.  Raises
    CommandError for an entry that isn't an email, or is too long for an
    IDIR-style username.
    '''

    max_length = get_user_model()._meta.get_field('username').max_length

    emails = []
    for entry in settings.DRIVEBC_ADMIN_EMAILS:
        email = entry.strip().lower()
        if not email or email in emails:
            continue

        try:
            validate_email(email)
        except ValidationError:
            raise CommandError(f'DRIVEBC_ADMIN_EMAILS takes email addresses, not IDIRs: {entry.strip()}')

        if len(email) + len(IDIR_SUFFIX) > max_length:
            raise CommandError(f'DRIVEBC_ADMIN_EMAILS: {email} is too long for a username; the limit is '
                               f'{max_length - len(IDIR_SUFFIX)} characters')

        emails.append(email)

    return emails


class Command(BaseCommand):

    help = ('Seed a database for development: make each email in DRIVEBC_ADMIN_EMAILS an admin, '
            'and publish sample advisories, bulletins and, optionally, an emergency alert')

    def add_arguments(self, parser):
        parser.add_argument('--advisories', type=int, default=len(SAMPLE_ADVISORIES),
                            help=f'Number of sample advisories to publish (default {len(SAMPLE_ADVISORIES)}, '
                                 '0 for none)')
        parser.add_argument('--bulletins', type=int, default=len(SAMPLE_BULLETINS),
                            help=f'Number of sample bulletins to publish (default {len(SAMPLE_BULLETINS)}, '
                                 '0 for none)')
        parser.add_argument('--emergency-alert', action='store_true',
                            help='Also publish a sample emergency alert with a detail page.  It shows on '
                                 'every page of the site, and only one alert can exist.')
        parser.add_argument('--clear', action='store_true',
                            help='First delete the sample pages and image this command created (slugs '
                                 f'starting {SAMPLE_SLUG_PREFIX}).  Never deletes users or other pages.')

    def handle(self, *args, **options):
        for name, samples in (('advisories', SAMPLE_ADVISORIES), ('bulletins', SAMPLE_BULLETINS)):
            if not 0 <= options[name] <= len(samples):
                raise CommandError(f'--{name} must be between 0 and {len(samples)}')

        self.grant_admins()

        with transaction.atomic():
            if options['clear']:
                self.clear()

            self.create_advisories(options['advisories'])
            self.create_bulletins(options['bulletins'])
            if options['emergency_alert']:
                self.create_emergency_alert()

        # Page saves clear some of these inside the transaction, so a request
        # in the meantime could have cached the old lists again
        cache.delete_many(CMS_CACHE_KEYS)

    def grant_admins(self):
        '''
        Make each email in DRIVEBC_ADMIN_EMAILS a superuser who sees the CMS
        menu, so testers can sign in as admins with their own IDIRs.

        apps.authentication.adapters links a sign-in to the first user with
        the same email, so an email that hasn't signed in yet gets a user
        with that email, no password and an IDIR-style username, which the
        person's first sign-in takes over.  An email whose sign-in would go to
        a user that isn't an IDIR user is skipped rather than made admin.

        Also puts the DJANGO_SUPERUSER_USERNAME superuser in the CMS group, so
        the password login sees the CMS menu, unless FORCE_IDIR_AUTHENTICATION
        keeps that login out anyway.

        Returns the admins.
        '''

        # Check every entry before changing anything
        emails = admin_emails()

        group, _ = Group.objects.get_or_create(name=CMS_GROUP)
        admins = []

        with transaction.atomic():
            self.add_superuser_to_cms(group)

            for email in emails:
                user = self.grant_admin(email, group)
                if user:
                    admins.append(user)

        return admins

    def grant_admin(self, email, group):
        '''
        Make the user a sign-in with email goes to an admin, creating it if
        there's none.  Returns the user, or None if it isn't an IDIR user.
        '''

        users = get_user_model().objects
        username = f'{email}{IDIR_SUFFIX}'

        # The user a sign-in with this email goes to
        matches = list(users.filter(email__iexact=email).order_by('pk'))
        user = matches[0] if matches else users.filter(username__iexact=username).first()

        if user is None:
            user = users.create_user(username=username, email=email)  # no password
            action = 'Created admin'

        elif not user.username.endswith('azureidir'):
            self.stderr.write(f'Skipped {email}: signing in with it would go to {user.username}, '
                              'which is not an IDIR user.  Change that user\'s email or list another '
                              'address.')
            return None

        elif user.is_staff and user.is_superuser and user.groups.filter(pk=group.pk).exists():
            action = 'Already admin'

        else:
            action = 'Made admin'

        user.email = email
        user.is_staff = True
        user.is_superuser = True
        user.save(update_fields=['email', 'is_staff', 'is_superuser'])
        user.groups.add(group)
        self.stdout.write(f'{action}: {user.username} ({email})')

        if not user.is_active:
            self.stderr.write(f'{user.username} is inactive, so can\'t sign in until reactivated')
        if len(matches) > 1:
            self.stderr.write(f'{len(matches)} users have {email}; signing in goes to {user.username}')

        return user

    def add_superuser_to_cms(self, group):
        ''' Put the createsuperuser account in the CMS group, if it can sign in '''

        if settings.FORCE_IDIR_AUTHENTICATION:
            return

        username = os.environ.get('DJANGO_SUPERUSER_USERNAME')
        user = get_user_model().objects.filter(username=username, is_superuser=True).first() if username else None
        if user and not user.groups.filter(pk=group.pk).exists():
            user.groups.add(group)
            self.stdout.write(f'Added {user.username} to {group.name}, so it sees the CMS menu')

    def clear(self):
        ''' Delete the sample pages, and the sample image if nothing else uses it '''

        counts = {}
        # Details before their alert, which would delete them with it
        for label, model in (('emergency alert details', EmergencyAlertDetail),
                             ('emergency alerts', EmergencyAlert),
                             ('advisories', Advisory),
                             ('bulletins', Bulletin)):
            counts[label] = 0
            for page in sample_pages(model):
                # Deleting a page also deletes the pages under it
                page.delete()
                counts[label] += 1

        counts['images'] = 0
        for image in Image.objects.filter(title=SAMPLE_IMAGE_TITLE):
            if Bulletin.objects.filter(image=image).exists():
                self.stderr.write(f'Kept image "{image.title}": a bulletin seed_data didn\'t create uses it')
                continue

            image.delete()
            counts['images'] += 1

        summary = ', '.join(f'{count} {label}' for label, count in counts.items())
        self.stdout.write(self.style.WARNING(f'Deleted {summary}'))

    def existing(self, parent, slug):
        '''
        Report a page already at parent with this slug, and return whether
        there is one.  Sample pages are left as they are; anything else with a
        sample slug is someone else's.
        '''

        page = Page.objects.child_of(parent).filter(slug=slug).first()
        if page is None:
            return False

        if is_sample(page):
            self.stdout.write(f'Already exists: {page.title}')
        else:
            self.stdout.write(self.style.WARNING(f'Skipped {slug}: a page seed_data didn\'t create uses that slug'))

        return True

    def add_page(self, parent, page):
        ''' Add page under parent as a draft, as the CMS does, then publish it '''

        page.live = False
        page.search_description = SEED_MARKER
        parent.add_child(instance=page)
        self.publish(page)

    def publish(self, page):
        '''
        Publish page's current content.  Publishing from code doesn't run the
        after_publish_page hooks, so no notification is sent; set
        last_notified_at as the hook would, since the frontend's read markers
        and Published/Updated labels use it.
        '''

        page.save_revision().publish()

        # Publishing saves a copy built from the revision, so page is stale
        page.refresh_from_db()

        if isinstance(page, (Advisory, Bulletin)):
            type(page).objects.filter(pk=page.pk).update(last_notified_at=page.last_published_at)
            page.last_notified_at = page.last_published_at

    def create_advisories(self, count):
        if not count:
            return

        index = get_or_create_advisory_index()
        created = 0
        for item in SAMPLE_ADVISORIES[:count]:
            if self.existing(index, item['slug']):
                continue

            advisory = Advisory(title=item['title'], slug=item['slug'], teaser=item['teaser'],
                                body=item['body'], geometry=multipolygon(item['polygons']))
            self.add_page(index, advisory)
            if item.get('update'):
                advisory.body = item['body'] + item['update']
                self.publish(advisory)

            self.stdout.write(f'Created advisory: {advisory.title}')
            created += 1

        self.stdout.write(self.style.SUCCESS(f'Created {created} sample advisories'))

    def create_bulletins(self, count):
        if not count:
            return

        index = get_or_create_bulletin_index()
        image = self.get_sample_image()
        created = 0
        for item in SAMPLE_BULLETINS[:count]:
            if self.existing(index, item['slug']):
                continue

            bulletin = Bulletin(title=item['title'], slug=item['slug'], teaser=item['teaser'],
                                body=item['body'], image=image,
                                image_alt_text='A highway overpass in fog, seen from a highway camera')
            self.add_page(index, bulletin)
            if item.get('update'):
                bulletin.body = item['body'] + item['update']
                self.publish(bulletin)

            self.stdout.write(f'Created bulletin: {bulletin.title}')
            created += 1

        self.stdout.write(self.style.SUCCESS(f'Created {created} sample bulletins'))

    def get_sample_image(self):
        ''' The image the sample bulletins share, with its file put back if it's gone '''

        image = Image.objects.filter(title=SAMPLE_IMAGE_TITLE).first()

        if image is None:
            image = Image(title=SAMPLE_IMAGE_TITLE, file=self.sample_image_file())
            image.save()
            self.stdout.write(f'Created image: {image.title}')

        # e.g., the local container was rebuilt and the database kept
        elif not image.file.storage.exists(image.file.name):
            image.renditions.all().delete()
            image.file = self.sample_image_file()  # sets width and height again
            image.save()
            self.stdout.write(f'Put back the missing file for image: {image.title}')

        return image

    def sample_image_file(self):
        return ImageFile(BytesIO(SAMPLE_IMAGE_SOURCE.read_bytes()), name=SAMPLE_IMAGE_FILENAME)

    def create_emergency_alert(self):
        alerts = list(EmergencyAlert.objects.all())
        sample = next((alert for alert in alerts if is_sample(alert)), None)
        if sample:
            self.stdout.write(f'Already exists: {sample.title}')
            return

        # Only one alert can exist, draft or live, and a real one is never touched
        if alerts:
            self.stdout.write(self.style.WARNING(
                f'Skipped emergency alert: "{alerts[0].title}" already exists and only one is allowed'))
            return

        root = Page.get_first_root_node()
        if self.existing(root, SAMPLE_ALERT['slug']):
            return

        alert = EmergencyAlert(title=SAMPLE_ALERT['title'], slug=SAMPLE_ALERT['slug'], alert=SAMPLE_ALERT['alert'],
                               live=False, search_description=SEED_MARKER)
        root.add_child(instance=alert)

        detail = EmergencyAlertDetail(title=SAMPLE_ALERT['detail_title'], slug=SAMPLE_ALERT['detail_slug'],
                                      body=SAMPLE_ALERT['detail_body'])
        self.add_page(alert, detail)

        # Pick up the child count, then link the detail page and publish
        alert.refresh_from_db()
        alert.detail_page_id = detail.pk
        self.publish(alert)

        self.stdout.write(self.style.SUCCESS(f'Created emergency alert: {alert.title}'))
