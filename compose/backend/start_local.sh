#!/bin/bash
# The local version has --reload enabled for development.

set -o errexit
set -o pipefail
set -o nounset

echo 'migrating'
python manage.py migrate

echo 'collecting static files'
python manage.py collectstatic --noinput

echo 'migration done; creating superuser'
python manage.py createsuperuser \
    --noinput \
    --username $DJANGO_SUPERUSER_USERNAME \
    --email $DJANGO_SUPERUSER_EMAIL || true 2> /dev/null

echo 'creating superuser done; seeding admins and sample content'
python manage.py seed_data || echo 'seed_data failed; starting without sample data'

echo 'seeding done; starting service'
# python manage.py runserver 0.0.0.0:8000
#trap : TERM INT; sleep 9999999999d & wait
export DJANGO_SETTINGS_MODULE=config.settings
gunicorn -b 0.0.0.0 --reload config.wsgi \
    --log-file=- \
    --access-logfile=- \
    --error-logfile=-