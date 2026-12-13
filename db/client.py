import threading

from supabase import create_client, Client
from config.settings import SUPABASE_URL, SUPABASE_KEY

# One client per thread. The sync client's HTTP connection is not safe to use from several
# threads at once: on_ready's burst of guild upserts failed with
# "httpx.ReadError: [Errno 11] Resource temporarily unavailable". Pool threads are reused,
# so this makes at most one client per worker thread.
_local = threading.local()


def get_client() -> Client:
    client = getattr(_local, "client", None)
    if client is None:
        client = _local.client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return client
