"""Automated tests for multi-distro riced-linux bootstrap and helper scripts."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
COMMON_SH = REPO_ROOT / "scripts" / "lib" / "common.sh"
BOOTSTRAP_SH = REPO_ROOT / "bootstrap.sh"
BAZZITE_STAGE_05 = REPO_ROOT / "profiles" / "bazzite" / "scripts" / "05-dev-ecosystem.sh"
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    """Remove ANSI color and cursor escape sequences from command output."""
    return ANSI_ESCAPE_RE.sub("", text)


def run_bootstrap(*args: str) -> subprocess.CompletedProcess[str]:
    """Execute bootstrap.sh with the given CLI arguments in non-interactive mode."""
    return subprocess.run(
        ["bash", str(BOOTSTRAP_SH), *args],
        cwd=REPO_ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )


def detect_profile_with_os_release(os_release_body: str) -> subprocess.CompletedProcess[str]:
    """Run detect_distro_profile from common.sh against a temporary os-release file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        os_release_path = Path(tmpdir) / "os-release"
        os_release_path.write_text(os_release_body, encoding="utf-8")

        env = os.environ.copy()
        env["RICED_OS_RELEASE"] = str(os_release_path)

        return subprocess.run(
            ["bash", "-c", 'source "$1" && detect_distro_profile', "_", str(COMMON_SH)],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )


class TestBootstrapSuite(unittest.TestCase):
    """Test suite covering syntax, distro detection, dry-runs, and guarded failures."""

    def test_bash_syntax_all_scripts(self) -> None:
        """All shell scripts across root, scripts, profiles, and plasma pass bash -n."""
        script_groups = [
            ("bootstrap.sh", [BOOTSTRAP_SH]),
            ("scripts/*.sh", sorted((REPO_ROOT / "scripts").glob("*.sh"))),
            ("scripts/lib/*.sh", sorted((REPO_ROOT / "scripts" / "lib").glob("*.sh"))),
            (
                "profiles/bazzite/scripts/*.sh",
                sorted((REPO_ROOT / "profiles" / "bazzite" / "scripts").glob("*.sh")),
            ),
            ("plasma/*.sh", sorted((REPO_ROOT / "plasma").glob("*.sh"))),
        ]

        for group_name, scripts in script_groups:
            self.assertTrue(scripts, f"Expected at least one script in {group_name}")
            for script in scripts:
                with self.subTest(script=str(script.relative_to(REPO_ROOT))):
                    result = subprocess.run(
                        ["bash", "-n", str(script)],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(
                        result.returncode,
                        0,
                        f"bash -n failed for {script}: {result.stderr}",
                    )

    def test_detect_distro_profile_bazzite(self) -> None:
        """Mock os-release with ID=bazzite resolves to the bazzite profile."""
        result = detect_profile_with_os_release('ID=bazzite\nNAME="Bazzite"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "bazzite")

    def test_detect_distro_profile_kubuntu(self) -> None:
        """Mock os-release with ID=ubuntu resolves to the kubuntu profile."""
        result = detect_profile_with_os_release('ID=ubuntu\nNAME="Ubuntu"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "kubuntu")

    def test_detect_distro_profile_unknown_guarded(self) -> None:
        """Mock os-release with an unsupported distro ID=arch resolves to unknown."""
        result = detect_profile_with_os_release('ID=arch\nNAME="Arch Linux"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "unknown")

    def test_bootstrap_dry_run_kubuntu(self) -> None:
        """Kubuntu dry-run succeeds and emits stages 00 through 04."""
        result = run_bootstrap("--profile", "kubuntu", "--dry-run")
        output = strip_ansi(result.stdout + result.stderr)

        self.assertEqual(result.returncode, 0, f"Kubuntu dry-run failed:\n{output}")
        for stage in ("00", "01", "02", "03", "04"):
            self.assertRegex(
                output,
                rf"\[{stage}/",
                f"Expected stage {stage} marker in kubuntu dry-run output:\n{output}",
            )

    def test_bootstrap_dry_run_bazzite(self) -> None:
        """Bazzite dry-run succeeds with zero sudo prompt and stages 01 through 05."""
        result = run_bootstrap("--profile", "bazzite", "--dry-run")
        output = strip_ansi(result.stdout + result.stderr)

        self.assertEqual(result.returncode, 0, f"Bazzite dry-run failed:\n{output}")
        self.assertNotIn("Authenticating with sudo", output)
        self.assertNotIn("sudo -v", output)
        self.assertNotIn("password for", output.lower())

        for stage in ("01", "02", "03", "04", "05"):
            self.assertRegex(
                output,
                rf"\[{stage}/",
                f"Expected stage {stage} marker in bazzite dry-run output:\n{output}",
            )

    def test_bootstrap_rejects_invalid_profile(self) -> None:
        """Unsupported profile 'windows' exits non-zero with an error message."""
        result = run_bootstrap("--profile", "windows", "--dry-run")
        output = strip_ansi(result.stdout + result.stderr)

        self.assertNotEqual(result.returncode, 0, "Expected non-zero exit for invalid profile")
        self.assertTrue(output.strip(), "Expected an error message for invalid profile")
        self.assertRegex(
            output.lower(),
            r"(windows|profile|unsupported|invalid|unknown)",
        )

    def test_bootstrap_rejects_invalid_stage(self) -> None:
        """Out-of-range stage '99' on bazzite exits non-zero with an error message."""
        result = run_bootstrap("--profile", "bazzite", "--stage", "99", "--dry-run")
        output = strip_ansi(result.stdout + result.stderr)

        self.assertNotEqual(result.returncode, 0, "Expected non-zero exit for invalid stage")
        self.assertTrue(output.strip(), "Expected an error message for invalid stage")

    def test_bazzite_stage_05_recommends_release_installer(self) -> None:
        """Stage 05 dry-run recommends GitHub Release installer rather than uv tool install."""
        syntax = subprocess.run(
            ["bash", "-n", str(BAZZITE_STAGE_05)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        expected_agentkit_cmd = (
            "curl -fsSL https://raw.githubusercontent.com/Cooper-Wallace/agentkit/main/install.sh"
            " | bash && agentkit apply"
        )
        expected_repokit_cmd = (
            "curl -fsSL https://raw.githubusercontent.com/Cooper-Wallace/repokit/main/install.sh"
            " | bash"
        )

        for with_local_repo in (False, True):
            with self.subTest(with_local_repo=with_local_repo), tempfile.TemporaryDirectory() as tmpdir:
                if with_local_repo:
                    (Path(tmpdir) / "Projects" / "agentkit").mkdir(parents=True)
                    (Path(tmpdir) / "Projects" / "repokit").mkdir(parents=True)

                env = os.environ.copy()
                env["HOME"] = tmpdir
                env["PATH"] = "/usr/bin:/bin"

                result = subprocess.run(
                    ["bash", str(BAZZITE_STAGE_05), "--dry-run"],
                    cwd=REPO_ROOT,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                output = strip_ansi(result.stdout + result.stderr)

                self.assertEqual(result.returncode, 0, f"Stage 05 dry-run failed:\n{output}")
                self.assertNotIn("uv tool install", output)
                self.assertIn(expected_agentkit_cmd, output)
                self.assertIn(expected_repokit_cmd, output)
                if with_local_repo:
                    self.assertIn("--from-source", output)


if __name__ == "__main__":
    unittest.main()
