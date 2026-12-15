import argparse
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess


ROOT = Path(__file__).resolve().parent
VERSIONS = dict(line.split("=", 1) for line in (ROOT / "versions.env").read_text().splitlines())


def run(*args, cwd=None, env=None):
    result = subprocess.run([str(arg) for arg in args], cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        print(result.stdout, flush=True)
        result.check_returncode()
    return result.stdout.strip()


def checkout(url, revision, destination):
    if not destination.exists():
        run("git", "clone", "--no-checkout", url, destination)
        run("git", "checkout", "--detach", revision, cwd=destination)
    if run("git", "rev-parse", "HEAD", cwd=destination) != revision:
        raise RuntimeError(f"Unexpected source revision in {destination}")


def prepare(work, windows, jobs):
    extension = work / "ext-bedwire"
    checkout("https://github.com/Bedrock-Phanatics/ext-bedwire.git", VERSIONS["EXT_BEDWIRE_COMMIT"], extension)
    if run("zig", "version") != VERSIONS["ZIG_VERSION"]:
        raise RuntimeError("The pinned Zig version is required")
    run("zig", "build", "--fetch", cwd=extension)
    qmath = work / "ext-qmath"
    checkout("https://github.com/Bedrock-Phanatics/ext-qmath.git", VERSIONS["EXT_QMATH_COMMIT"], qmath)
    run("zig", "build", "--fetch", cwd=qmath)
    if not windows:
        # ZigriteDB only stores worlds on Linux
        storage = work / "ext-zigritedb"
        checkout("https://github.com/Bedrock-Phanatics/ext-zigritedb.git", VERSIONS["EXT_ZIGRITEDB_COMMIT"], storage)
        run("zig", "build", "--fetch", cwd=storage)
        iris = work / "ext-iris"
        iris_lib = work / "iris-zig"
        checkout("https://github.com/Bedrock-Phanatics/ext-iris.git", VERSIONS["EXT_IRIS_COMMIT"], iris)
        checkout("https://github.com/TrixNEW/iris-zig.git", VERSIONS["IRIS_ZIG_COMMIT"], iris_lib)
        run("zig", "build", "--fetch", cwd=iris)
        run("zig", "build", "--fetch", cwd=iris_lib)
    zon = (extension / "build.zig.zon").read_text()
    package = re.search(r'\.nethernet\s*=\s*\.\{.*?\.hash\s*=\s*"([^"]+)"', zon, re.S)
    if package is None:
        raise RuntimeError("Missing pinned nethernet package")
    nethernet = extension / "zig-pkg" / package[1]
    prefix = work / "native"
    env = os.environ.copy()
    for key in ("CFLAGS", "CXXFLAGS", "LDFLAGS", "CPPFLAGS", "LIBRARY_PATH", "PKG_CONFIG_PATH"):
        env.pop(key, None)
    if not windows:
        env["NETHERNET_NATIVE_PREFIX"] = str(prefix)
        subprocess.run(["sh", str(nethernet / "tools/setup-native.sh")], env=env, check=True)
        return

    rtc = work / "libdatachannel"
    tls = work / "mbedtls"
    checkout("https://github.com/paullouisageneau/libdatachannel.git", "443f6934d9007eb7076ab7825ba330f355fcbead", rtc)
    checkout("https://github.com/Mbed-TLS/mbedtls.git", "068ff080b369adfac81509f9b57b2afabaf82dc5", tls)
    for source in (rtc, tls):
        run("git", "submodule", "update", "--init", "--recursive", cwd=source)
    for setting in ("set MBEDTLS_SSL_DTLS_SRTP", "set MBEDTLS_AES_ROM_TABLES", "unset MBEDTLS_DEBUG_C", "unset MBEDTLS_SELF_TEST"):
        run("python", tls / "scripts/config.py", "-f", tls / "include/mbedtls/mbedtls_config.h", *setting.split())
    # The pinned nethernet's own Windows setup lists its patches, so the two cannot drift apart.
    listed = re.search(r"\$patchNames = @\((.*?)\)", (nethernet / "tools/setup-native.ps1").read_text(), re.S)
    if listed is None:
        raise RuntimeError("Missing nethernet libdatachannel patch list")
    names = [*re.findall(r"'([a-z0-9-]+)'", listed[1]), "mbedtls-link-order"]
    patches = [nethernet / f"tools/libdatachannel-{name}.patch" for name in names]
    # Existing builds must contain exactly the pinned patches.
    stamp = work / "patched"
    wanted = "\n".join(f"{patch.name} {hashlib.sha256(patch.read_bytes()).hexdigest()}" for patch in patches)
    if not stamp.exists() or stamp.read_text() != wanted:
        run("git", "checkout", "-q", "--", ".", cwd=rtc)
        run("git", "submodule", "foreach", "--quiet", "--recursive", "git checkout -q -- .", cwd=rtc)
        for patch in patches:
            run("git", "apply", patch, cwd=rtc)
        stamp.write_text(wanted)
    common = ["-G", "Visual Studio 17 2022", "-A", "x64", "-DCMAKE_POLICY_DEFAULT_CMP0091=NEW",
              "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL", f"-DCMAKE_INSTALL_PREFIX={prefix}"]
    for source, options in (
        (tls, ["-DENABLE_TESTING=OFF", "-DENABLE_PROGRAMS=OFF", "-DBUILD_SHARED_LIBS=OFF"]),
        (rtc, ["-DNO_TESTS=ON", "-DNO_EXAMPLES=ON", "-DNO_MEDIA=ON", "-DNO_WEBSOCKET=ON",
               "-DUSE_MBEDTLS=ON", "-DBUILD_SHARED_LIBS=ON", f"-DCMAKE_PREFIX_PATH={prefix}"]),
    ):
        build = work / f"{source.name}-build"
        run("cmake", "-S", source, "-B", build, *common, *options, env=env)
        run("cmake", "--build", build, "--config", "Release", "--parallel", jobs, "--target", "install", env=env)
    # Zig consumes this COFF import archive through nethernet's existing build API.
    shutil.copy2(prefix / "lib/datachannel.lib", prefix / "lib/libdatachannel.dll.a")


def install(work, php_source, runtime, windows):
    extension = work / "ext-bedwire"
    prefix = work / "native"
    php = runtime / ("php.exe" if windows else "bin/php")
    if run(php, "-n", "-r", "echo PHP_ZTS ? 'zts' : 'nts';") != "zts":
        raise RuntimeError("Quark requires a ZTS runtime")
    args = ["zig", "build", "-Doptimize=ReleaseSafe", f"-Dnative-prefix={prefix}", "-Dcpu=baseline"]
    if windows:
        # The build directory also holds php8ts.dll, which the linker would pick over the import library.
        php_lib = work / "php-lib"
        php_lib.mkdir(exist_ok=True)
        shutil.copy2(php_source / "x64/Release_TS/php8ts.lib", php_lib / "php8ts.lib")
        args += ["-Dtarget=x86_64-windows-msvc", "-Dwindows-zts=true", f"-Dphp-include-dir={php_source}",
                 f"-Dphp-lib-dir={php_lib}"]
        modules = runtime / "ext"
        libraries = runtime
        name = "php_bedwire.dll"
        for library in (prefix / "bin").glob("*.dll"):
            shutil.copy2(library, libraries / library.name)
        vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
        vs = Path(run(vswhere, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"))
        crt = sorted((vs / "VC/Redist/MSVC").glob("*/x64/Microsoft.VC143.CRT"))
        if not crt:
            raise RuntimeError("MSVC x64 redistributable DLLs are missing")
        for library in crt[-1].glob("*.dll"):
            shutil.copy2(library, libraries / library.name)
        (runtime / "run-php.cmd").write_text('@echo off\nsetlocal\nset "PHPRC=%~dp0php.ini"\n'
                                             'if not defined OPENSSL_CONF set "OPENSSL_CONF=%~dp0extras\\ssl\\openssl.cnf"\n'
                                             'if not defined OPENSSL_MODULES set "OPENSSL_MODULES=%~dp0extras\\ssl"\n'
                                             '"%~dp0php.exe" %*\nexit /b %errorlevel%\n')
    else:
        config = runtime / "bin/php-config"
        args += [f"-Dphp-include-dir={run(config, '--include-dir')}"]
        modules = Path(run(config, "--extension-dir"))
        libraries = runtime / "lib"
        name = "bedwire.so"
        for library in (prefix / "lib").glob("*.so*"):
            target = libraries / library.name
            if target.exists() or target.is_symlink():
                target.unlink()
            if library.is_symlink():
                target.symlink_to(os.readlink(library))
            else:
                shutil.copy2(library, target)
                run("patchelf", "--set-rpath", "$ORIGIN", target)
    subprocess.run(args, cwd=extension, check=True)
    modules.mkdir(parents=True, exist_ok=True)
    shutil.copy2(extension / "zig-out/modules" / name, modules / name)
    names = [name]
    qmath = work / "ext-qmath"
    qmath_args = ["zig", "build", "-Doptimize=ReleaseSafe", "-Dcpu=baseline"]
    if windows:
        qmath_args += ["-Dtarget=x86_64-windows-msvc", "-Dwindows-zts=true", f"-Dphp-include-dir={php_source}", f"-Dphp-lib-dir={work / 'php-lib'}"]
        qmath_name = "php_qmath.dll"
    else:
        qmath_args += [f"-Dphp-include-dir={run(config, '--include-dir')}"]
        qmath_name = "qmath.so"
    subprocess.run(qmath_args, cwd=qmath, check=True)
    shutil.copy2(qmath / "modules" / qmath_name, modules / qmath_name)
    names.append(qmath_name)
    linux_sources = []
    pins = ("EXT_BEDWIRE_COMMIT", "EXT_QMATH_COMMIT", "ZIG_VERSION")
    if not windows:
        storage = work / "ext-zigritedb"
        iris = work / "ext-iris"
        iris_lib = work / "iris-zig"
        zig = ["zig", "build", "-Doptimize=ReleaseSafe", "-Dcpu=baseline"]
        headers = f"-Dphp-include-dir={run(config, '--include-dir')}"
        subprocess.run([*zig, headers], cwd=storage, check=True)
        shutil.copy2(storage / "zig-out/modules/zigritedb.so", modules / "zigritedb.so")
        subprocess.run(zig, cwd=iris_lib, check=True)
        subprocess.run([*zig, "install", "test", headers, f"-Diris-prefix={iris_lib / 'zig-out'}", f"-Dphp={php}"],
                       cwd=iris, check=True)
        shutil.copy2(iris / "zig-out/modules/iris.so", modules / "iris.so")
        names.extend(("zigritedb.so", "iris.so"))
        linux_sources = [storage, iris, iris_lib]
        pins += ("EXT_ZIGRITEDB_COMMIT", "EXT_IRIS_COMMIT", "IRIS_ZIG_COMMIT")
        for library in libraries.rglob("*.so*"):
            if library.is_file() and not library.is_symlink():
                relative = os.path.relpath(libraries, library.parent)
                run("patchelf", "--set-rpath", f"$ORIGIN/{relative}", library)
        run("patchelf", "--set-rpath", "$ORIGIN/../lib", php.with_name("php.bin") if php.with_name("php.bin").exists() else php)
    ini = runtime / ("php.ini" if windows else "bin/php.ini")
    lines = [line for line in ini.read_text().splitlines() if line not in (*(f"extension={n}" for n in names), 'extension_dir="${QUARK_PHP_EXTENSION_DIR}"')]
    ini.write_text("\n".join(lines) + "".join(f"\nextension={n}" for n in names) + "\n")
    manifest = runtime / "native-versions.txt"
    packages = sorted({package.name for source in [extension, qmath, *linux_sources]
                       for package in (source / "zig-pkg").iterdir() if package.is_dir()})
    manifest.write_text("\n".join(f"{key}={VERSIONS[key]}" for key in pins) + "\n" +
                        "\n".join(f"ZIG_PACKAGE={package}" for package in packages) + "\n")
    if not windows:
        storage_licenses = runtime / "licenses/zigritedb"
        storage_licenses.mkdir(parents=True, exist_ok=True)
        for source in [storage, *sorted((storage / "zig-pkg").glob("zigritedb-*"))]:
            for license in source.glob("LICENSE*"):
                shutil.copy2(license, storage_licenses / f"{source.name}-{license.name}")
        iris_licenses = runtime / "licenses/iris"
        iris_licenses.mkdir(parents=True, exist_ok=True)
        for source in [iris, iris_lib, *(iris / "zig-pkg").iterdir(), *(iris_lib / "zig-pkg").iterdir()]:
            for license in [*source.glob("LICENSE*"), *source.glob("NOTICE*")]:
                shutil.copy2(license, iris_licenses / f"{source.name}-{license.name}")
    qmath_licenses = runtime / "licenses/qmath"
    qmath_licenses.mkdir(parents=True, exist_ok=True)
    for source in [qmath, *sorted((qmath / "zig-pkg").iterdir())]:
        for license in source.glob("LICENSE*"):
            shutil.copy2(license, qmath_licenses / f"{source.name}-{license.name}")
    licenses = runtime / "licenses/bedwire"
    licenses.mkdir(parents=True, exist_ok=True)
    for source in [extension, *sorted((extension / "zig-pkg").iterdir())]:
        for license in [*source.glob("LICENSE*"), *source.glob("COPYING*"), *source.glob("vendor/libdeflate/COPYING")]:
            shutil.copy2(license, licenses / f"{source.name}-{license.name}")
    for source in ((work / "libdatachannel"), (work / "mbedtls"), *sorted((work / "libdatachannel/deps").glob("*")),
                   *sorted((extension / "zig-pkg").glob("nethernet-*/.deps/*")),
                   *sorted((extension / "zig-pkg").glob("nethernet-*/.deps/libdatachannel/deps/*"))):
        if source.is_dir():
            for license in [*source.glob("LICENSE*"), *source.glob("COPYING*")]:
                destination = licenses / f"{source.name}-{license.name}"
                if license.is_dir():
                    shutil.copytree(license, destination, dirs_exist_ok=True)
                else:
                    shutil.copy2(license, destination)
    subprocess.run([str(php), "-c", str(ini), "-d", f"extension_dir={modules}", str(ROOT / "tests/generic/native.php")], check=True, timeout=60)
    if not windows:
        real_php = php.with_name("php.bin")
        if not real_php.exists():
            php.rename(real_php)
        relative_modules = os.path.relpath(modules, php.parent)
        php.write_text('#!/usr/bin/env sh\n'
                       'dir=$(dirname "$(readlink -f "$0")")\n'
                       f'export QUARK_PHP_EXTENSION_DIR="$dir/{relative_modules}"\n'
                       'export OPENSSL_CONF="${OPENSSL_CONF:-$dir/../openssl.cnf}"\n'
                       'export OPENSSL_MODULES="${OPENSSL_MODULES:-$dir/../lib/ossl-modules}"\n'
                       'export PHPRC="$dir/php.ini"\n'
                       'exec "$dir/php.bin" "$@"\n')
        php.chmod(0o755)
        with ini.open("a") as stream:
            stream.write('\nextension_dir="${QUARK_PHP_EXTENSION_DIR}"\n')
        subprocess.run([str(php), str(ROOT / "tests/generic/native.php")], check=True, timeout=60)
        subprocess.run(["python3", str(ROOT / "tests/check-libraries.py"), str(runtime)], check=True, timeout=60)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("prepare", "install"))
    parser.add_argument("work", type=Path)
    parser.add_argument("--php-source", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--jobs", default="4")
    args = parser.parse_args()
    windows = platform.system() == "Windows"
    if platform.system() not in ("Linux", "Windows") or platform.machine().lower() not in ("x86_64", "amd64"):
        parser.error("Native Quark packages currently require Linux x86_64 or Windows x64 hosts")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        prepare(work, windows, args.jobs)
    else:
        if args.php_source is None or args.runtime is None:
            parser.error("install requires --php-source and --runtime")
        install(work, args.php_source.resolve(), args.runtime.resolve(), windows)


if __name__ == "__main__":
    main()
