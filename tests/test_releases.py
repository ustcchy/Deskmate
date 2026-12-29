"""No network, client, installer, or real window is started in these tests."""
import os
import plistlib
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import desktop
import releases
from store import DeskError, Store


class LocalReleases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.dist = self.home / "Applications/同桌"
        self.dist.mkdir(parents=True)
        install = patch.object(releases, "DIST", self.dist)
        install.start()
        self.addCleanup(install.stop)
        self.fingerprint = patch.object(releases, "_fingerprint", return_value=b"A"*64)
        self.fingerprint.start()
        self.addCleanup(self.fingerprint.stop)

    def add(self, version):
        releases.bundle(self.dist, version).mkdir()
        releases.register(self.dist, version)

    def test_numeric_order_no_downgrades_or_restart_loop(self):
        for version in ["2.10", "2.9.11", "2.1"]:
            self.add(version)
        releases.bundle(self.dist, "9.0").mkdir()  # an unregistered app
        self.assertEqual(releases.latest(self.dist), "2.10")
        self.assertEqual(releases.latest(self.dist, "2.9.11"), "2.10")
        self.assertIsNone(releases.latest(self.dist, "2.10.0"))
        self.assertIsNone(releases.latest(self.dist, "3.0"))

    def test_sources_and_copied_apps_do_not_choose_their_parent_as_update_root(self):
        checkout = self.home / "Documents/project"
        old = checkout / "dist"
        copied = releases.bundle(old, releases.VERSION)
        for folder, info in [(checkout / "src", checkout / "src"),
                             (copied / "Contents/Resources/app", copied / "Contents")]:
            folder.mkdir(parents=True)
            shutil.copy(releases.HERE / "releases.py", folder)
            shutil.copy(releases.INFO, info)
            with patch.dict(os.environ, HOME=str(self.home)):
                lib = runpy.run_path(str(folder / "releases.py"))
                self.assertEqual(lib["DIST"], self.dist)
        self.assertNotIn("NSDocumentsFolderUsageDescription", plistlib.loads(releases.INFO.read_bytes()))
        releases.bundle(old, "9999.0").mkdir()
        releases.register(old, "9999.0")
        self.add(releases.VERSION)
        self.assertIsNone(releases.latest(releases.DIST, releases.VERSION))
        with patch.object(releases, "latest") as lookup:
            self.assertEqual(releases.retire_older(copied, []), [])
            lookup.assert_not_called()
        self.assertTrue(releases.bundle(old, "9999.0").is_dir())

    def test_install_directory_is_created_only_for_builds(self):
        install = self.home / "empty/Applications/同桌"
        install.parent.parent.mkdir()
        with patch.object(releases, "DIST", install):
            with self.assertRaises(releases.ReleaseError):
                releases.latest(install)
            self.assertFalse(install.parent.exists())
            self.assertEqual(releases.build_target(), releases.bundle(install, releases.VERSION))
            self.assertEqual(install.stat().st_mode & 0o777, 0o700)

    def test_linked_installation_cannot_redirect_updates_to_documents(self):
        docs = self.home / "Documents"
        docs.mkdir()
        for name in ("Applications", "Applications/同桌", "Applications/同桌/.releases"):
            fake = self.home / ("linked-" + name.replace("/", "-"))
            path = fake / name
            path.parent.mkdir(parents=True)
            path.symlink_to(docs, target_is_directory=True)
            folder = releases.release_dir(fake)
            with self.subTest(name=name), patch.object(releases, "DIST", folder):
                with self.assertRaises(releases.ReleaseError):
                    releases.build_target()
                with self.assertRaises(releases.ReleaseError):
                    releases.latest(folder)
                self.assertFalse(list(docs.iterdir()))

    def test_new_app_name_and_legacy_receipts(self):
        self.assertEqual(releases.bundle(self.dist, '4.4.2').name, '同桌 4.4.2.app')
        self.assertEqual(releases.bundle(self.dist, '4.4.3').name, 'Trio 4.4.3.app')
        with patch.object(releases, 'DIST', self.home/'Applications/同桌试用'):
            self.assertEqual(releases.bundle(self.dist, '4.5').name, 'Trio 4.5.app')
        with patch.object(releases, 'DIST', self.home/'Applications/Trio'):
            self.assertEqual(releases.bundle(self.dist, '4.4.2').name, 'Trio 4.4.2.app')

    def test_reject_non_release_names(self):
        for item in ["v2.9", "2.2-beta", "2.03", "../2.3", "2.2\n", "2.3.1.2", "2.3/abc", None]:
            with self.subTest(item=item), self.assertRaises(releases.ReleaseError):
                releases.bundle(self.dist, item)

    def test_receipt_cannot_be_replaced_by_build(self):
        self.add("2.1")
        with self.assertRaises(FileExistsError):
            releases.register(self.dist, "2.1")

    def test_partial_or_mismatched_receipt_does_not_fall_back_to_older_release(self):
        self.add("2.1")
        self.add("2.2")
        for content in [b"", b"A"*50, b"B"*64]:
            (self.dist / ".releases/2.2").write_bytes(content)
            with self.assertRaises(releases.ReleaseError):
                releases.latest(self.dist)

    def test_symlinked_record_rejected(self):
        self.add("2.1")
        releases.bundle(self.dist, "2.2").mkdir()
        (self.dist / ".releases/2.2").symlink_to("2.1")
        with self.assertRaises(releases.ReleaseError):
            releases.latest(self.dist)

    def test_symlinked_app_rejected_and_no_scan_when_current_is_only_install(self):
        self.add(releases.VERSION)
        current = releases.bundle(self.dist, releases.VERSION)
        with patch.object(releases, "latest") as lookup:
            self.assertEqual(releases.retire_older(current, [current]), [])
            lookup.assert_not_called()
        (self.dist / ".releases/9999.0").write_bytes(b"A"*64)
        releases.bundle(self.dist, "9999.0").symlink_to(self.home / "Documents/hidden.app")
        with self.assertRaisesRegex(releases.ReleaseError, "链接"):
            releases.latest(self.dist)

    def test_retirement_only_after_verified_startup_and_never_running_or_modified(self):
        for version in ["1.1","1.2","2.0",releases.VERSION]:
            self.add(version)
        current = releases.bundle(self.dist,releases.VERSION)
        active = releases.bundle(self.dist,"2.0")
        unknown = releases.bundle(self.dist,"1.0")
        unknown.mkdir()
        (self.dist / ".releases/1.2").write_bytes(b"B"*64)
        other = self.home / "Documents/old copy.app"
        with patch.object(Path, "resolve", side_effect=AssertionError("outside path resolved")):
            self.assertEqual(releases.retire_older(current, [other]), [])
        self.assertEqual(releases.retire_older(current,[active,current]),["1.1"])
        for app in [active,current,unknown,releases.bundle(self.dist,"1.2")]:
            self.assertTrue(app.exists())
        self.add("9999.0")
        self.assertEqual(releases.retire_older(current,[]),[])
        self.assertTrue(active.exists())


class UpdateRequest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = Store(Path(tmp.name))
        self.room, _ = self.st.create("讨论 A")
        self.other, _ = self.st.create("讨论 B", profiles={
            who:dict(model=who, effort="low") for who in ("codex","gemini")})
        self.request = dict(room=self.room, drafts=False)

    def test_current_build_no_change_and_no_arbitrary_paths(self):
        with patch.object(releases, "latest", return_value=None) as check:
            self.assertIsNone(desktop.prepare_update(self.st, dict(self.request, path="../other.app")))
            check.assert_called_once_with(releases.DIST, releases.VERSION)
        self.assertFalse(self.st.take_focus())

    def test_resume_original_room_once_even_if_another_is_newer(self):
        with patch.object(releases, "latest", return_value="2.2"):
            self.assertEqual(desktop.prepare_update(self.st, self.request), "2.2")
        self.assertEqual(Store(self.st.root).take_focus(), self.room)
        self.assertFalse(self.st.take_focus())

    def test_drafts_and_archived_private_work_block_restart(self):
        with patch.object(releases, "latest", return_value="2.2"):
            with self.assertRaisesRegex(DeskError, "草稿"):
                desktop.prepare_update(self.st, dict(self.request, drafts=True))
            self.st.aside(self.other,"codex","私聊")
            self.st.control(self.other,"archive",True)
            with self.assertRaisesRegex(DeskError, "排队"):
                desktop.prepare_update(self.st, self.request)
            job = self.st.claim("codex")
            with self.assertRaisesRegex(DeskError, "生成"):
                desktop.prepare_update(self.st, self.request)
            self.assertFalse(self.st.take_focus())
            self.st.finish(job,"回答","摘要")
            self.assertEqual(desktop.prepare_update(self.st, self.request), "2.2")

    def test_bad_signature_keeps_window_open(self):
        with patch.object(releases, "latest", side_effect=subprocess.CalledProcessError(1,"codesign")):
            with self.assertRaisesRegex(DeskError, "完整性"):
                desktop.prepare_update(self.st, self.request)
        self.assertFalse(self.st.take_focus())

    def test_denied_directory_access_explained_before_restart(self):
        with patch.object(releases, "latest", side_effect=PermissionError()):
            with self.assertRaisesRegex(DeskError, "访问权限"):
                desktop.prepare_update(self.st, self.request)
        self.assertFalse(self.st.take_focus())

    def test_rechecks_after_exit_and_reopens_previous_if_launch_fails(self):
        with patch.object(releases,"CURRENT",Path("old.app")), \
                patch.object(releases.os,"getppid",side_effect=[2,1]), \
                patch.object(releases,"verified",return_value=Path("new.app")) as verify, \
                patch.object(releases,"launch",side_effect=[OSError(),None]) as launch:
            releases.relaunch(2, "9999.0")
            verify.assert_called_once_with(releases.DIST,"9999.0")
            self.assertEqual([c.args[0] for c in launch.call_args_list],[Path("new.app"), Path("old.app")])


class BundleIdentity(unittest.TestCase):
    def test_reject_wrong_identifier_version_and_links_before_launch(self):
        with tempfile.TemporaryDirectory() as root:
            app = releases.bundle(Path(root), "2.1")
            binary = app / "Contents/MacOS/Tongzhuo"
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            info = app / "Contents/Info.plist"
            for identifier,version in [("other","2.1"), (releases.IDENTIFIER,"2.2")]:
                info.write_bytes(plistlib.dumps(dict(CFBundleIdentifier=identifier,
                    CFBundleShortVersionString=version, CFBundleExecutable="Tongzhuo", CFBundlePackageType="APPL")))
                with self.assertRaisesRegex(releases.ReleaseError, "标识"):
                    releases.register(Path(root),"2.1")
            (app / "link").symlink_to(binary)
            with self.assertRaisesRegex(releases.ReleaseError,"链接"):
                releases.register(Path(root),"2.1")


if __name__ == "__main__":
    unittest.main()
