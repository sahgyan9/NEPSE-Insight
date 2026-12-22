"""Which web pages may talk to the local servers (portfolio_db.py, nepse_server.py).

Only pages served from this computer. Any other website open in the browser would
otherwise be able to read or change your portfolio through localhost.
Requests without an Origin header (the app's own dev proxy reads, scripts) pass.
"""

import re

_LOCAL = re.compile(r"^https?://(([\w-]+\.)*localhost|127\.0\.0\.1|\[::1\])(:\d+)?$")


def is_foreign_origin(origin):
    return bool(origin) and not _LOCAL.match(origin)
