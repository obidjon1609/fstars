"""Railway start command: python -I -S /app/database/volume_launch.py.

Only prepare the mounted SQLite directory before running the app as fstars.
No application imports, Telegram access or database writes as root.
"""
import os
from pathlib import Path
import stat
import sys
import tempfile


def prepare(directory, uid, gid):
    # Never recurse, traverse links or change unrelated files on the volume.
    folder = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        for name in ("bot.db", "bot.db-wal", "bot.db-shm", "bot.db-journal"):
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            except FileNotFoundError:
                continue
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise RuntimeError("Unexpected SQLite file type or link")
                os.fchown(fd, uid, gid)
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        os.fchown(folder, uid, gid)
        os.fchmod(folder, 0o700)
    finally:
        os.close(folder)


def launch():
    import pwd
    root = Path("/data")
    if (os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") != str(root)
            or not os.environ.get("RAILWAY_VOLUME_ID")
            or os.environ.get("DB_PATH") != str(root / "bot.db")
            or os.environ.get("FSTARS_PROTECT_DB") != "1"):
        raise RuntimeError("Expected guarded Railway SQLite volume at /data")
    user = pwd.getpwnam("fstars")
    if not user.pw_uid or not user.pw_gid:
        raise RuntimeError("Expected a non-root fstars account")
    if os.geteuid() == 0:
        prepare(root, user.pw_uid, user.pw_gid)
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    if os.geteuid() != user.pw_uid or os.getegid() != user.pw_gid:
        raise RuntimeError("Unexpected service account")
    os.umask(0o077)
    os.environ["HOME"] = user.pw_dir
    os.chdir("/app")
    with tempfile.TemporaryFile(dir=root) as probe:
        probe.write(b"ok")
        probe.flush()
    print("FStars: non-root volume write check passed", flush=True)
    os.execv(sys.executable, [sys.executable, "/app/main.py"])


if __name__ == "__main__":
    launch()
