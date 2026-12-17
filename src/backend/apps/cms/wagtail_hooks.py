import logging
import os
from urllib.parse import urlencode

from apps.cms.models import EmergencyAlert
from apps.cms.preview import make_preview_token
from apps.cms.tasks import send_advisory_notifications
from django.contrib.auth.models import Permission
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from wagtail import hooks
from wagtail.admin.action_menu import ActionMenuItem
from wagtail.admin.rich_text.editors.draftail.features import ControlFeature
from wagtail.admin.ui.components import Component
from wagtail_modeladmin.options import ModelAdmin, modeladmin_register

from .models import (
    Advisory,
    Bulletin,
    EmergencyAlertDetail,
    SubPage,
    get_or_create_advisory_index,
    get_or_create_bulletin_index,
)
from .views import access_requested, publish_minor_update

logger = logging.getLogger(__name__)


@hooks.register("after_publish_page")
def post_edit_hook(request, page):
    from django.utils import timezone

    if page.specific_class == Advisory:
        try:
            # never notified before = new advisory
            is_new = not Advisory.objects.filter(pk=page.pk, last_notified_at__isnull=False).exists()
            Advisory.objects.filter(pk=page.pk).update(last_notified_at=timezone.now())
            send_advisory_notifications(page.id, is_new)
        except Exception:
            logger.error(request, 'There was a problem sending an advisory notification')

    elif page.specific_class == Bulletin:
        try:
            Bulletin.objects.filter(pk=page.pk).update(last_notified_at=timezone.now())
        except Exception:
            logger.error(request, 'There was a problem updating bulletin notification timestamp')


@hooks.register("insert_global_admin_css")
def insert_global_admin_css():
    return format_html(
        '<link rel="stylesheet" type="text/css" href="{}">',
        static("wagtail_admin.css"),
    )


@hooks.register('register_permissions')
def register_advisory_permissions():
    app = 'cms'
    model = 'advisory'

    return Permission.objects.filter(content_type__app_label=app, codename__in=[
        f"view_{model}", f"add_{model}", f"change_{model}", f"delete_{model}"
    ])


@hooks.register('register_permissions')
def register_bulletin_permissions():
    app = 'cms'
    model = 'bulletin'

    return Permission.objects.filter(content_type__app_label=app, codename__in=[
        f"view_{model}", f"add_{model}", f"change_{model}", f"delete_{model}"
    ])


class BaseCMSAdmin(ModelAdmin):
    menu_order = 200  # will put in 3rd place (000 being 1st, 100 2nd)
    add_to_settings_menu = False  # or True to add your model to the Settings sub-menu
    exclude_from_explorer = (
        False  # or True to exclude pages of this type from Wagtail's explorer view
    )
    add_to_admin_menu = True  # or False to exclude your model from the menu
    list_display = ("title",)
    list_filter = ("title",)
    search_fields = ("title",)


class AdvisoryAdmin(BaseCMSAdmin):
    model = Advisory
    menu_icon = "warning"


class BulletinAdmin(BaseCMSAdmin):
    model = Bulletin
    menu_icon = "thumbtack"


class EmergencyAlertAdmin(BaseCMSAdmin):
    model = EmergencyAlert
    menu_icon = "thumbtack-crossed"


# Now you just need to register your customised ModelAdmin class with Wagtail
modeladmin_register(AdvisoryAdmin)
modeladmin_register(BulletinAdmin)
modeladmin_register(EmergencyAlertAdmin)


@hooks.register('register_rich_text_features')
def register_readinglevel_feature(features):
    feature_name = 'readinglevel'
    features.default_features.append(feature_name)

    features.register_editor_plugin(
        'draftail',
        feature_name,
        ControlFeature({'type': feature_name}, js=['readinglevel.js']),
    )


@hooks.register('construct_main_menu')
def hide_explorer_menu_items_without_right_groups(request, menu_items):
    '''
    For a user who is not in the required groups, empty the menu.

    Currently the groups are Editors (i.e., authors) and Moderators (i.e.,
    approvers).  A user who is merely in the IdirUser group should see nothing
    at all in the admin interface, but model_admin entries still show up.
    '''

    if not request.user.groups.filter(name__in=['Moderators', 'Editors']):
        menu_items[:] = []


class RequestAccessPanel(Component):
    order = 50
    template_name = 'wagtailadmin/request_access.html'


@hooks.register('construct_homepage_panels')
def add_access_request_panel(request, panels):
    if not request.user.groups.filter(name__in=['Moderators', 'Editors']):
        panels.append(RequestAccessPanel())


@hooks.register('after_publish_page')
def update_parent_page(request, page):
    ''' When saving a subpage, create a new revision for the parent page '''
    if page.specific_class == SubPage:
        page.get_parent().specific.save_revision().publish()


class CopyPreviewURLMenuItem(ActionMenuItem):
    label = "Copy Preview URL"
    name = "copy-preview-url"
    icon_name = "link"

    def is_shown(self, context):
        # Show the button if editing an existing page
        page = None
        if isinstance(context, dict):
            inner = context.get("context", context)
            page = inner.get("page") if isinstance(inner, dict) else None
        return page is not None

    def render_html(self, parent_context):
        context = parent_context.get("context", parent_context)
        page = context["page"].specific

        if not page:
            return ""

        base_url = os.environ.get("FRONTEND_BASE_URL")
        if isinstance(page, Advisory):
            path = f"advisories/{page.slug}"
        elif isinstance(page, Bulletin):
            path = f"bulletins/{page.slug}"
        elif isinstance(page, EmergencyAlertDetail):
            path = f"emergency-alert-detail/{page.slug}"
        else:
            return ""

        query = urlencode({'preview': 'true', 'preview_token': make_preview_token(page)})
        preview_url = f"{base_url}{path}?{query}"

        # Match Wagtail's built-in action menu structure
        return format_html(
            """
            <li class="action-menu__item">
                <button
                    type="button"
                    class="action button"
                    style="width: 100%; text-align: left;"
                    onclick="navigator.clipboard.writeText('{}').then(() => {{
                        const msg = document.createElement('div');
                        msg.textContent = 'Copied preview URL!';
                        msg.style.position = 'fixed';
                        msg.style.bottom = '20px';
                        msg.style.right = '20px';
                        msg.style.background = '#333';
                        msg.style.color = '#fff';
                        msg.style.padding = '8px 12px';
                        msg.style.borderRadius = '4px';
                        msg.style.zIndex = 9999;
                        document.body.appendChild(msg);
                        setTimeout(() => msg.remove(), 1500);
                    }}); return false;"
                >
                    <svg class="icon icon-link icon" aria-hidden="true"><use href="#icon-link"></use></svg>
                    Copy Preview URL
                </button>
            </li>
            """,
            preview_url,
        )


class PublishMinorUpdateMenuItem(ActionMenuItem):
    label = "Publish minor update"
    name = "publish-minor-update"
    icon_name = "upload"
    order = 15

    def is_shown(self, context):
        if not super().is_shown(context):
            return False

        page = None
        inner = None
        if isinstance(context, dict):
            inner = context.get("context", context)
            page = inner.get("page") if isinstance(inner, dict) else None

        if page is None:
            return False

        specific = page.specific
        if not isinstance(specific, (Advisory, Bulletin)):
            return False

        # Only for users who could publish the page anyway
        if not self.get_user_page_permissions_tester(inner).can_publish():
            return False

        # After notify, or legacy pages published before last_notified_at existed
        return (specific.last_notified_at or specific.last_published_at) is not None

    def render_html(self, parent_context):
        context = parent_context.get("context", parent_context)
        page = context.get("page")

        if not page:
            return ""

        url = reverse("cms-publish-minor-update", args=[page.pk])

        if isinstance(page.specific, Advisory):
            redirect_url = "/drivebc-cms/cms/advisory/"
        elif isinstance(page.specific, Bulletin):
            redirect_url = "/drivebc-cms/cms/bulletin/"
        else:
            redirect_url = "/drivebc-cms/"

        return format_html(
            """
            <li class="action-menu__item">
                <button
                    type="button"
                    class="action button"
                    style="width: 100%; text-align: left;"
                    onclick="fetch('{}', {{
                        method: 'POST',
                        headers: {{'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}},
                    }}).then((response) => {{
                        if (response.ok) {{
                            window.location.href = '{}';
                        }} else {{
                            alert('The minor update was not published. Reload the page and try again.');
                        }}
                    }}); return false;"
                >
                    <svg class="icon icon-upload icon" aria-hidden="true"><use href="#icon-upload"></use></svg>
                    Publish minor update
                </button>
            </li>
            """,
            url,
            redirect_url,
        )


@hooks.register("register_page_action_menu_item")
def register_copy_preview_button():
    """
    Registers the custom button to appear in the page editor action bar.
    """
    return CopyPreviewURLMenuItem(order=100)


@hooks.register("insert_global_admin_js")
def add_custom_emergency_alert_js():
    return mark_safe(  # nosec B308
        """
    <script>
        document.addEventListener('DOMContentLoaded', function() {
            var path = window.location.pathname;
            if (path.includes('/drivebc-cms/') &&  !path.includes('/advisory/') && !path.includes('/bulletin/')) {
                fetch('/api/cms/emergency-alert/')
                        .then(function(response) {
                            return response.json();
                        })
                        .then(function(data) {
                            if (data && data.length > 0) {
                                var errorLi = document.querySelector('li.error');
                                if (errorLi) {
                                    errorLi.innerHTML =
                                        '<svg class="icon icon-warning messages-icon" aria-hidden="true">' +
                                        '<use href="#icon-warning"></use>' +
                                        '</svg>' +
                                        'You are able to only create one emergency alert at a time. ' +
                                        'Please edit the existing one to update your emergency alert.';
                                }
                            }
                        })
                        .catch(function(error) {
                            console.error('Error checking Emergency Alert:', error);
                        });
            }
        });
    </script>
    """)


@hooks.register("before_create_page")
def ensure_advisory_parent(request, parent_page, page_class, **kwargs):
    if page_class != Advisory:
        return

    index = get_or_create_advisory_index()
    if index is None:
        return

    if parent_page.pk == index.pk:
        return

    return redirect(f"/drivebc-cms/pages/add/cms/advisory/{index.pk}/")


@hooks.register("before_create_page")
def ensure_bulletin_parent(request, parent_page, page_class, **kwargs):
    if page_class != Bulletin:
        return

    index = get_or_create_bulletin_index()
    if index is None:
        return

    if parent_page.pk == index.pk:
        return

    return redirect(f"/drivebc-cms/pages/add/cms/bulletin/{index.pk}/")


@hooks.register("after_create_page")
def move_new_advisory_to_top(request, page):
    if page.specific_class == Advisory:
        parent = page.get_parent()
        page.move(parent, pos="first-child")


@hooks.register("register_page_action_menu_item")
def register_publish_minor_update():
    return PublishMinorUpdateMenuItem(order=25)


@hooks.register("construct_page_action_menu")
def customize_page_action_menu(menu_items, request, context):
    for item in menu_items:
        if item.name == "action-publish":
            item.label = "Publish with notifications"


@hooks.register('register_admin_urls')
def add_access_requested_url():
    return [
        path('access-requested', access_requested, name='cms-access-requested'),
        path('publish-minor-update/<int:page_id>/', publish_minor_update, name='cms-publish-minor-update'),
    ]
