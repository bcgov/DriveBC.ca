import os
import shutil
import tempfile
from io import StringIO
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from apps.authentication.adapters import SocialAdapter
from apps.cms.management.commands.seed_data import (
    CMS_GROUP,
    SAMPLE_ADVISORIES,
    SAMPLE_BULLETINS,
    SAMPLE_IMAGE_TITLE,
    Command,
    sample_pages,
)
from apps.cms.models import (
    Advisory,
    AdvisoryIndexPage,
    Bulletin,
    BulletinIndexPage,
    EmergencyAlert,
    EmergencyAlertDetail,
    get_or_create_advisory_index,
    get_or_create_bulletin_index,
)
from apps.cms.urls import require_idir_auth
from apps.shared.tests import BaseTest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core import mail
from django.core.files.images import ImageFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils.html import strip_tags
from rest_framework.test import APIClient
from wagtail.images.models import Image
from wagtail.models import Page

EMAIL = 'jane.smith@gov.bc.ca'
USERNAME = f'{EMAIL}@azureidir'

# CI sets DJANGO_SUPERUSER_USERNAME; seed_data reads it
NO_SUPERUSER = {'DJANGO_SUPERUSER_USERNAME': ''}

# Roughly British Columbia: (min lon, min lat, max lon, max lat)
BC_EXTENT = (-139.1, 48.2, -114.0, 60.0)


def seed(*args, **options):
    ''' Run seed_data and return its stdout and stderr '''

    stdout, stderr = StringIO(), StringIO()
    call_command('seed_data', *args, stdout=stdout, stderr=stderr, **options)
    return stdout.getvalue(), stderr.getvalue()


def body(text):
    return [('rich_text', f'<p>{text}</p>')]


@override_settings(DRIVEBC_ADMIN_EMAILS=[])
@patch.dict(os.environ, NO_SUPERUSER)
class TestGrantAdmins(TestCase):
    def setUp(self):
        self.users = get_user_model().objects
        self.existing = self.users.count()

    def new_users(self):
        return self.users.count() - self.existing

    def create_user(self, username, **fields):
        self.existing += 1
        return self.users.create_user(username=username, **fields)

    def grant(self):
        command = Command(stdout=StringIO(), stderr=StringIO())
        command.grant_admins()
        return command.stdout.getvalue(), command.stderr.getvalue()

    def assert_admin(self, user):
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.groups.filter(name=CMS_GROUP).exists())

    def test_does_nothing_when_unset(self):
        self.grant()

        self.assertEqual(self.new_users(), 0)

    @override_settings(DRIVEBC_ADMIN_EMAILS=['Jane.Smith@gov.bc.ca', ' ', 'jane.smith@gov.bc.ca'])
    def test_creates_one_passwordless_admin_per_email(self):
        output, _ = self.grant()

        self.assertEqual(self.new_users(), 1)
        user = self.users.get(username=USERNAME)
        self.assertEqual(user.email, EMAIL)
        self.assertFalse(user.has_usable_password())
        self.assert_admin(user)
        self.assertIn(f'Created admin: {USERNAME}', output)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_promotes_user_who_signed_in_with_idir(self):
        user = self.create_user('abc123@azureidir', email=EMAIL)

        output, _ = self.grant()

        self.assert_admin(user)
        self.assertEqual(user.username, 'abc123@azureidir')
        self.assertEqual(self.new_users(), 0)
        self.assertIn('Made admin: abc123@azureidir', output)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_lowercases_existing_users_email(self):
        user = self.create_user('abc123@azureidir', email='Jane.Smith@gov.bc.ca')

        self.grant()

        self.assert_admin(user)
        self.assertEqual(user.email, EMAIL)
        self.assertEqual(self.new_users(), 0)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_skips_email_whose_sign_in_goes_to_another_kind_of_user(self):
        user = self.create_user('otpuser', email=EMAIL)

        _, errors = self.grant()

        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(self.new_users(), 0)
        self.assertIn(f'Skipped {EMAIL}', errors)
        self.assertIn('otpuser', errors)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_ignores_user_with_another_email(self):
        other = self.create_user('def456@azureidir', email='john.smith@gov.bc.ca')

        self.grant()

        other.refresh_from_db()
        self.assertFalse(other.is_superuser)
        self.assert_admin(self.users.get(username=USERNAME))

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_rerun_keeps_one_user(self):
        self.grant()
        output, _ = self.grant()

        self.assertEqual(self.new_users(), 1)
        self.assertIn(f'Already admin: {USERNAME}', output)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_warns_when_inactive(self):
        self.create_user('abc123@azureidir', email=EMAIL, is_active=False)

        _, errors = self.grant()

        self.assertIn('abc123@azureidir is inactive', errors)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_promotes_the_user_sign_in_goes_to_when_users_share_an_email(self):
        first = self.create_user('abc123@azureidir', email=EMAIL)
        second = self.create_user('def456@azureidir', email=EMAIL)

        _, errors = self.grant()

        self.assert_admin(first)
        second.refresh_from_db()
        self.assertFalse(second.is_superuser)
        self.assertIn(f'2 users have {EMAIL}; signing in goes to abc123@azureidir', errors)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL, 'JSMITH'])
    def test_rejects_idir_instead_of_email(self):
        with self.assertRaisesMessage(CommandError, 'takes email addresses, not IDIRs: JSMITH'):
            self.grant()

        self.assertEqual(self.new_users(), 0)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[f'{"a" * 140}@gov.bc.ca'])
    def test_rejects_email_too_long_for_username(self):
        with self.assertRaisesMessage(CommandError, 'too long for a username'):
            self.grant()

        self.assertEqual(self.new_users(), 0)

    def test_puts_password_superuser_in_cms_group(self):
        user = self.users.create_superuser('admin', 'admin@example.com', 'password')

        with patch.dict(os.environ, {'DJANGO_SUPERUSER_USERNAME': 'admin'}):
            output, _ = self.grant()

        self.assertTrue(user.groups.filter(name=CMS_GROUP).exists())
        self.assertIn(f'Added admin to {CMS_GROUP}', output)

    @override_settings(FORCE_IDIR_AUTHENTICATION=True)
    def test_leaves_password_superuser_alone_when_idir_is_forced(self):
        user = self.users.create_superuser('admin', 'admin@example.com', 'password')

        with patch.dict(os.environ, {'DJANGO_SUPERUSER_USERNAME': 'admin'}):
            self.grant()

        self.assertFalse(user.groups.filter(name=CMS_GROUP).exists())

    def test_ignores_missing_password_superuser(self):
        with patch.dict(os.environ, {'DJANGO_SUPERUSER_USERNAME': 'nobody'}):
            output, _ = self.grant()

        self.assertEqual(output, '')

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_sign_in_goes_to_seeded_admin(self):
        self.grant()
        admin_user = self.users.get(username=USERNAME)

        request = RequestFactory().get('/')
        sociallogin = MagicMock()
        sociallogin.user.email = 'Jane.Smith@gov.bc.ca'
        sociallogin.account.provider = 'idir'
        SocialAdapter().pre_social_login(request, sociallogin)

        sociallogin.connect.assert_called_once_with(request, admin_user)

    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL], FORCE_IDIR_AUTHENTICATION=True)
    def test_seeded_admin_passes_idir_checks(self):
        self.grant()
        request = RequestFactory().get('/')
        request.user = self.users.get(username=USERNAME)

        self.assertTrue(admin.site.has_permission(request))
        response = require_idir_auth(lambda request: HttpResponse('ok'))(request)
        self.assertEqual(response.content, b'ok')


@override_settings(DRIVEBC_ADMIN_EMAILS=[])
@patch.dict(os.environ, NO_SUPERUSER)
class SeedTestCase(BaseTest):
    ''' Keeps sample image files out of src/media '''

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media = tempfile.mkdtemp()
        storages = {**settings.STORAGES, 'default': {
            'BACKEND': 'django.core.files.storage.FileSystemStorage',
            'OPTIONS': {'location': cls.media, 'base_url': '/django-media/'},
        }}
        cls.storage_override = override_settings(STORAGES=storages)
        cls.storage_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.storage_override.disable()
        shutil.rmtree(cls.media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def assert_tree_ok(self):
        self.assertEqual(Page.find_problems(), ([], [], [], [], []))

    def real_page(self, parent, page):
        parent.add_child(instance=page)
        page.save_revision().publish()
        return page

    def real_image(self):
        path = os.path.join(os.path.dirname(__file__), 'testimg.png')
        with open(path, 'rb') as file:
            image = Image(title='Real image', file=ImageFile(file, name='real.png'))
            image.save()
        return image

    def real_bulletin(self, image, slug='real-bulletin'):
        return self.real_page(get_or_create_bulletin_index(), Bulletin(
            title='Real bulletin', slug=slug, body=body('Real'), image=image, image_alt_text='Real'))


class TestCreateAdvisories(SeedTestCase):
    def test_publishes_advisories(self):
        seed(bulletins=0)

        advisories = list(sample_pages(Advisory))
        self.assertEqual(len(advisories), len(SAMPLE_ADVISORIES))
        index = AdvisoryIndexPage.objects.get()
        for advisory in advisories:
            self.assertTrue(advisory.live)
            self.assertIsNotNone(advisory.live_revision_id)
            self.assertFalse(advisory.has_unpublished_changes)
            self.assertEqual(advisory.get_parent().pk, index.pk)
            self.assertEqual(advisory.geometry.srid, 4326)
            min_lon, min_lat, max_lon, max_lat = advisory.geometry.extent
            self.assertTrue(BC_EXTENT[0] < min_lon and max_lon < BC_EXTENT[2], advisory.slug)
            self.assertTrue(BC_EXTENT[1] < min_lat and max_lat < BC_EXTENT[3], advisory.slug)

        self.assertEqual(len(Advisory.objects.get(slug='sample-advisory-central-interior-flooding').geometry), 2)
        self.assert_tree_ok()

    def test_sets_published_and_updated_times(self):
        seed(bulletins=0)

        for advisory in sample_pages(Advisory):
            if advisory.slug == 'sample-advisory-fraser-valley-rain':
                # Published twice, so the frontend shows it as updated
                self.assertEqual(advisory.revisions.count(), 2)
                self.assertLess(advisory.first_published_at, advisory.last_published_at)
                self.assertEqual(advisory.last_notified_at, advisory.last_published_at)
            else:
                self.assertEqual(advisory.last_notified_at, advisory.first_published_at)

    def test_api_lists_seeded_advisories(self):
        self.assertEqual(self.client.get('/api/cms/advisories/').data, [])  # cached

        seed(bulletins=0)

        response = self.client.get('/api/cms/advisories/')
        slugs = [advisory['slug'] for advisory in response.data]
        self.assertEqual(slugs, [item['slug'] for item in SAMPLE_ADVISORIES])
        self.assertIn('class="callout"', response.data[0]['body'])

    def test_rerun_creates_nothing(self):
        seed(bulletins=0)
        output, _ = seed(bulletins=0)

        self.assertEqual(sample_pages(Advisory).count(), len(SAMPLE_ADVISORIES))
        self.assertIn('Already exists: Sample advisory', output)
        self.assertIn('Created 0 sample advisories', output)

    def test_creates_fewer(self):
        seed(advisories=2, bulletins=0)

        self.assertEqual(sample_pages(Advisory).count(), 2)

    def test_none_creates_no_index(self):
        seed(advisories=0, bulletins=0)

        self.assertFalse(AdvisoryIndexPage.objects.exists())
        self.assertFalse(BulletinIndexPage.objects.exists())

    def test_leaves_page_with_sample_slug_alone(self):
        slug = SAMPLE_ADVISORIES[1]['slug']
        real = self.real_page(get_or_create_advisory_index(), Advisory(
            title='Real advisory', slug=slug, body=body('Real'),
            geometry=MultiPolygon(Polygon(((-123, 49), (-122, 49), (-122, 50), (-123, 49))), srid=4326)))

        output, _ = seed(bulletins=0)

        real.refresh_from_db()
        self.assertEqual(real.title, 'Real advisory')
        self.assertIn(f'Skipped {slug}', output)
        self.assertEqual(sample_pages(Advisory).count(), len(SAMPLE_ADVISORIES) - 1)

    @patch('apps.cms.wagtail_hooks.send_advisory_notifications')
    def test_sends_no_notifications(self, send):
        seed()

        send.assert_not_called()
        self.assertEqual(mail.outbox, [])


class TestCreateBulletins(SeedTestCase):
    def test_publishes_bulletins_with_image(self):
        self.assertEqual(self.client.get('/api/cms/bulletins/').data, [])  # cached

        seed(advisories=0)

        bulletins = list(sample_pages(Bulletin))
        self.assertEqual(len(bulletins), len(SAMPLE_BULLETINS))
        image = Image.objects.get(title=SAMPLE_IMAGE_TITLE)
        self.assertEqual((image.width, image.height), (800, 450))
        self.assertTrue(image.file.storage.exists(image.file.name))
        self.assertTrue(os.path.exists(os.path.join(self.media, image.file.name)))
        self.assertTrue(image.get_rendition('max-165x165'))
        for bulletin in bulletins:
            self.assertTrue(bulletin.live)
            self.assertEqual(bulletin.image_id, image.pk)
            self.assertTrue(bulletin.last_notified_at)

        response = self.client.get('/api/cms/bulletins/')
        self.assertEqual([bulletin['slug'] for bulletin in response.data], [item['slug'] for item in SAMPLE_BULLETINS])
        self.assertTrue(response.data[0]['image_url'].startswith('/django-media/original_images/'))
        self.assert_tree_ok()

    def test_rerun_keeps_one_image(self):
        seed(advisories=0)
        seed(advisories=0)

        self.assertEqual(Image.objects.filter(title=SAMPLE_IMAGE_TITLE).count(), 1)
        self.assertEqual(sample_pages(Bulletin).count(), len(SAMPLE_BULLETINS))

    def test_puts_back_missing_image_file(self):
        seed(advisories=0)
        image = Image.objects.get(title=SAMPLE_IMAGE_TITLE)
        image.file.storage.delete(image.file.name)

        output, _ = seed(advisories=0)

        image.refresh_from_db()
        self.assertTrue(image.file.storage.exists(image.file.name))
        self.assertEqual((image.width, image.height), (800, 450))
        self.assertEqual(Image.objects.filter(title=SAMPLE_IMAGE_TITLE).count(), 1)
        self.assertIn('Put back the missing file', output)


class TestCreateEmergencyAlert(SeedTestCase):
    def test_none_without_flag(self):
        seed()

        self.assertFalse(EmergencyAlert.objects.exists())

    def test_publishes_alert_with_detail_page(self):
        self.assertEqual(self.client.get('/api/cms/emergency-alert/').data, [])  # cached

        seed(advisories=0, bulletins=0, emergency_alert=True)

        alert = EmergencyAlert.objects.get()
        detail = EmergencyAlertDetail.objects.get()
        self.assertTrue(alert.live)
        self.assertTrue(detail.live)
        self.assertEqual(alert.detail_page_id, detail.pk)
        self.assertEqual(detail.get_parent().pk, alert.pk)
        self.assertLessEqual(len(strip_tags(alert.alert)), 90)

        data = self.client.get('/api/cms/emergency-alert/').data
        self.assertEqual(len(data), 1)
        self.assertIsNotNone(data[0]['live_revision'])
        self.assertTrue(data[0]['detail_url'].endswith('emergency-alert-detail/sample-emergency-alert-details'))
        self.assert_tree_ok()

    def test_skips_when_another_alert_exists(self):
        real = Page.get_first_root_node().add_child(instance=EmergencyAlert(
            title='Real alert', slug='real-alert', alert='<p>Real</p>', live=False))

        output, _ = seed(advisories=0, bulletins=0, emergency_alert=True)

        self.assertEqual(list(EmergencyAlert.objects.all()), [real])
        self.assertIn('Skipped emergency alert: "Real alert" already exists', output)

    def test_rerun_creates_nothing(self):
        seed(advisories=0, bulletins=0, emergency_alert=True)
        output, _ = seed(advisories=0, bulletins=0, emergency_alert=True)

        self.assertEqual(EmergencyAlert.objects.count(), 1)
        self.assertEqual(EmergencyAlertDetail.objects.count(), 1)
        self.assertIn('Already exists: Sample emergency alert', output)


class TestClear(SeedTestCase):
    def test_deletes_only_sample_content(self):
        seed(emergency_alert=True)
        sample_image = Image.objects.get(title=SAMPLE_IMAGE_TITLE)
        real_advisory = self.real_page(get_or_create_advisory_index(), Advisory(
            title='Real advisory', slug='real-advisory', body=body('Real'),
            geometry=MultiPolygon(Polygon(((-123, 49), (-122, 49), (-122, 50), (-123, 49))), srid=4326)))
        real_image = self.real_image()
        real_bulletin = self.real_bulletin(real_image)
        # Named like sample content, without the marker
        lookalike = self.real_page(Page.get_first_root_node(), Page(title='Sample page', slug='sample-page'))

        with self.captureOnCommitCallbacks(execute=True):
            output, _ = seed(advisories=0, bulletins=0, clear=True)

        for model in (Advisory, Bulletin, EmergencyAlert, EmergencyAlertDetail):
            self.assertFalse(sample_pages(model).exists(), model.__name__)
        self.assertFalse(Image.objects.filter(title=SAMPLE_IMAGE_TITLE).exists())
        self.assertFalse(sample_image.file.storage.exists(sample_image.file.name))
        for page in (real_advisory, real_bulletin, lookalike):
            self.assertTrue(Page.objects.filter(pk=page.pk).exists(), page.title)
        self.assertTrue(Image.objects.filter(pk=real_image.pk).exists())
        self.assertTrue(AdvisoryIndexPage.objects.exists())
        self.assertTrue(BulletinIndexPage.objects.exists())
        self.assertIn('Deleted 1 emergency alert details, 1 emergency alerts, 5 advisories, 3 bulletins, 1 images', output)
        self.assert_tree_ok()

    def test_keeps_sample_image_another_bulletin_uses(self):
        seed(advisories=0)
        self.real_bulletin(Image.objects.get(title=SAMPLE_IMAGE_TITLE))

        _, errors = seed(advisories=0, bulletins=0, clear=True)

        self.assertTrue(Image.objects.filter(title=SAMPLE_IMAGE_TITLE).exists())
        self.assertIn('Kept image', errors)

    def test_keeps_another_alert(self):
        real = Page.get_first_root_node().add_child(instance=EmergencyAlert(
            title='Real alert', slug='real-alert', alert='<p>Real</p>', live=False))

        seed(advisories=0, bulletins=0, clear=True)

        self.assertTrue(EmergencyAlert.objects.filter(pk=real.pk).exists())

    def test_reseeds_after_clearing(self):
        seed()
        seed(clear=True)

        self.assertEqual(sample_pages(Advisory).count(), len(SAMPLE_ADVISORIES))
        self.assertEqual(sample_pages(Bulletin).count(), len(SAMPLE_BULLETINS))
        self.assert_tree_ok()


class TestHandle(SeedTestCase):
    @override_settings(DRIVEBC_ADMIN_EMAILS=[EMAIL])
    def test_rejects_bad_counts_before_changing_anything(self):
        with self.assertRaisesMessage(CommandError, '--advisories must be between 0 and 5'):
            seed(advisories=len(SAMPLE_ADVISORIES) + 1)
        with self.assertRaisesMessage(CommandError, '--bulletins must be between 0 and 3'):
            seed(bulletins=-1)

        self.assertFalse(get_user_model().objects.filter(email=EMAIL).exists())

    @patch.object(Command, 'create_bulletins', side_effect=RuntimeError('broken'))
    def test_failure_leaves_no_pages(self, _):
        with self.assertRaises(RuntimeError):
            seed()

        self.assertFalse(sample_pages(Advisory).exists())


# Only the repository has the Dockerfile, not the image
DOCKERFILE = settings.BASE_DIR / 'compose' / 'backend' / 'Dockerfile'


@skipUnless(DOCKERFILE.exists(), 'no Dockerfile')
class TestPackaging(TestCase):
    def test_dockerfile_leaves_out_both_files(self):
        ''' rm -f keeps quiet if a file it names has moved '''

        dockerfile = DOCKERFILE.read_text()
        for path in ('apps/cms/management/commands/seed_data.py', 'apps/cms/tests/test_seed_data.py'):
            self.assertIn(path, dockerfile)
            self.assertTrue((settings.BASE_DIR / 'src' / 'backend' / path).exists(), path)
