"""Run extracted installer functions against temporary files and mocked devices."""
import argparse
import os
from pathlib import Path
import re
import select
import shlex
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
PARSER = argparse.ArgumentParser()
PARSER.add_argument("--shell", choices=("bash", "ash"), default="bash")
ARGS = PARSER.parse_args()
SHELL = ["bash"] if ARGS.shell == "bash" else ["busybox", "ash"]


def function(name, filename="trans.sh"):
    source = (ROOT / filename).read_text(encoding="utf-8")
    match = re.search(r"^" + re.escape(name) + r"\(\) [({]\n.*?^[})]$", source, re.M | re.S)
    if not match:
        raise AssertionError("Function not found: " + name)
    return match.group()


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def run_shell(self, code, success=True):
        env = os.environ.copy()
        env["TEST_DIR"] = str(self.directory)
        result = subprocess.run(SHELL + ["-c", "set -e\n" + code], env=env,
                                text=True, capture_output=True, timeout=15)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_download_failure_is_not_successful_raw_write(self):
        raw = function("dd_raw_with_extract")
        self.assertIn('>"/dev/$xda"', raw)
        raw = raw.replace('>"/dev/$xda"', '>"$TEST_DIR/disk"')
        raw = raw.replace("/tmp/dd_stderr", "$TEST_DIR/dd_stderr")
        code = "\n".join((function("pipe_extract"), raw, """
info() { :; }
apk() { :; }
install_image_decoder() { :; }
error_and_exit() { echo "$*" >&2; exit 1; }
wget() { printf partial; return 4; }
img_type_warp=
img=mock
xda=unused
dd_raw_with_extract
echo unexpected-success
"""))
        result = self.run_shell(code, success=False)
        self.assertNotIn("unexpected-success", result.stdout)

    def test_decoder_failure_stops_write(self):
        raw = function("dd_raw_with_extract").replace('>"/dev/$xda"', '>"$TEST_DIR/disk"')
        raw = raw.replace("/tmp/dd_stderr", "$TEST_DIR/dd_stderr")
        self.run_shell("\n".join((function("pipe_extract"), raw, """
info() { :; }
apk() { :; }
install_image_decoder() { :; }
error_and_exit() { exit 1; }
wget() { printf corrupt; }
gzip() { cat >/dev/null; return 1; }
img_type_warp=gzip
dd_raw_with_extract
""")), success=False)

    def test_pack_failure_keeps_original_initrd(self):
        target = self.directory / "initrd"
        target.write_text("original-initrd")
        self.run_shell(function("rebuild_initrd", "reinstall.sh") + "\n" + """
cpio() { cat >/dev/null; printf broken-archive; return 2; }
error_and_exit() { exit 1; }
cd "$TEST_DIR"
rebuild_initrd "$TEST_DIR/initrd"
""", success=False)
        self.assertEqual(target.read_text(), "original-initrd")

    def disk_selector(self, duplicate):
        (self.directory / "cmdline").write_text("extra_main_disk=1234abcd\n")
        selector = function("get_xda", "get-xda.sh").replace("/proc/cmdline", '"$TEST_DIR/cmdline"')
        return selector + "\n" + """
get_all_disks() { printf 'vda\nvdb\n'; }
fdisk() {
    case "$2" in
        /dev/vda) printf 'Disk identifier: 0x1234abcd\n' ;;
        /dev/vdb) printf 'Disk identifier: 0x%s\n' "SECOND_ID" ;;
    esac
}
get_xda
""".replace("SECOND_ID", "1234abcd" if duplicate else "fedcba98")

    def test_duplicate_disk_ids_are_rejected(self):
        result = self.run_shell(self.disk_selector(True), success=False)
        self.assertIn("XDA_NOT_UNIQUE", result.stdout)

    def test_unique_disk_id_is_selected(self):
        result = self.run_shell(self.disk_selector(False))
        self.assertEqual(result.stdout.strip(), "vda")

    def identity_code(self):
        return "\n".join((function("get_disk_identity"), function("find_xda"), """
get_all_disks() { echo vda; }
is_have_cmd() { return 0; }
error_and_exit() { echo "$*" >&2; exit 1; }
get_config() { command cat "$TEST_DIR/$1"; }
set_config() { printf '%s' "$2" >"$TEST_DIR/$1"; }
sfdisk() { echo "0x$mock_table_id"; }
readlink() { echo /sys/devices/mock/block/vda; }
cat() {
    case "$1" in
        /proc/sys/kernel/random/boot_id) echo "$mock_boot_id" ;;
        /sys/block/vda/size) echo 20971520 ;;
        /sys/*) return 1 ;;
        *) command cat "$@" ;;
    esac
}
main_disk=1234abcd
mock_table_id=1234abcd
mock_boot_id=boot-one
find_xda
mock_table_id=87654321
find_xda
[ "$xda" = vda ]
echo repartitioned-ok
"""))

    def test_serialless_disk_can_retry_after_repartitioning(self):
        self.run_shell(self.identity_code())

    def test_serialless_identity_does_not_cross_boots(self):
        result = self.run_shell(self.identity_code() + "\nmock_boot_id=boot-two\nfind_xda\n", success=False)
        self.assertIn("repartitioned-ok", result.stdout)

    def test_browser_failure_remains_failure_in_conditional(self):
        root = self.directory / "browser"
        (root / "work").mkdir(parents=True)
        (root / ".ready").touch()
        (root / "work/download_file").write_text("stale file")
        browser = function("download_via_browser").replace("/os/alpine_for_browser", shlex.quote(str(root)))
        self.run_shell(browser + "\n" + """
create_swap_if_ram_less_than() { :; }
retry() { return 1; }
is_anubis() { return 1; }
if download_via_browser mock "$TEST_DIR/output"; then exit 99; fi
[ ! -e "$TEST_DIR/output" ]
""")

    def test_windows_dependency_failure_happens_before_wipe(self):
        self.run_shell(function("create_part") + "\n" + """
info() { :; }
apk() { case "$*" in *ntfs-3g-progs*) return 1 ;; esac; }
is_efi() { return 0; }
wipefs() { touch "$TEST_DIR/wiped"; }
distro=windows
create_part
""", success=False)
        self.assertFalse((self.directory / "wiped").exists())

    @unittest.skipIf(ARGS.shell == "ash", "The entrypoint runs under Bash")
    def test_help_runs_before_installation_checks(self):
        result = subprocess.run(["bash", str(ROOT / "reinstall.sh"), "--help"],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)

    def test_reset_skips_network_initialization(self):
        source = (ROOT / "reinstall.sh").read_text()
        start = source.index('mkdir_clear "$tmp"\ninit_basearch\n')
        end = source.index("\n# 安装必备组件", start)
        self.run_shell("""
mkdir_clear() { :; }
init_basearch() { :; }
init_bootloader_facts() { :; }
init_confhome() { exit 99; }
reset_and_exit() { exit 0; }
distro=reset
""" + source[start:end])

    @unittest.skipIf(ARGS.shell == "ash", "The entrypoint runs under Bash")
    def test_full_commit_does_not_need_api(self):
        code = function("init_confhome", "reinstall.sh") + "\n" + """
confhome=https://raw.githubusercontent.com/test/reinstall/main
commit=0123456789abcdef0123456789abcdef01234567
is_in_china() { return 1; }
info() { :; }
init_confhome
[ "$confhome" = "https://raw.githubusercontent.com/test/reinstall/$commit" ]
"""
        self.run_shell(code)

    def test_log_cursor_filters_secrets_and_downloads_long_lines(self):
        (self.directory / "log").write_text("one\npassword=hidden\n" + "x" * 20000 + "\n")
        (self.directory / "session").write_text("session-one")
        stream = (ROOT / "log-stream.sh").read_text()
        stream = stream.replace("log_file=/reinstall.log", 'log_file="$TEST_DIR/log"')
        stream = stream.replace("/tmp/reinstall-log-session", '"$TEST_DIR/session"')
        script = self.directory / "stream.sh"
        script.write_text(stream)
        result = self.run_shell("export PATH_INFO=/view QUERY_STRING='download=1&session=session-one&cursor=1'\n" +
                                "set -- /view\n" + stream)
        self.assertNotIn("line\t1\t", result.stdout)
        self.assertNotIn("hidden", result.stdout)
        self.assertIn("cursor\t2", result.stdout)
        self.assertIn("x" * 20000, result.stdout)
        self.assertTrue(result.stdout.endswith("end\n"))

    def test_live_log_waits_for_complete_lines(self):
        log = self.directory / "log"
        log.write_text("one\npart")
        (self.directory / "session").write_text("session-one")
        stream = (ROOT / "log-stream.sh").read_text()
        stream = stream.replace("log_file=/reinstall.log", 'log_file="$TEST_DIR/log"')
        stream = stream.replace("/tmp/reinstall-log-session", '"$TEST_DIR/session"')
        env = os.environ.copy()
        env.update(TEST_DIR=str(self.directory), PATH_INFO="/view",
                   QUERY_STRING="session=session-one&cursor=0001")
        process = subprocess.Popen(SHELL + ["-c", "set -- /view\n" + stream], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        try:
            ready, _, _ = select.select([process.stdout], [], [], 3)
            self.assertTrue(ready, "No session handshake")
            output = os.read(process.stdout.fileno(), 65536)
            time.sleep(0.2)
            ready, _, _ = select.select([process.stdout], [], [], 0)
            if ready:
                output += os.read(process.stdout.fileno(), 65536)
            self.assertNotIn(b"line\t2", output)
            with log.open("a") as file:
                file.write("ial\n")
            deadline = time.monotonic() + 4
            while b"line\t2\tpartial\n" not in output and time.monotonic() < deadline:
                ready, _, _ = select.select([process.stdout], [], [], 0.2)
                if ready:
                    output += os.read(process.stdout.fileno(), 65536)
            self.assertIn(b"line\t2\tpartial\n", output)
        finally:
            os.killpg(process.pid, signal.SIGTERM)
            process.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main(argv=[__file__], verbosity=2)
