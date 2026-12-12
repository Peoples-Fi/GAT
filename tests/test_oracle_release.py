from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_oracle_release_script_uses_pr_merge_without_touching_old_worktree():
    script = (ROOT / "ops" / "deploy_oracle_release.sh").read_text(
        encoding="utf-8"
    )

    assert '[[ "$SOURCE_ROOT" == "/opt/gat/app" ]]' in script
    assert 'fetch --no-tags origin pull/2/merge' in script
    assert 'git -C "$SOURCE_ROOT" archive "$MERGE_SHA"' in script
    assert 'cp -- "$SOURCE_ROOT/.env" "$TMP/.env"' in script
    assert 'chmod 600 "$TMP/.env"' in script
    assert 'DEST="$RELEASES/$RELEASE_ID"' in script
    assert 'bash "$DEST/ops/oracle_paper_smoke.sh"' in script
    assert 'git checkout' not in script
    assert 'systemctl' not in script
    assert 'rm -rf -- "$SOURCE_ROOT"' not in script


def test_oracle_release_systemd_template_is_release_scoped():
    unit = (ROOT / "ops" / "gat-paper-release@.service").read_text(
        encoding="utf-8"
    )

    assert "WorkingDirectory=/opt/gat/releases/%i" in unit
    assert "ExecStart=/opt/gat/releases/%i/.venv/bin/python -m ops.paper_service" in unit
    assert "GAT_PAPER_SERVICE_LOG_FILE=/var/log/gat/paper-%i.log" in unit
    assert "ReadWritePaths=/opt/gat/releases/%i/data /var/log/gat" in unit
