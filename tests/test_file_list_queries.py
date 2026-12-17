"""Issue #47: file lists must not run one query per row (conventional mode)."""
import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from coordination.merkle import merkle_root
from files.models import FileVersion, Share, StoredFile


class FileListQueryCountTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.alice = users.objects.create_user("alice")
        self.bob = users.objects.create_user("bob")
        self.charlie = users.objects.create_user("charlie")
        self.counter = 0

    def make_file(self, owner, sizes=(100, 2500)):
        """A file with one version per size; the last size is the current one."""
        self.counter += 1
        f = StoredFile.objects.create(name=f"doc{self.counter}.pdf", owner=owner,
                                      coordinator="conventional", latest_version=len(sizes))
        for number, size in enumerate(sizes, start=1):
            FileVersion.objects.create(file=f, number=number, size=size + self.counter, chunk_size=65536,
                                       chunk_count=1, merkle_root=merkle_root([]), manifest_hash="0" * 64,
                                       author=owner)
        # A fixed age keeps "updated N days ago" stable between renders.
        StoredFile.objects.filter(pk=f.pk).update(updated_at=timezone.now() - timedelta(days=3))
        return f

    def share(self, f, user, permission="read"):
        Share.objects.create(file=f, user=user, permission=permission, granted_by=f.owner)

    def count_queries(self, user, url_name):
        self.client.force_login(user)
        self.client.get(reverse(url_name))  # warm-up: first visit creates the profile/config rows
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(reverse(url_name)).status_code, 200)
        return len(ctx)

    def assert_constant_queries(self, user, url_name, add_file):
        add_file()
        one = self.count_queries(user, url_name)
        for _ in range(19):
            add_file()
        self.client.force_login(user)
        with self.assertNumQueries(one):
            self.client.get(reverse(url_name))

    def test_my_files_query_count_does_not_grow_with_files(self):
        self.assert_constant_queries(self.alice, "files", lambda: self.make_file(self.alice))

    def test_shared_with_me_query_count_does_not_grow_with_files(self):
        owners = [self.alice, self.charlie]
        self.assert_constant_queries(
            self.bob, "shared", lambda: self.share(self.make_file(owners[self.counter % 2]), self.bob))

    def test_dashboard_query_count_does_not_grow_with_files(self):
        self.assert_constant_queries(self.alice, "dashboard", lambda: self.make_file(self.alice))

    def table_html(self, user, url_name):
        self.client.force_login(user)
        html = self.client.get(reverse(url_name)).content.decode()
        return re.search(r"<table.*?</table>", html, re.S).group(0)

    def test_rendered_tables_match_plain_unoptimised_objects(self):
        """Bulk-loaded rows must render exactly like files fetched one by one."""
        for _ in range(3):
            self.make_file(self.alice)
        self.make_file(self.alice, sizes=())  # no version yet: size shows 0 bytes
        for owner in (self.alice, self.charlie):
            self.share(self.make_file(owner), self.bob, "write")

        def plain_owned(_coord, user):
            return list(StoredFile.objects.filter(owner=user, deleted=False))

        def plain_shared(_coord, user):
            return [(StoredFile.objects.get(pk=s.file_id), s.permission) for s in Share.objects.filter(user=user)]

        pages = [(self.alice, "files"), (self.alice, "dashboard"), (self.bob, "shared")]
        optimised = [self.table_html(u, name) for u, name in pages]
        with patch("coordination.conventional.ConventionalCoordinator.owned_files", plain_owned), \
                patch("coordination.conventional.ConventionalCoordinator.shared_files", plain_shared):
            plain = [self.table_html(u, name) for u, name in pages]
        for (_, name), fast, slow in zip(pages, optimised, plain):
            with self.subTest(page=name):
                self.assertEqual(fast, slow)
        self.assertIn("2.4\xa0KB", optimised[0])  # current (v2) size, not v1
        self.assertIn("<td>charlie</td>", optimised[2])

    def test_size_property_still_works_without_bulk_loading(self):
        f = self.make_file(self.alice, sizes=(10, 20))
        self.assertEqual(StoredFile.objects.get(pk=f.pk).size, 20 + self.counter)
        self.assertEqual(self.make_file(self.alice, sizes=()).size, 0)
