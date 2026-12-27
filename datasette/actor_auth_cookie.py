import time

from itsdangerous import BadSignature

from datasette import hookimpl
from datasette.utils import baseconv


@hookimpl
def actor_from_request(datasette, request):
    if "ds_actor" not in request.cookies:
        return None
    try:
        decoded = datasette.unsign(request.cookies["ds_actor"], "actor")
        # If it has "e" and "a" keys process the "e" expiry
        if not isinstance(decoded, dict) or "a" not in decoded:
            return None
        if "e" in decoded and decoded["e"] is not None:
            expires_at = decoded["e"]
            if not isinstance(expires_at, str) or not expires_at:
                return None
            try:
                timestamp = int(baseconv.base62.decode(expires_at))
            except (ValueError, TypeError):
                return None
            if time.time() > timestamp:
                return None
        return decoded["a"]
    except BadSignature:
        return None
