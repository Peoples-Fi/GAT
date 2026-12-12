from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_oracle_artifact_installer_is_git_independent_and_preserves_old_installation():
    script = (ROOT / "ops" / "install_oracle_release_artifact.sh").read_text(
        encoding="utf-8"
    )

    required = (
        'SOURCE_ROOT="/opt/gat/app"',
        'RELEASES="/opt/gat/releases"',
        '[[ "$(id -un)" == "ubuntu" ]]',
        '[[ "$(stat -c \'%a\' "$SOURCE_ROOT/.env")" == "600" ]]',
        'python3.12 - "$ARCHIVE"',
        'tar --no-same-owner -xzf "$ARCHIVE" -C "$TMP"',
        'chmod 600 "$TMP/.env"',
        '[[ "$(uname -m)" == "aarch64" ]]',
        'bash "$DEST/ops/oracle_paper_smoke.sh"',
    )

    for value in required:
        assert value in script

    assert "git fetch" not in script
    assert "git checkout" not in script
    assert 'rm -rf -- "$SOURCE_ROOT"' not in script


def test_oracle_artifact_installer_rejects_unsafe_tar_members():
    script = (ROOT / "ops" / "install_oracle_release_artifact.sh").read_text(
        encoding="utf-8"
    )

    assert 'PurePosixPath' in script
    assert '".." in path.parts' in script
    assert 'member.issym()' not in script  # only regular files and directories are accepted
    assert 'member.isfile() or member.isdir()' in script
    assert '300 * 1024 * 1024' in script
    assert 'required.issubset(seen)' in script
