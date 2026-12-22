"""Published SSH defaults must use explicit deployment credentials."""
import importlib
from pucaibot.services.puc_version import ssh_scan

def test_ssh_defaults_have_no_embedded_password_and_use_environment(monkeypatch):
    with monkeypatch.context() as env:
        env.delenv("PUC_VERSION_SSH_PASSWORD",raising=False)
        env.delenv("PUC_VERSION_SSH_USER",raising=False)
        importlib.reload(ssh_scan)
        assert ssh_scan.LAB_SSH["password"]==""
        env.setenv("PUC_VERSION_SSH_USER","synthetic-user")
        env.setenv("PUC_VERSION_SSH_PASSWORD","synthetic-test-only")
        importlib.reload(ssh_scan)
        assert ssh_scan.LAB_SSH["username"]=="synthetic-user"
        assert ssh_scan.LAB_SSH["password"]=="synthetic-test-only"
    importlib.reload(ssh_scan)
