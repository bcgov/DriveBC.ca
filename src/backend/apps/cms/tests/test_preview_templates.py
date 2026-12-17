from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase

PAYLOAD = '<img src=x onerror=alert(1)>'


class PreviewTemplateEscapingTest(SimpleTestCase):
    '''
    Wagtail's preview panel renders these templates on the admin origin, so
    editor-entered text must be escaped.
    '''
    def render(self, template):
        page = SimpleNamespace(
            title=PAYLOAD,
            created_at=PAYLOAD,
            modified_at=PAYLOAD,
            description=PAYLOAD,
        )
        return render_to_string(template, {'page': page})

    def test_fields_are_escaped(self):
        for template in ('cms/advisory.html', 'cms/bulletin.html'):
            with self.subTest(template=template):
                html = self.render(template)
                assert PAYLOAD not in html
                assert html.count('&lt;img src=x onerror=alert(1)&gt;') >= 3
