import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import zipfile


spec = importlib.util.spec_from_file_location("validate_package", Path(__file__).with_name("validate-package.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
root = "bin/php/"
files = {root + name: b"fixture" for name in (
    "php.exe", "php.ini", "php8ts.dll", "datachannel.dll", "vcruntime140.dll",
    "vcruntime140_1.dll", "msvcp140.dll", "ext/php_bedwire.dll", "ext/php_qmath.dll",
    "ext/php_opcache.dll", "licenses/bedwire/LICENSE", "licenses/qmath/LICENSE", "extras/ssl/openssl.cnf", "extras/ssl/legacy.dll", "run-php.cmd",
)}
versions = (Path(__file__).resolve().parents[1] / "versions.env").read_bytes()
files[root + "native-versions.txt"] = b"\n".join(
    line for line in versions.splitlines() if line.startswith((b"EXT_BEDWIRE_COMMIT=", b"EXT_QMATH_COMMIT=", b"ZIG_VERSION="))
)


def check(archive, files, missing_files):
    zipped = archive.suffix == ".zip"
    for missing in (None, *missing_files):
        with zipfile.ZipFile(archive, "w") if zipped else tarfile.open(archive, "w:gz") as output:
            for name, data in files.items():
                if name == missing:
                    continue
                if zipped:
                    output.writestr(name, data)
                else:
                    member = tarfile.TarInfo(name)
                    member.size = len(data)
                    output.addfile(member, io.BytesIO(data))
        try:
            module.validate(archive)
        except ValueError:
            if missing is None:
                raise
        else:
            assert missing is None, f"Accepted missing {missing}"


with tempfile.TemporaryDirectory() as directory:
    for suffix in ("zip", "tar.gz"):
        check(Path(directory) / f"windows.{suffix}", files, tuple(root + name for name in (
            "datachannel.dll", "ext/php_bedwire.dll", "ext/php_qmath.dll", "vcruntime140.dll", "native-versions.txt", "extras/ssl/openssl.cnf",
        )))
    root = "bin/php7/"
    extensions = root + "lib/php/extensions/no-debug-zts-20240924/"
    files = {root + name: b"fixture" for name in (
        "bin/php", "bin/php.bin", "bin/php.ini", "openssl.cnf", "lib/libdatachannel.so.0", "licenses/bedwire/LICENSE",
        "licenses/qmath/LICENSE", "licenses/zigritedb/LICENSE", "licenses/iris/iris-zig-LICENSE", "licenses/iris/iris-zig-NOTICE",
    )}
    files.update({extensions + name: b"fixture" for name in ("bedwire.so", "qmath.so", "zigritedb.so", "iris.so", "opcache.so")})
    files[root + "native-versions.txt"] = versions
    check(Path(directory) / "linux.tar.gz", files, (extensions + "iris.so", root + "licenses/iris/iris-zig-NOTICE"))
print("Incomplete native packages are rejected")
