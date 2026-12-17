from unittest.mock import patch

from apps.cms.models import Advisory, SubPage
from apps.cms.preview import PREVIEW_MAX_AGE, is_valid_preview_token, make_preview_token
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient
from wagtail.models import Page

GEOMETRY = MultiPolygon(Polygon([
    (-123.5, 48.5), (-123.4, 48.5), (-123.4, 48.6), (-123.5, 48.5),
]))


class AdvisoryPreviewTokenTest(TestCase):
    def setUp(self):
        cache.clear()
        root = Page.objects.get(depth=1)
        self.draft = root.add_child(instance=Advisory(
            title='Unannounced closure', slug='draft', geometry=GEOMETRY, live=False,
            body='[{"id": "1", "type": "rich_text", "value": "Draft body"}]',
        ))
        self.published = root.add_child(instance=Advisory(
            title='Published title', slug='published', geometry=GEOMETRY, live=False,
            body='[{"id": "1", "type": "rich_text", "value": "Published body"}]',
        ))
        self.published.save_revision().publish()
        self.published.title = 'Draft title'
        self.published.save_revision()
        self.client = APIClient()

    def get(self, slug, **params):
        return self.client.get(f'/api/cms/advisories/{slug}/', params)

    def test_list_ignores_preview(self):
        response = self.client.get('/api/cms/advisories/', {'preview': 'true'})
        slugs = [item['slug'] for item in response.data]
        assert slugs == ['published']
        assert response.data[0]['title'] == 'Published title'

    def test_unpublished_page_needs_a_valid_token(self):
        assert self.get('draft').status_code == 404
        assert self.get('draft', preview='true').status_code == 404
        assert self.get('draft', preview='true', preview_token='forged').status_code == 404

        token = make_preview_token(self.draft)
        response = self.get('draft', preview='true', preview_token=token)
        assert response.status_code == 200
        assert response.data['title'] == 'Unannounced closure'

    def test_published_page_shows_draft_only_with_a_valid_token(self):
        assert self.get('published', preview='true').data['title'] == 'Published title'

        token = make_preview_token(self.published)
        assert self.get('published', preview='true', preview_token=token).data['title'] == 'Draft title'

    def test_token_is_tied_to_one_page(self):
        token = make_preview_token(self.published)
        assert self.get('draft', preview='true', preview_token=token).status_code == 404

    def test_token_expires(self):
        token = make_preview_token(self.draft)
        assert is_valid_preview_token(token, self.draft)

        with patch('django.core.signing.time.time', return_value=10**10):
            assert not is_valid_preview_token(token, self.draft)
        assert PREVIEW_MAX_AGE > 0


class AdvisorySubpagesTest(TestCase):
    def setUp(self):
        cache.clear()
        root = Page.objects.get(depth=1)
        self.advisory = root.add_child(instance=Advisory(
            title='Advisory', slug='with-subpages', geometry=GEOMETRY, live=False,
            body='[{"id": "1", "type": "rich_text", "value": "Body"}]',
        ))
        self.advisory.save_revision().publish()
        body = '[{"id": "1", "type": "rich_text", "value": "Sub"}]'
        self.advisory.add_child(instance=SubPage(title='Published sub', slug='published-sub', body=body))
        self.advisory.add_child(instance=SubPage(title='Draft sub', slug='draft-sub', body=body, live=False))
        self.client = APIClient()

    def subpage_titles(self, response):
        return sorted(page['title'] for page in response.data['subpages'])

    def test_public_responses_skip_unpublished_subpages(self):
        listing = self.client.get('/api/cms/advisories/')
        assert sorted(p['title'] for p in listing.data[0]['subpages']) == ['Published sub']

        detail = self.client.get('/api/cms/advisories/with-subpages/', {'preview': 'true'})
        assert self.subpage_titles(detail) == ['Published sub']

    def test_authorized_preview_shows_unpublished_subpages(self):
        token = make_preview_token(self.advisory)
        response = self.client.get('/api/cms/advisories/with-subpages/',
                                   {'preview': 'true', 'preview_token': token})
        assert self.subpage_titles(response) == ['Draft sub', 'Published sub']
