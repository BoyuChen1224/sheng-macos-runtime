"""Build selected public sheng userland components on a GitHub macOS runner."""
from pathlib import Path
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback

HERE = Path(__file__).resolve().parent
PINS = {
    "UniXNU/UniXNU-sheng": "d08f67e108e3a123ad42b42c308fbc417da20951",
    "UniXNU/UniXNU": "114d5fa7cfd0a8108a5c40e95dea0fd6c6aa1197",
    "UniXNU/Ath12kWifi": "247804bdb864f8ac7c7f3f105ed00954ebaae171",
    "UniXNU/QcaBluetooth": "2e10ce0cb3282d24ba511dc3ac11b9d108ec2073",
    "UniXNU/NativeTouchID": "efd6177d0dc3057c9be8e8e601cdad8f61c10648",
}
PAGE = 16384
TARGET = "arm64e-apple-macos27.0"


def need(value, error):
    if not value:
        raise RuntimeError(error)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(*args, cwd=None):
    subprocess.run([str(arg) for arg in args], check=True, cwd=cwd, timeout=420)


def read(*args):
    return subprocess.check_output([str(arg) for arg in args], text=True, timeout=60).strip()


def checkout(url, revision, dest, patterns=()):
    need(re.fullmatch(r"[0-9a-f]{40}", revision), "unpinned repository")
    dest.mkdir(parents=True, exist_ok=True)
    need(not any(dest.iterdir()), f"checkout directory already populated {dest.name}")

    def git(*args):
        run("git", "-C", dest, *args)

    git("init", "-q")
    git("remote", "add", "origin", url)
    if patterns:
        git("sparse-checkout", "init", "--no-cone")
        git("sparse-checkout", "set", "--no-cone", *patterns)
    git("-c", "protocol.version=2", "fetch", "-q", "--no-tags", "--depth=1",
        *(["--filter=blob:none"] if patterns else []), "origin", revision)
    git("checkout", "-q", "--detach", "FETCH_HEAD")
    need(read("git", "-C", dest, "rev-parse", "HEAD") == revision, f"{dest.name} revision mismatch")
    print("Pinned", url, revision, flush=True)


def project(name, dest, paths=()):
    checkout(f"https://github.com/UniXNU/{name}.git", PINS["UniXNU/" + name], dest, paths)


def wifi_sources(module):
    lock = json.loads((module / "tools/source-lock.json").read_bytes())
    need(lock["schema"] == 1, "unexpected Wi-Fi source schema")
    mirrors = {"linux": "gregkh/linux", "freebsd": "freebsd/freebsd-src"}
    for key, repo in mirrors.items():
        spec = lock[key]
        checkout("https://github.com/" + repo + ".git", spec["commit"],
                 module / "deps" / key, spec["paths"])
    # The project verifies both Git trees, serializes the source IDs,
    # and checks the release archive before it can be built.
    run(sys.executable, module / "tools/fetch-sources.py")
    run(sys.executable, module / "tools/fetch-sources.py", "--check")


def verify(binary, code, arch):
    need(read("lipo", "-archs", binary) == arch, "CPU subtype mismatch")
    run("codesign", "--verify", "--strict", "--verbose=2", code)
    proc = subprocess.run(["codesign", "--display", "--verbose=4", str(code)],
                          capture_output=True, text=True, timeout=30, check=True)
    text = proc.stdout + proc.stderr
    match = re.search(r"^CDHash=([0-9a-f]{40})$", text, re.M)
    need(match and re.search(r"^Page size=16384$", text, re.M), "missing CDHash or wrong code page size")
    need("Signature=adhoc" in text or "flags=0x2(adhoc)" in text, "expected an ad hoc signature")
    return {"arch": arch, "binary_bytes": binary.stat().st_size, "sha256": sha(binary),
            "cdhash": match[1], "signature": "adhoc", "strict_verified": True, "page_bytes": PAGE}


def main():
    need(sys.platform == "darwin", "macOS required")
    need(os.environ.get("GITHUB_REPOSITORY") and not os.environ.get("UNIXNU_WIFI_JOIN"), "unexpected environment")
    need(os.environ.get("UNIXNU_PAGE_SIZE") == str(PAGE), "wrong page size")
    work = Path(tempfile.mkdtemp(prefix="sheng-", dir=os.environ["RUNNER_TEMP"]))
    dist = HERE / "dist"
    dist.mkdir(exist_ok=False)
    board, core = work / "device", work / "core"
    drivers = board / "drivers"
    blue = drivers / "QcaBluetooth"
    wifi = drivers / "Ath12kWifi"
    bio = drivers / "NativeTouchID"
    reports = {}
    report = dict(source_pins=PINS, target="macos27", page_bytes=PAGE, hardware_verified=False,
                  xcode=read("xcodebuild", "-version"), sdk=read("xcrun", "--sdk", "macosx", "--show-sdk-version"),
                  build_commit=os.environ["GITHUB_SHA"], run_id=os.environ["GITHUB_RUN_ID"],
                  run_attempt=os.environ["GITHUB_RUN_ATTEMPT"], components=reports)
    project("UniXNU-sheng", board, ("/scripts/", "/hal/", "/package/", "/firmware/wcn7850/manifest.json", "/LICENSE"))
    project("UniXNU", core, ("/scripts/power-bridge/", "/LICENSE"))

    def save(name, out, binary_path, code_path, arch, selection, licenses):
        binary = out / binary_path
        info = verify(binary, out / code_path, arch)
        members = {}
        for s in selection:
            item = out / s
            need(item.exists() and not item.is_symlink(), f"missing {s}")
            for f in sorted(item.rglob("*")) if item.is_dir() else [item]:
                need(not f.is_symlink() and f.resolve().is_relative_to(out.resolve()), "unexpected archive link")
                if f.is_file():
                    key = f.relative_to(out).as_posix()
                    need(f.suffix not in (".tlv", ".img", ".bin", ".dbr", ".mbn", ".key", ".p12") and
                         f.name not in ("join.txt", ".env"), "non-redistributable build input")
                    members[key] = f
        need(binary_path in members, "missing product")
        for i, path in enumerate(licenses):
            need(path.is_file(), "missing upstream notice")
            members["notices/" + str(i) + "-" + path.name] = path
        info.update(binary=binary_path, code=code_path, files={key: sha(f) for key, f in members.items()})
        temp = work / (name + ".tar.gz")
        with tarfile.open(temp, "w:gz") as output:
            for key, path in members.items():
                output.add(path, arcname=name + "/" + key, recursive=False)
        info.update(archive=temp.name, archive_sha256=sha(temp), status="verified")
        shutil.copyfile(temp, dist / temp.name)
        reports[name] = info
        print("Verified", name, arch, info["binary_bytes"], "bytes", flush=True)

    def audio(out):
        run(sys.executable, board / "scripts/build-sheng-audio-hal.py", out, TARGET)
        bundle = "ShengAudio.driver"
        save("audio", out, bundle + "/Contents/MacOS/ShengAudio", bundle, "arm64e",
             [bundle], [board / "LICENSE"])

    def power(out):
        run(sys.executable, core / "scripts/power-bridge/build.py", out, "macos27", "--pagesize", PAGE)
        binary = "bin/unixnu-power-bridge"
        save("power", out, binary, binary, "arm64e", [binary, "daemons/org.unixnu.power-bridge.plist"], [core / "LICENSE"])

    def bluetooth(out):
        project("QcaBluetooth", blue)
        run(sys.executable, blue / "tools/build-bluetool.py", "--os", "macos27", "--pagesize", PAGE, "--output", out)
        save("bluetool", out, "BlueTool", "BlueTool", "arm64e", ["BlueTool", "com.apple.BlueTool.plist"],
             [blue / "LICENSE", blue / "NOTICE.md", blue / "userland/BlueTool.c"])

    def bt_lib(out):
        if not blue.is_dir():
            project("QcaBluetooth", blue)
        need(read("git", "-C", blue, "rev-parse", "HEAD") == PINS["UniXNU/QcaBluetooth"], "Bluetooth pin")
        run(sys.executable, blue / "tools/build-type0.py", "--os", "macos27", "--pagesize", PAGE, "--output", out)
        lib = "QcaBTType0.dylib"
        save("bt-library", out, lib, lib, "arm64e", [lib],
             [blue / "LICENSE", blue / "NOTICE.md", blue / "userland/Type0.c"])

    def sensor(out):
        project("NativeTouchID", bio)
        run(sys.executable, board / "scripts/build-fingerprint-app.py", out)
        # Upstream deliberately targets arm64 for the standalone service.
        file = "sheng-biometricd"
        save("sensor", out, file, file, "arm64", [file], [board / "LICENSE", bio / "README.md", bio / "sheng_biometricd.m", bio / "sheng_fpc_bridge.c"])

    def network(out):
        project("Ath12kWifi", wifi)
        wifi_sources(wifi)
        run(sys.executable, board / "scripts/build-wifi-userspace.py", out, "macos27", "--page-size", PAGE)
        binary = "bin/unixnu-wpa_supplicant"
        result = json.loads((out / "report.json").read_bytes())
        need(result["supplicant"]["authentication_algorithms_modified"] is False, "unexpected client variant")
        need(not (out / "firmware/join.txt").exists(), "unexpected network config")
        save("wifi", out, binary, binary, "arm64e", [binary, "daemons/org.unixnu.wifi.supplicant.plist", "etc/wifi/wpa_supplicant.conf"],
             [board / "LICENSE", wifi / "deps/wpa_supplicant-2.12/COPYING"])

    builds = {"audio": audio, "power": power, "bluetool": bluetooth, "bt-library": bt_lib, "sensor": sensor, "wifi": network}
    for name, proc in builds.items():
        out = work / "artifacts" / name
        out.mkdir(parents=True)
        print("::group::" + name, flush=True)
        try:
            proc(out)
        except Exception as exc:
            reports[name] = {"status": "failed", "error": type(exc).__name__}
            traceback.print_exc()
            print("::error::Failed component " + name, flush=True)
        finally:
            print("::endgroup::", flush=True)
    (dist / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    sums = [f"{sha(p)}  {p.name}\n" for p in sorted(dist.iterdir())]
    (dist / "SHA256SUMS").write_text("".join(sums))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write("## macOS components\n\n|Component|Result|Architecture|\n|---|---|---|\n")
        for name, r in reports.items():
            f.write(f"|{name}|{r['status']}|{r.get('arch', '–')}|\n")
        f.write("\nBuild and signature checks only. Device testing is still required.\n")
    need(len(reports) == len(builds) and all(r["status"] == "verified" for r in reports.values()), "incomplete component build")


if __name__ == "__main__":
    main()
