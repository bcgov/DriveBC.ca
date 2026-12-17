from django.test import TestCase


class WagtailApiTest(TestCase):
    def test_documents_and_images_endpoints_are_not_public(self):
        for url in ['/api/wagtail/documents/', '/api/wagtail/images/']:
            with self.subTest(url=url):
                assert self.client.get(url).status_code == 404

    def test_pages_endpoint_still_available(self):
        assert self.client.get('/api/wagtail/pages/').status_code == 200
