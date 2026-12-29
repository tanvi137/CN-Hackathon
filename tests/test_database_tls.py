import ssl

import pytest

from app.database_tls import database_connect_args


def test_tls_is_opt_in_for_local_databases():
    assert database_connect_args("sqlite:///local.db", False) == {}


def test_mysql_tls_verifies_certificates_and_hostnames():
    context = database_connect_args("mysql+pymysql://user:pass@db.example/app", True)["ssl"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_tls_rejects_unsupported_drivers():
    with pytest.raises(ValueError, match="mysql\\+pymysql"):
        database_connect_args("sqlite:///local.db", True)
