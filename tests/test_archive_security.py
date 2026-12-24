from __future__ import annotations

import stat
import unittest
import zipfile

from scratch_mcp.security.archives import (
    ArchiveSecurityError,
    require_unique_member,
    validate_member_name,
    validate_output_member_names,
    validate_zip_infos,
)


class ArchiveNameTests(unittest.TestCase):
    def test_accepts_normal_scratch_asset_names(self) -> None:
        for name in ("project.json", "abc123.svg", "font/custom.ttf", "folder/sound.wav"):
            with self.subTest(name=name):
                self.assertTrue(validate_member_name(name))

    def test_rejects_absolute_and_traversal_paths(self) -> None:
        for name in ("/root/file", "C:/temp/file", "../outside", "a/../outside", "a//b"):
            with self.subTest(name=name), self.assertRaises(ArchiveSecurityError):
                validate_member_name(name)

    def test_rejects_backslash_and_dot_paths(self) -> None:
        for name in (r"..\outside", r"C:\temp\file", r"folder\file", ".", "a/./b"):
            with self.subTest(name=name), self.assertRaises(ArchiveSecurityError):
                validate_member_name(name)

    def test_rejects_case_colliding_and_duplicate_names(self) -> None:
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([zipfile.ZipInfo("asset.svg"), zipfile.ZipInfo("ASSET.SVG")])
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([zipfile.ZipInfo("asset.svg"), zipfile.ZipInfo("asset.svg")])

    def test_rejects_symlinks_and_special_files(self) -> None:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([info])

    def test_rejects_encrypted_and_unsupported_compression(self) -> None:
        encrypted = zipfile.ZipInfo("secret")
        encrypted.flag_bits |= 0x1
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([encrypted])
        unsupported = zipfile.ZipInfo("secret")
        unsupported.compress_type = 99
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([unsupported])

    def test_rejects_size_and_compression_ratio_limits(self) -> None:
        oversized = zipfile.ZipInfo("huge")
        oversized.file_size = 101
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([oversized], member_limit=100)
        bomb = zipfile.ZipInfo("bomb")
        bomb.file_size = 2 * 1024 * 1024
        bomb.compress_size = 1
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([bomb])

    def test_rejects_entry_limit(self) -> None:
        with self.assertRaises(ArchiveSecurityError):
            validate_zip_infos([zipfile.ZipInfo("a"), zipfile.ZipInfo("b")], entry_limit=1)

    def test_requires_unique_project_manifest(self) -> None:
        info = zipfile.ZipInfo("project.json")
        self.assertIs(require_unique_member([info], "project.json"), info)
        with self.assertRaises(ArchiveSecurityError):
            require_unique_member([], "project.json")
        with self.assertRaises(ArchiveSecurityError):
            require_unique_member([info, zipfile.ZipInfo("project.json")], "project.json")

    def test_validates_output_names_before_writing(self) -> None:
        validate_output_member_names(["project.json", "abc.svg", "font/a.ttf"])
        with self.assertRaises(ArchiveSecurityError):
            validate_output_member_names(["one.svg", "../bad.svg"])


if __name__ == "__main__":
    unittest.main()
