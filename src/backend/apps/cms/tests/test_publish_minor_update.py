from unittest.mock import MagicMock

from apps.authentication.models import DriveBCUser
from apps.cms.models import Advisory
from apps.cms.wagtail_hooks import PublishMinorUpdateMenuItem
from django.contrib.auth.models import Group, Permission
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.test import TestCase
from wagtail.models import GroupPagePermission, Page

GEOMETRY = MultiPolygon(Polygon([
    (-123.5, 48.5), (-123.4, 48.5), (-123.4, 48.6), (-123.5, 48.5),
]))


class PublishMinorUpdateTest(TestCase):
    def setUp(self):
        root = Page.objects.get(depth=1)
        self.advisory = root.add_child(instance=Advisory(
            title='Published title', slug='minor', geometry=GEOMETRY, live=False,
            body='[{"id": "1", "type": "rich_text", "value": "Body"}]',
        ))
        self.advisory.save_revision().publish()
        self.advisory.title = 'Draft title'
        self.advisory.save_revision()

        # Can open the CMS and edit pages, but not publish them
        self.author = DriveBCUser.objects.create_user(username='author', email='author@example.com')
        authors = Group.objects.create(name='Authors')
        authors.permissions.add(Permission.objects.get(codename='access_admin'))
        GroupPagePermission.objects.create(
            group=authors, page=root, permission=Permission.objects.get(codename='change_page'))
        self.author.groups.add(authors)

        self.admin = DriveBCUser.objects.create_superuser(
            username='admin', email='admin@example.com', password='Str0ng-pass-123')

        self.url = f'/drivebc-cms/publish-minor-update/{self.advisory.pk}/'

    def live_title(self):
        return Page.objects.get(pk=self.advisory.pk).specific.title

    def test_user_without_publish_permission_is_refused(self):
        self.client.force_login(self.author)

        response = self.client.post(self.url)

        assert response.status_code == 403
        assert self.live_title() == 'Published title'

    def test_user_with_publish_permission_publishes(self):
        self.client.force_login(self.admin)

        response = self.client.post(self.url)

        assert response.status_code == 302
        assert self.live_title() == 'Draft title'

    def test_page_locked_by_someone_else_is_refused(self):
        Page.objects.filter(pk=self.advisory.pk).update(locked=True, locked_by=self.author)
        self.client.force_login(self.admin)

        assert self.client.post(self.url).status_code == 403
        assert self.live_title() == 'Published title'

    def test_missing_page_is_not_found(self):
        self.client.force_login(self.admin)
        assert self.client.post('/drivebc-cms/publish-minor-update/999999/').status_code == 404

    def test_menu_item_hidden_without_publish_permission(self):
        item = PublishMinorUpdateMenuItem()
        page = Page.objects.get(pk=self.advisory.pk)

        assert page.permissions_for_user(self.author).can_edit()
        for user, shown in ((self.author, False), (self.admin, True)):
            with self.subTest(user=user.username):
                context = {'view': 'edit', 'page': page, 'request': MagicMock(user=user),
                           'lock': None, 'locked_for_user': False}
                assert item.is_shown(context) is shown
