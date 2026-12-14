"""Administrative installation and removal. Never covered by the group rule."""
import fcntl
import grp
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
HELPER = Path("/usr/local/libexec/pdanet-privileged")
MODULES = HELPER.parent / "pdanet"
POLICY = Path("/usr/share/polkit-1/actions/org.pdanet.cli.policy")
RULE = Path("/usr/share/polkit-1/rules.d/49-pdanet-cli.rules")
LEGACY = Path("/etc/polkit-1/localauthority/50-local.d/49-pdanet-cli.pkla")
DISPATCHER = Path("/etc/NetworkManager/dispatcher.d/90-pdanet")
TRUSTED = Path("/etc/pdanet-autoconnect")
USB_RULE = Path("/etc/udev/rules.d/90-pdanet-usb.rules")
UNITS = ("pdanet-usb-auto@.service", "pdanet-watch.timer", "pdanet-watch.service", "pdanet-auto@.service",
         "pdanet-redsocks.service", "pdanet-dnscrypt.service", "pdanet-usb-dnscrypt.service")
CONFIGS = ("nftables-pdanet.nft", "redsocks-pdanet.conf", "dnscrypt-proxy-pdanet.toml",
           "dnscrypt-proxy-pdanet-usb.toml")
FILES = {
    USB_RULE: PROJECT / "system/etc/udev/rules.d" / USB_RULE.name,
    DISPATCHER: PROJECT / "system/etc/NetworkManager/dispatcher.d/90-pdanet",
    **{Path("/etc") / name: PROJECT / "system/etc" / name for name in CONFIGS},
    **{Path("/etc/systemd/system") / name: PROJECT / "system/etc/systemd/system" / name
       for name in UNITS},
    **{MODULES / name: PROJECT / "libexec" / name
       for name in ("pdanet-common", "pdanet-network", "pdanet-usb-helper")},
    HELPER: PROJECT / "libexec" / HELPER.name,
    POLICY: PROJECT / "system/polkit" / POLICY.name,
}


def check_directory(directory):
    # Check from the filesystem root down. Never follow a symlink or change
    # ownership/permissions on a shared directory to make a check pass.
    for parent in reversed((directory, *directory.parents)):
        if not parent.exists():
            parent.mkdir(mode=0o755)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise SystemExit(f"Unsafe system directory: {parent}")


def install_file(source, target):
    check_directory(target.parent)
    if not source.is_file() or source.is_symlink():
        raise SystemExit(f"Invalid package file: {source}")
    # Publish a new inode atomically, never write through a previous link.
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".pdanet-")
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as inp:
            shutil.copyfileobj(inp, out)
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o755 if target in (HELPER, DISPATCHER) else 0o644)
        os.replace(temp, target)
    finally:
        Path(temp).unlink(missing_ok=True)


def grant_access(uid):
    if uid <= 0:
        raise SystemExit("Use --passwordless as the installing desktop user.")
    account = pwd.getpwuid(uid)
    user = account.pw_name
    try:
        grp.getgrnam("pdanet")
    except KeyError:
        subprocess.run(["groupadd", "--system", "pdanet"], check=True)
    group = grp.getgrnam("pdanet")
    if group.gr_gid not in os.getgrouplist(user, account.pw_gid):
        subprocess.run(["usermod", "-aG", "pdanet", "--", user], check=True)
    version = subprocess.check_output(["pkaction", "--version"], text=True).split()[-1]
    rule = LEGACY if version.startswith("0.105") else RULE
    install_file(PROJECT / "system/polkit" / rule.name, rule)


def migrate_runtime_modes():
    # Older versions inherited umask 002. Repair only known root:root entries
    # during administrative setup, without replacing a possibly locked inode.
    entries = {
        "/run/pdanet.lock": 0o664,
        "/run/pdanet-tproxy": 0o775,
        "/run/pdanet-tproxy/interface": 0o664,
        "/run/pdanet-usb-helper.log": 0o664,
    }
    for name, old_mode in entries.items():
        try:
            info = os.lstat(name)
        except FileNotFoundError:
            continue
        directory = old_mode == 0o775
        valid = stat.S_ISDIR(info.st_mode) if directory else (
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        if not valid or info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o002:
            raise SystemExit(f"Unsafe PdaNet state: {name}")
        if stat.S_IMODE(info.st_mode) == old_mode:
            os.chmod(name, old_mode & ~0o020, follow_symlinks=False)
        elif info.st_mode & 0o020:
            raise SystemExit(f"Unsafe PdaNet state: {name}")


def disconnect():
    # Run the installed helper before deleting anything it needs.
    if Path("/run/pdanet-tproxy").exists() or Path("/run/pdanet-usb").exists():
        if not HELPER.exists():
            raise SystemExit("Disconnect with the previous CLI before removing it.")
        check_directory(HELPER.parent)
        info = HELPER.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise SystemExit("Unsafe PdaNet helper.")
        subprocess.run([HELPER, "disconnect", "all"], check=True)


def remove():
    if Path("/run/pdanet-tproxy").exists() or Path("/run/pdanet-usb").exists():
        raise SystemExit("PdaNet is still active. Retry removal.")
    subprocess.run(["systemctl", "stop", "pdanet-usb-auto@*.service"], check=True)
    for unit in UNITS:
        if (Path("/etc/systemd/system") / unit).is_file() and "@" not in unit:
            subprocess.run(["systemctl", "disable", "--now", unit], check=True)
    for path in Path("/run").glob("pdanet-usb-connecting.*"):
        if path.suffix[1:].isdigit():
            path.unlink(missing_ok=True)
    for path in (RULE, LEGACY, TRUSTED, Path("/etc/pdanet-usb-autoconnect"),
                 Path("/run/pdanet-usb-disconnected"), *reversed(FILES), Path("/run/pdanet-usb-helper.log")):
        if path.parent.exists():
            check_directory(path.parent)
            path.unlink(missing_ok=True)
    if MODULES.is_dir() and not any(MODULES.iterdir()):
        MODULES.rmdir()
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["udevadm", "control", "--reload-rules"], check=True)


def main():
    if os.geteuid() != 0 or sys.argv[1:] not in (["install"], ["passwordless"], ["remove"]):
        raise SystemExit("Use install.sh or uninstall.sh.")
    uid = int(os.environ.get("PKEXEC_UID", "0"))
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LC_ALL="C")
    os.chdir("/")
    os.umask(0o022)
    check_directory(Path("/run"))
    migrate_runtime_modes()
    if sys.argv[1] == "remove":
        disconnect()
    fd = os.open("/run/pdanet.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another PdaNet operation is in progress.")
        if sys.argv[1] == "remove":
            remove()
            Path("/run/pdanet.lock").unlink()
            return
        if Path("/run/pdanet-usb").exists() and not Path("/run/pdanet-usb/adb-uid").exists():
            raise SystemExit("Disconnect USB with the previous CLI before upgrading.")
        for target, source in FILES.items():
            install_file(source, target)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["udevadm", "control", "--reload-rules"], check=True)
        if Path("/run/pdanet-tproxy/interface").exists() or Path("/run/pdanet-usb/adb-uid").exists():
            subprocess.run(["systemctl", "start", "pdanet-watch.timer"], check=True)
        if sys.argv[1] == "passwordless":
            grant_access(uid)


if __name__ == "__main__":
    main()
