import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tower" / "access.sh"
DIGEST = "sha256:" + "a" * 64

FAKE = r"""
source "$1" || exit 99
CONFIG_FILE="$2/repository"
DIRECT_FILE="$2/direct"
DASHBOARD_FILE="$2/dashboard-listen"
LOCK_FILE="$2/lock"
tower_lock() { return "${LOCK_FAIL:-0}"; }
tower_pause() { :; }
direct_options() {
    if [[ ${DISK_MODE:-} == approved ]]; then
        printf '%s\n' /dev/disk/by-id/ata-test DISK-1
    else
        return 1
    fi
}
tower_docker() {
    printf '%s\n' "$*" >> "$TRACE"
    case "$1 $2" in
        'version --format') echo 28.0 ;;
        'container inspect')
            case "${@: -1}" in
                unraid-smart-managed)
                    if [[ -n ${COLLISION:-} ]]; then echo unrelated
                    elif [[ -n ${CURRENT:-} ]]; then echo "$CURRENT v1"
                    else return 1; fi ;;
                *) return 1 ;;
            esac ;;
        'inspect --format') echo "${HEALTH:-healthy}" ;;
        'image inspect')
            case "$4" in
                *direct-reader*) echo "${IMAGE_MODE:-v1}" ;;
                *web-ui*) echo "${WEB_MODE:-v1}" ;;
                *) echo 0 ;;
            esac ;;
        'volume inspect') echo "${VOLUME_SHAPE:-local null v1}" ;;
        *) if [[ $1 == create ]]; then printf '%064d\n' 1; fi ;;
    esac
}
main
"""


class TowerAccessTest(unittest.TestCase):
    def run_access(self, command, repository="ghcr.io/example/unraid-smart", dashboard=None, **overrides):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            trace = path / "trace"
            if repository is not None:
                (path / "repository").write_text(repository + "\n")
            if "DISK_MODE" in overrides:
                (path / "direct").touch()
            if dashboard is not None:
                (path / "dashboard-listen").write_text(dashboard + "\n")
            env = dict(os.environ, SSH_ORIGINAL_COMMAND=command, TRACE=str(trace), **overrides)
            result = subprocess.run(
                ["bash", "-c", FAKE, "test", str(SCRIPT), directory],
                capture_output=True, text=True, env=env, timeout=5,
            )
            return result, trace.read_text().splitlines() if trace.exists() else []

    def test_only_exact_commands_are_accepted(self):
        for command in ("", "id", "docker ps", "sftp", "smart short /dev/sda",
                        "status plex", "logs homeassistant", "status; id", "status\nlogs",
                        "deploy latest", "deploy " + DIGEST + " --privileged"):
            with self.subTest(command=command):
                result, calls = self.run_access(command)
                self.assertEqual(result.returncode, 64, result.stderr)
                self.assertEqual(calls, [])

    def test_check_is_read_only_without_registry_configuration(self):
        result, calls = self.run_access("check", repository=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ["version --format {{.Server.Version}}"])

    def test_rejects_missing_or_invalid_registry_configuration(self):
        for repository in (None, "ghcr.io/example/app:latest", "ghcr.io/example/app\nextra"):
            result, calls = self.run_access("deploy " + DIGEST, repository)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(calls, [])

    def test_deploy_limits_image_reference_and_container_resources(self):
        result, calls = self.run_access("deploy " + DIGEST)
        self.assertEqual(result.returncode, 0, result.stderr)
        image = "ghcr.io/example/unraid-smart@" + DIGEST
        self.assertIn("pull " + image, calls)
        run = next(call for call in calls if call.startswith("create ")).split()
        self.assertEqual(run[-1], image)
        for option in ("--network=none", "--cap-drop=ALL", "--read-only",
                       "--user=10001:10001", "--security-opt=no-new-privileges",
                       "--name=unraid-smart-managed"):
            self.assertIn(option, run)
        self.assertFalse(any("docker.sock" in part or "/mnt/" in part or
                             "/dev/" in part or "--privileged" in part for part in run))

    def test_lock_failure_leaves_docker_untouched(self):
        result, calls = self.run_access("deploy " + DIGEST, LOCK_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])

    def test_dashboard_publishes_only_the_explicit_private_address(self):
        result, calls = self.run_access("deploy " + DIGEST, dashboard="192.168.1.19", DISK_MODE="approved")
        self.assertEqual(result.returncode, 0, result.stderr)
        run = next(call for call in calls if call.startswith("create ")).split()
        self.assertIn("--network=bridge", run)
        self.assertIn("--publish=192.168.1.19:8780:8080", run)
        self.assertIn("--env=SMART_WEB_HOST=192.168.1.19:8780", run)
        self.assertIn("--label=net.unraid.docker.webui=http://192.168.1.19:8780/", run)
        self.assertIn("--device=/dev/disk/by-id/ata-test:/dev/smart-disk:r", run)
        for invalid in ("0.0.0.0", "127.0.0.1", "8.8.8.8", "192.168.1.300", "192.168.1.019", "192.168.1.19\nextra"):
            result, calls = self.run_access("deploy " + DIGEST, dashboard=invalid)
            self.assertEqual(result.returncode, 64, result.stderr)
            self.assertEqual(calls, [])

    def test_dashboard_policy_does_not_replace_container_with_old_image(self):
        result, calls = self.run_access("deploy " + DIGEST, dashboard="192.168.1.19", WEB_MODE="old", CURRENT="b" * 64)
        self.assertEqual(result.returncode, 64, result.stderr)
        self.assertFalse(any(call.startswith(("create ", "stop ")) for call in calls))

    def test_failed_first_deployment_removes_only_the_new_container(self):
        result, calls = self.run_access("deploy " + DIGEST, HEALTH="unhealthy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rm -f " + "1".zfill(64), calls)

    def test_existing_unowned_container_blocks_deployment(self):
        result, calls = self.run_access("deploy " + DIGEST, COLLISION="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(all(call.startswith("container inspect ") for call in calls))

    def test_existing_unowned_volume_blocks_deployment(self):
        result, calls = self.run_access("deploy " + DIGEST, VOLUME_SHAPE="local null other")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call.startswith("create ") for call in calls))

    def test_unhealthy_candidate_restores_previous_container_by_id(self):
        current = "b" * 64
        result, calls = self.run_access("deploy " + DIGEST, HEALTH="unhealthy", CURRENT=current)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rename " + current + " unraid-smart-managed-previous", calls)
        self.assertIn("rename " + current + " unraid-smart-managed", calls)
        self.assertEqual(calls[-1], "start " + current)

    def test_direct_mode_exposes_only_approved_disk_read_only(self):
        result, calls = self.run_access("deploy " + DIGEST, DISK_MODE="approved")
        self.assertEqual(result.returncode, 0, result.stderr)
        run = next(call for call in calls if call.startswith("create ")).split()
        self.assertEqual([arg for arg in run if arg.startswith("--device=")],
                         ["--device=/dev/disk/by-id/ata-test:/dev/smart-disk:r"])
        self.assertIn("--cap-add=SYS_RAWIO", run)
        self.assertIn("--env=SMART_DIRECT_SERIAL=DISK-1", run)
        self.assertNotIn("--privileged", run)

    def test_direct_mode_refuses_unapproved_disk_and_old_image(self):
        for options in ({"DISK_MODE": "mismatch"}, {"DISK_MODE": "approved", "IMAGE_MODE": "old"}):
            with self.subTest(options=options):
                result, calls = self.run_access("deploy " + DIGEST, CURRENT="b" * 64, **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(call.startswith(("create ", "stop ")) for call in calls))

    def test_dashboard_only_executes_fixed_get_against_managed_container(self):
        current = "b" * 64
        for request, route in (("dashboard-page", "/ "), ("dashboard-history WD-a", "/api/history WD-a")):
            result, calls = self.run_access(request, CURRENT=current)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls[-1], "exec -i --user 10001:10001 " + current + " python - " + route)
        result, calls = self.run_access("dashboard-history WD-a; id", CURRENT=current)
        self.assertEqual(result.returncode, 64)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
