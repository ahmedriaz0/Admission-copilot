"""The limit must hold when many requests arrive at the same moment (separate threads, separate database connections)."""
import threading
import time

from django.db import OperationalError, connection
from django.test import TransactionTestCase, override_settings

from accounts.models import RateLimitBucket
from api.ratelimit import RateLimited, hit


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS={"cnic_ip": (5, 600)})
class ConcurrentRateLimitTests(TransactionTestCase):
    def burst(self, who, n=40):
        results, barrier = [], threading.Barrier(n)

        def worker():
            try:
                barrier.wait()
                for _ in range(2000):  # SQLite can say "table is locked" under contention; the request is simply retried
                    try:
                        hit("cnic_ip", who)
                        results.append("ok")
                        return
                    except RateLimited:
                        results.append("limited")
                        return
                    except OperationalError:
                        time.sleep(0.005)
                results.append("gave up")
            except Exception as e:  # any other failure must show in the result, not silently end the thread
                results.append(f"error: {e!r}")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(n)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return results

    def test_exactly_the_limit_gets_through_a_simultaneous_burst(self):
        r = self.burst("10.9.9.9")
        self.assertEqual((r.count("ok"), r.count("limited"), r.count("gave up")), (5, 35, 0), r)
        self.assertEqual(RateLimitBucket.objects.get().count, 5)

    def test_separate_clients_do_not_share_a_limit(self):
        for ip in ("10.8.0.1", "10.8.0.2"):
            r = self.burst(ip, 10)
            self.assertEqual((r.count("ok"), r.count("limited"), len(r)), (5, 5, 10), r)
