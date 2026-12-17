from config.settings.django import mssql_tls_params
from django.test import SimpleTestCase


class MssqlTlsParamsTest(SimpleTestCase):
    def test_default_keeps_current_behaviour(self):
        assert mssql_tls_params(True) == 'TrustServerCertificate=yes'

    def test_verification_can_be_turned_on(self):
        assert mssql_tls_params(False) == 'Encrypt=yes;TrustServerCertificate=no'

    def test_certificate_can_be_pinned(self):
        params = mssql_tls_params(False, '/certs/sql.pem', 'sql.internal')
        assert params == ('Encrypt=yes;TrustServerCertificate=no;'
                          'ServerCertificate=/certs/sql.pem;HostNameInCertificate=sql.internal')

    def test_values_with_delimiters_are_braced(self):
        params = mssql_tls_params(False, '/certs/a;b}.pem')
        assert params.endswith('ServerCertificate={/certs/a;b}}.pem}')
