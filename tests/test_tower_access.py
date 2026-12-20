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
LOCK_FILE="$2/lock"
tower_lock() { return "${LOCK_FAIL:-0}"; }
tower_pause() { :; }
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
        'image inspect') echo 0 ;;
        'volume inspect') echo "${VOLUME_SHAPE:-local null v1}" ;;
        *) if [[ $1 == create ]]; then printf '%064d\n' 1; fi ;;
    esac
}
main
"""


class TowerAccessTest(unittest.TestCase):
    def run_access(self, command, repository="ghcr.io/example/unraid-smart", **overrides):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            trace = path / "trace"
            if repository is not None:
                (path / "repository").write_text(repository + "\n")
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


if __name__ == "__main__":
    unittest.main()
