import tempfile
from pathlib import Path

from apps.shared.tests import BaseTest
from apps.shared.views import serve_media
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import RequestFactory
from django.urls import resolve
from wagtail.documents import get_document_model


class TestDocumentUploads(BaseTest):
    def make_document(self, filename):
        Document = get_document_model()
        return Document(title=filename, file=ContentFile(b'<script>alert(1)</script>', name=filename))

    def test_script_capable_types_are_rejected(self):
        for filename in ['notice.html', 'notice.htm', 'notice.svg', 'notice.xhtml', 'notice.xml', 'notice.js']:
            with self.subTest(filename=filename), self.assertRaises(ValidationError):
                self.make_document(filename).full_clean()

    def test_office_documents_are_accepted(self):
        for filename in ['notice.pdf', 'notice.docx', 'notice.xlsx', 'notice.csv', 'map.png']:
            with self.subTest(filename=filename):
                document = self.make_document(filename)
                document.full_clean(exclude=['file_hash', 'file_size'])


class TestServeMedia(BaseTest):
    def setUp(self):
        super().setUp()
        self.media_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_root.cleanup)

        root = Path(self.media_root.name)
        (root / 'documents').mkdir()
        (root / 'documents' / 'notice.html').write_text('<script>alert(1)</script>')
        (root / 'documents' / 'notice.pdf').write_bytes(b'%PDF-1.4')
        (root / 'images').mkdir()
        (root / 'images' / 'photo.png').write_bytes(b'\x89PNG')

    def get(self, path):
        request = RequestFactory().get(settings.MEDIA_URL + path)
        return serve_media(request, path, document_root=self.media_root.name)

    def test_media_url_uses_serve_media(self):
        match = resolve(settings.MEDIA_URL + 'documents/notice.html')
        assert match.func is serve_media

    def test_html_is_downloaded_with_scripts_blocked(self):
        response = self.get('documents/notice.html')

        assert response.status_code == 200
        assert response['Content-Disposition'].startswith('attachment')
        assert 'notice.html' in response['Content-Disposition']
        assert response['Content-Security-Policy'] == "default-src 'none'"
        assert response['X-Content-Type-Options'] == 'nosniff'

    def test_pdf_opens_inline_with_scripts_blocked(self):
        response = self.get('documents/notice.pdf')

        assert response.status_code == 200
        assert not response['Content-Disposition'].startswith('attachment')
        assert response['Content-Security-Policy'] == "default-src 'none'"

    def test_images_open_inline(self):
        response = self.get('images/photo.png')

        assert response.status_code == 200
        assert not response.get('Content-Disposition', '').startswith('attachment')
        assert response['Content-Security-Policy'] == "default-src 'none'"
