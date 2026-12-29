"""Optional verified TLS for MySQL connections, including migrations."""
import ssl

from sqlalchemy.engine import make_url


def database_connect_args(url: str, verify_tls: bool) -> dict:
    if not verify_tls:
        return {}
    if make_url(url).drivername != "mysql+pymysql":
        raise ValueError("DB_TLS_VERIFY requires the mysql+pymysql driver.")
    return {"ssl": ssl.create_default_context()}
