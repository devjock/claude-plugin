#!/usr/bin/env python3
"""Download and install the DevJock Worker App for this computer.

The installers are attached to a release of this plugin's repository whose tag starts with "worker-app-v".
Nothing is installed until the download's SHA-256 matches the release's SHA256SUMS.txt.

  install.py check     say which installer fits this computer; download nothing
  install.py install   download it, verify it, install it
  install.py status    say whether the app is installed here
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = "devjock/claude-plugin"
TAG_PREFIX = "worker-app-v"
SUMS = "SHA256SUMS.txt"
APP = "DevJock Worker App"
AGENT = "devjock-worker-app-setup"


class SetupError(Exception):
    """A plain sentence the user can act on."""


def pick_asset(system, machine, names):
    """The installer among `names` that fits this computer, or None. Mac and Linux tell ARM from Intel/AMD by the
    "-arm64" before the extension; Windows has one 64-bit installer."""
    arm = machine.lower() in ("arm64", "aarch64")
    def with_ext(ext):
        return [n for n in names if n.lower().endswith(ext)]
    if system == "Darwin":
        fit = [n for n in with_ext(".dmg") if ("-arm64." in n.lower()) == arm]
    elif system == "Windows":
        fit = [] if arm else with_ext(".exe")
    elif system == "Linux":
        fit = [n for n in with_ext(".appimage") if ("-arm64." in n.lower()) == arm]
    else:
        fit = []
    return sorted(fit)[0] if fit else None


def parse_sums(text):
    """SHA256SUMS.txt ("<hex>  <file name>" a line) as {file name: hex}. GitHub stores a space in an asset's name
    as a dot, so both spellings are keyed."""
    out = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64 and all(c in "0123456789abcdefABCDEF" for c in parts[0]):
            name = parts[1].lstrip("*").strip()
            out[name] = parts[0].lower()
            out[name.replace(" ", ".")] = parts[0].lower()
    return out


def newest_release(releases):
    """The newest published release whose tag is a Worker App tag, or None."""
    ours = [r for r in releases if str(r.get("tag_name", "")).startswith(TAG_PREFIX) and not r.get("draft")]
    return max(ours, key=lambda r: r.get("published_at") or "") if ours else None


def fetch(url, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": accept})
    return urllib.request.urlopen(req, timeout=60)


def find():
    """(release tag, installer name, installer url, expected sha256) for this computer."""
    try:
        with fetch("https://api.github.com/repos/%s/releases?per_page=30" % REPO) as r:
            releases = json.load(r)
    except Exception as e:
        raise SetupError("Could not read the list of releases from GitHub (%s). Check the internet connection and try again." % e)
    rel = newest_release(releases)
    if not rel:
        raise SetupError("No DevJock Worker App release has been published yet.")
    assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
    name = pick_asset(platform.system(), platform.machine(), list(assets))
    if not name:
        raise SetupError("Release %s has no installer for this computer (%s, %s)." % (rel["tag_name"], platform.system(), platform.machine()))
    if SUMS not in assets:
        raise SetupError("Release %s has no %s, so the download cannot be verified. Nothing was installed." % (rel["tag_name"], SUMS))
    with fetch(assets[SUMS], "application/octet-stream") as r:
        sums = parse_sums(r.read().decode("utf-8", "replace"))
    if name not in sums:
        raise SetupError("%s does not list %s, so the download cannot be verified. Nothing was installed." % (SUMS, name))
    return rel["tag_name"], name, assets[name], sums[name]


def download(url, name, want):
    folder = tempfile.mkdtemp(prefix="devjock-worker-app-")
    path = os.path.join(folder, name)
    digest = hashlib.sha256()
    with fetch(url, "application/octet-stream") as r, open(path, "wb") as f:
        for block in iter(lambda: r.read(1 << 20), b""):
            digest.update(block)
            f.write(block)
    if digest.hexdigest() != want:
        os.remove(path)
        raise SetupError("The download does not match its published checksum. It was deleted and nothing was installed.")
    return path


def mac_target():
    system = "/Applications"
    return system if os.access(system, os.W_OK) else os.path.join(os.path.expanduser("~"), "Applications")


def installed_at():
    system = platform.system()
    if system == "Darwin":
        places = [os.path.join(d, APP + ".app") for d in ("/Applications", os.path.join(os.path.expanduser("~"), "Applications"))]
    elif system == "Windows":
        local = os.environ.get("LOCALAPPDATA", "")
        places = [os.path.join(local, "Programs", APP, APP + ".exe"), os.path.join(os.environ.get("ProgramFiles", ""), APP, APP + ".exe")]
    else:
        places = [os.path.join(linux_dir(), "DevJock-Worker-App.AppImage")]
    return next((p for p in places if p and os.path.exists(p)), None)


def linux_dir():
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "devjock-worker-app")


def install_mac(dmg):
    if subprocess.run(["pgrep", "-x", APP], capture_output=True).returncode == 0:
        raise SetupError("The DevJock Worker App is open. Quit it (its sessions keep running), then run the install again.")
    mount = tempfile.mkdtemp(prefix="devjock-worker-app-dmg-")
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, dmg], check=True, capture_output=True)
    try:
        source = os.path.join(mount, APP + ".app")
        if not os.path.isdir(source):
            raise SetupError("The disk image does not hold %s.app. Nothing was installed." % APP)
        target_dir = mac_target()
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, APP + ".app")
        if os.path.exists(target):  # the copy being replaced goes to the Trash, not away for good
            shutil.move(target, os.path.join(os.path.expanduser("~"), ".Trash", "%s %s.app" % (APP, time.strftime("%Y-%m-%d %H.%M.%S"))))
        subprocess.run(["ditto", source, target], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", mount, "-quiet"], capture_output=True)
    return target


def install_windows(exe):
    os.startfile(exe)  # the installer's own window takes it from here
    return None


def install_linux(appimage):
    os.makedirs(linux_dir(), exist_ok=True)
    target = os.path.join(linux_dir(), "DevJock-Worker-App.AppImage")
    shutil.copyfile(appimage, target)
    os.chmod(target, 0o755)
    return target


def main(argv):
    what = argv[1] if len(argv) > 1 else "check"
    if what == "status":
        at = installed_at()
        print("Installed: %s" % at if at else "Not installed on this computer.")
        return 0
    if what not in ("check", "install"):
        print(__doc__)
        return 2
    tag, name, url, want = find()
    if what == "check":
        print("Release %s has an installer for this computer: %s" % (tag, name))
        return 0
    print("Downloading %s from release %s ..." % (name, tag))
    path = download(url, name, want)
    print("Verified against the published checksum.")
    system = platform.system()
    if system == "Darwin":
        print("Installed: %s" % install_mac(path))
    elif system == "Windows":
        install_windows(path)
        print("The installer is open. Follow its window to finish.")
    else:
        print("Installed: %s" % install_linux(path))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SetupError as e:
        print(str(e))
        sys.exit(1)
