"""Replay the 2026-11-20 Linux matrix on Apple Silicon, plus the registry baseline."""
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
URL, PORT = "url-parse4cj", "requires-port4cj"
REPOS = {URL: HERE.parents[1], PORT: HERE.parents[1].parent / PORT}
HISTORY = {URL: "c2212d8b0d92e566d48aff416f8c0e014369e31a",
           PORT: "ec05568f8424415dda6fd523f9db5aadae249e72"}
CURRENT = {URL: "143d4ed997e5fd28bfaf377959b02a504ce1f23d",
           PORT: "799a088377fff38cb3e3b4eef01ef501aafc5914"}
SDK = json.loads((HERE / "sdk.json").read_text())
CORPORA = json.loads((REPOS[URL] / "doc/validation-linux-arm64.json").read_text())["crossArchitectureCorpora"]
EXAMPLES = {URL: URL + "/examples/migration", PORT: PORT + "/examples/basic"}
INVALID = ["", " ", "\t", "-1", "4294967296", "1.5", "NaN", "Infinity", "abc", "+1", "0x2a", "1e2", "42\n", "１２"]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def prepare(work, version, archive):
    require(digest(archive) == SDK[version]["sha256"], "Wrong SDK archive")
    subprocess.run(["tar", "-xf", archive, "-C", work], check=True)
    sdk = work / "cangjie"
    # Bundled LLD cannot parse the arm64e.x1 targets in Apple's 27.3 SDK.
    # Redirect only the freshly extracted private linker symlink.
    linker = sdk / "third_party/llvm/bin/ld64.lld"
    require(linker.is_symlink() and linker.readlink() == Path("lld"), linker)
    wrapper = work / "darwin-ld"
    wrapper.write_text('#!/bin/sh\nexec /usr/bin/xcrun ld -no_fixup_chains "$@"\n')
    wrapper.chmod(0o700)
    linker.unlink()
    linker.symlink_to(wrapper)
    ssl = Path(os.environ.get("OPENSSL_LIB", "/opt/homebrew/opt/openssl@4/lib"))
    node = Path(shutil.which("node"))
    (work / "home").mkdir()
    (work / "tmp").mkdir()
    return dict(HOME=str(work / "home"), CJPM_HOME=str(work / "home/.cjpm"),
                TMPDIR=str(work / "tmp") + "/", LANG="en_US.UTF-8",
                CANGJIE_HOME=str(sdk), SDKROOT=os.environ.get("SDKROOT") or subprocess.check_output(
                    ["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip(),
                DYLD_LIBRARY_PATH=f"{sdk}/runtime/lib/darwin_aarch64_cjnative:{sdk}/tools/lib:{ssl}",
                PATH=f"{sdk}/bin:{sdk}/tools/bin:{node.parent}:/usr/bin:/bin:/usr/sbin:/sbin")


def verify(version, archive, current):
    name = "registry" if current else "historical"
    work = Path(tempfile.mkdtemp(prefix=f"{name}-{version}-", dir=Path.cwd()))
    print(work, flush=True)
    env = prepare(work, version, archive)
    logs = work / "logs"
    logs.mkdir()
    refs = CURRENT if current else HISTORY
    steps = []

    def run(directory, *args, seed=None, invalid=False):
        local = env.copy()
        if seed is not None:
            local["UPSTREAM_SEED"] = seed
        if invalid:
            args = (shutil.which("node"), *args[1:])
            local["PATH"] = str(work / "empty")
        result = subprocess.run(args, cwd=work / directory, env=local, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240)
        output = result.stdout
        log = f"{len(steps)+1:03}.log"
        (logs / log).write_text(output.replace(str(work), "<work>"))
        steps.append(dict(cwd=directory, argv=[Path(args[0]).name, *args[1:]], seed=seed,
                          emptyPath=invalid, exit=result.returncode, log=log))
        (logs / "steps.json").write_text(json.dumps(steps, indent=2) + "\n")
        print(version, name, len(steps), directory, *args, repr(seed), result.returncode, flush=True)
        if invalid:
            require(result.returncode != 0 and "UPSTREAM_SEED must contain decimal digits" in output, output)
        else:
            require(result.returncode == 0, output[-2500:])
        return output.strip()

    info = {"sdk": version, "sha256": SDK[version]["sha256"], "refs": refs,
            "linker": run(".", "xcrun", "ld", "-version_details"),
            "appleSDK": Path(env["SDKROOT"]).resolve().name,
            "arch": run(".", "uname", "-m"), "macOS": run(".", "sw_vers", "-productVersion"),
            "build": run(".", "sw_vers", "-buildVersion"), "node": run(".", "node", "-v"),
            "cjc": run(".", "cjc", "-v"), "cjpm": run(".", "cjpm", "-v")}
    (logs / "environment.json").write_text(json.dumps(info, indent=2) + "\n")
    require(info["arch"] == "arm64" and version in info["cjc"] and version in info["cjpm"]
            and "aarch64-apple-darwin" in info["cjc"], info)
    for binary in ("cangjie/bin/cjc", "cangjie/tools/bin/cjpm"):
        require("Mach-O 64-bit executable arm64" in run(".", "file", binary), binary)
    for repo, ref in refs.items():
        data = subprocess.check_output(["git", "-C", REPOS[repo], "archive", f"--prefix={repo}/", ref])
        subprocess.run(["tar", "-xf", "-", "-C", work], input=data, check=True)

    for directory in (PORT, EXAMPLES[PORT], URL, EXAMPLES[URL], URL + "/tests/compatibility"):
        run(directory, "cjpm", "clean")
    if current:
        run(URL, "cjpm", "update")
    for mode, flags in (("release", []), ("debug", ["-g"])):
        for repo, count in ((PORT, 9), (URL, 26)):
            run(repo, "cjpm", "build", *flags)
            output = run(repo, "cjpm", "test", *flags, "--no-color", "--no-progress")
            require(f"PASSED: {count}, SKIPPED: 0, ERROR: 0" in output and "FAILED: 0" in output, output)
            run(EXAMPLES[repo], "cjpm", "run", *flags)
            exe = f"target/{mode}/bin/main"
            require("Mach-O 64-bit executable arm64" in run(EXAMPLES[repo], "file", exe), exe)
    run(".", "cjpm", "init", "--name", "dual_consumer", "--type", "executable", "--path", "consumer")
    package = "url_parse4cj" if current else "url_parse"
    port = '"1.0.0"' if current else '{ path = "../requires-port4cj" }'
    with (work / "consumer/cjpm.toml").open("a") as manifest:
        manifest.write(f'\nrequires_port = {port}\n{package} = {{ path = "../url-parse4cj" }}\n')
    source = (HERE / "consumer.cj").read_text().replace("import url_parse.*", f"import {package}.*")
    (work / "consumer/src/main.cj").write_text(source)
    for mode, flags in (("release", []), ("debug", ["-g"])):
        require("Dual dependency consumer: 8 checks passed" in run("consumer", "cjpm", "run", *flags), mode)
        require("Mach-O 64-bit executable arm64" in run("consumer", "file", f"target/{mode}/bin/main"), mode)

    report = work / URL / "target/compatibility-results.json"
    generated = work / PORT / "target/upstream-compat/src/main.cj"
    for seed in ([None] if current else [None, *CORPORA, "00042"]):
        key = str(int(seed)) if seed is not None else "20261021"
        port_output = run(PORT, "node", "scripts/check_upstream.cjs", seed=seed)
        require("Upstream compatibility: 11970 cases passed" in port_output, port_output)
        run(URL, "node", "scripts/check_upstream.cjs", seed=seed)
        result = json.loads(report.read_text())
        require(result["seed"] == int(key) and result["comparisons"] == 5240 and
                result["upstreamTests"] == 101 and result["mismatches"] == [], result)
        require(result["inputSha256"] == CORPORA[key]["urlInputSha256"], key)
        require(digest(generated) == CORPORA[key]["portSourceSha256"], key)
        shutil.copyfile(report, logs / f"url-{seed}.json")
    if not current:
        (work / "empty").mkdir()
        for repo, watched in ((PORT, generated), (URL, report)):
            before = digest(watched)
            for value in INVALID:
                run(repo, "node", "scripts/check_upstream.cjs", seed=value, invalid=True)
                require(digest(watched) == before, value)
    (logs / "passed").write_text(version + "\n")
    print("PASS", version, name, flush=True)


if __name__ == "__main__":
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "Native Apple Silicon only")
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in SDK or sys.argv[2] not in ("historical", "registry"):
        sys.exit("Usage: python3 verify.py SDK_VERSION historical|registry [SDK_ARCHIVE]")
    version, kind = sys.argv[1:3]
    require(version != "1.0.5" or kind == "historical", "Registry baseline requires SDK >= 1.1.0")
    if len(sys.argv) == 4:
        archive = Path(sys.argv[3]).resolve()
    else:
        archive = Path.cwd() / f"cangjie-sdk-mac-aarch64-{version}.tar.gz"
        if not archive.exists():
            with tempfile.NamedTemporaryFile(dir=Path.cwd(), delete=False) as download:
                subprocess.run(["curl", "--proto", "=https", "-fSL", "--retry", "3", SDK[version]["url"]],
                               stdout=download, check=True)
            require(digest(Path(download.name)) == SDK[version]["sha256"], "Wrong download")
            Path(download.name).replace(archive)
    verify(version, archive, kind == "registry")
