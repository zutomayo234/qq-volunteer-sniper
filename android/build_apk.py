# -*- coding: utf-8 -*-
"""零 Gradle 构建「志愿突击」Android APK（aapt2 + javac + d8 + zipalign + apksigner）。

用法：
    python android/build_apk.py            # 自动找 ANDROID_HOME / D:\\Sdk / %LOCALAPPDATA%\\Android\\Sdk
    python android/build_apk.py --sdk D:\\Sdk
产物：
    dist/志愿突击-v1.0.0.apk   （同时复制一份到项目根目录，方便直接发到手机）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "app" / "src" / "main"
BUILD = HERE / "build"
DIST = HERE.parent / "dist"
VERSION_NAME = "1.1.0"
VERSION_CODE = "2"
MIN_SDK = "24"
TARGET_SDK = "34"
APP_NAME = f"志愿突击-v{VERSION_NAME}.apk"


def run(cmd: list[str], cwd: Path | None = None, quiet: bool = False) -> None:
    if not quiet:
        print("  $", " ".join(str(c) for c in cmd[:6]), "..." if len(cmd) > 6 else "", flush=True)
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        print(p.stdout)
        print(p.stderr, file=sys.stderr)
        raise SystemExit(f"命令失败（退出码 {p.returncode}）: {cmd[0]}")
    if p.stdout.strip() and not quiet:
        tail = "\n".join(p.stdout.strip().splitlines()[-6:])
        print("   ", tail.replace("\n", "\n    "))


def find_sdk(cli: str = "") -> Path:
    cands = [cli, os.environ.get("ANDROID_HOME", ""), os.environ.get("ANDROID_SDK_ROOT", ""),
             r"D:\Sdk", r"C:\Android\Sdk", os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk")]
    for c in cands:
        if c and (Path(c) / "build-tools").is_dir():
            return Path(c)
    raise SystemExit("找不到 Android SDK。请安装 Android SDK（含 build-tools 与 platforms），或设置 ANDROID_HOME，或用 --sdk 指定。")


def newest(dir_path: Path) -> Path:
    dirs = [d for d in dir_path.iterdir() if d.is_dir()]
    if not dirs:
        raise SystemExit(f"{dir_path} 下没有任何版本目录")


    def key(d: Path):
        parts = []
        for x in d.name.replace("-", ".").split("."):
            parts.append(int(x) if x.isdigit() else 0)
        return parts
    return sorted(dirs, key=key)[-1]


def find_jdk_tool(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    home = os.environ.get("JAVA_HOME", "")
    if home and (Path(home) / "bin" / exe).exists():
        return str(Path(home) / "bin" / exe)
    w = shutil.which(name)
    if w:
        return w
    raise SystemExit(f"找不到 JDK 工具: {name}（请设置 JAVA_HOME 指向 JDK 17+）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sdk", default="")
    args = ap.parse_args()

    sdk = find_sdk(args.sdk)
    bt = newest(sdk / "build-tools")
    aapt2 = bt / "aapt2.exe"
    zipalign = bt / "zipalign.exe"
    d8_jar = bt / "lib" / "d8.jar"
    apksigner_jar = bt / "lib" / "apksigner.jar"
    platforms = [p for p in (sdk / "platforms").iterdir() if (p / "android.jar").exists()]
    platform = next((p for p in platforms if p.name == f"android-{TARGET_SDK}"), None) or newest(sdk / "platforms")
    android_jar = platform / "android.jar"

    java = find_jdk_tool("java")
    javac = find_jdk_tool("javac")
    jar_tool = find_jdk_tool("jar")
    keytool = find_jdk_tool("keytool")
    print(f"SDK: {sdk}\nbuild-tools: {bt.name}\nplatform: {platform.name}\nJDK: {Path(javac).parent}")

    BUILD.mkdir(parents=True, exist_ok=True)
    # 只清理构建自己的中间产物（不动 build 目录里可能存在的其它文件）
    for sub in ("res", "gen", "classes", "dex"):
        target = BUILD / sub
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True, exist_ok=True)
    for fname in ("app-base.apk", "classes.jar", "app-unsigned.apk", "app-aligned.apk"):
        f = BUILD / fname
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass
    gen_dir = BUILD / "gen"
    classes_dir = BUILD / "classes"
    dex_dir = BUILD / "dex"

    # 1) 编译资源
    print("\n[1/8] aapt2 compile 资源")
    res_zip = BUILD / "res" / "resources.zip"
    run([str(aapt2), "compile", "--dir", str(MAIN / "res"), "-o", str(res_zip)])

    # 2) 链接资源 + 生成 R.java + 打包 APK 骨架
    print("[2/8] aapt2 link 生成 APK 骨架与 R.java")
    base_apk = BUILD / "app-base.apk"
    run([
        str(aapt2), "link", "-o", str(base_apk), "-I", str(android_jar),
        "--manifest", str(MAIN / "AndroidManifest.xml"),
        "-R", str(res_zip), "-A", str(MAIN / "assets"),
        "--java", str(gen_dir), "--auto-add-overlay",
        "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", VERSION_CODE, "--version-name", VERSION_NAME,
    ])

    # 3) javac 编译 Java 源码
    print("[3/8] javac 编译 Java 源码")
    sources = [str(p) for p in (MAIN / "java").rglob("*.java")] + [str(p) for p in gen_dir.rglob("*.java")]
    run([
        javac, "-encoding", "UTF-8", "-source", "8", "-target", "8",
        "-bootclasspath", str(android_jar), "-classpath", str(android_jar),
        "-d", str(classes_dir), *sources,
    ])

    # 4) 打成 jar 交给 d8
    print("[4/8] d8 转 dex（min-api 24）")
    classes_jar = BUILD / "classes.jar"
    run([jar_tool, "cf", str(classes_jar), "-C", str(classes_dir), "."], quiet=True)
    run([
        java, "-cp", str(d8_jar), "com.android.tools.r8.D8", "--release",
        "--lib", str(android_jar), "--min-api", MIN_SDK, "--output", str(dex_dir), str(classes_jar),
    ])

    # 5) 把 classes.dex 塞进 APK
    print("[5/8] 合并 classes.dex")
    unsigned_apk = BUILD / "app-unsigned.apk"
    shutil.copyfile(base_apk, unsigned_apk)
    with zipfile.ZipFile(unsigned_apk, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(dex_dir / "classes.dex", "classes.dex")

    # 6) 对齐
    print("[6/8] zipalign 4 字节对齐")
    aligned_apk = BUILD / "app-aligned.apk"
    run([str(zipalign), "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)])

    # 7) 签名（首次自动生成个人签名 keystore；以后升级保持同一个 key）
    ks = HERE / "keystore" / "volunteer.keystore"
    ks.parent.mkdir(exist_ok=True)
    if not ks.exists():
        print("[7/8] 生成签名密钥（首次）")
        run([
            keytool, "-genkeypair", "-keystore", str(ks), "-storetype", "PKCS12",
            "-storepass", "android", "-alias", "volunteer", "-keyalg", "RSA", "-keysize", "2048",
            "-validity", "10950", "-dname", "CN=VolunteerSniper, OU=Personal, O=Personal, L=Local, ST=Local, C=CN",
        ], quiet=True)
    else:
        print("[7/8] 使用已有签名密钥")
    DIST.mkdir(exist_ok=True)
    out_apk = DIST / APP_NAME
    run([
        java, "-jar", str(apksigner_jar), "sign", "--ks", str(ks), "--ks-key-alias", "volunteer",
        "--ks-pass", "pass:android", "--key-pass", "pass:android", "--out", str(out_apk), str(aligned_apk),
    ])

    # 8) 校验 + 复制
    print("[8/8] 校验签名并输出")
    run([java, "-jar", str(apksigner_jar), "verify", "--print-certs", str(out_apk)])
    shutil.copyfile(out_apk, HERE.parent / APP_NAME)
    badging = subprocess.run([str(aapt2), "dump", "badging", str(out_apk)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    for ln in badging.stdout.splitlines():
        if ln.startswith(("package:", "application-label", "sdkVersion", "targetSdkVersion", "launchable-activity")):
            print("  ", ln[:160])
    size = out_apk.stat().st_size / 1024
    print(f"\n✔ 构建成功：{out_apk}  ({size:.0f} KB)")
    print(f"  已复制到项目根目录：{HERE.parent / APP_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
