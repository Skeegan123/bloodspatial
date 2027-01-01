#!/usr/bin/env python3
"""Build the optional Vulkan matcher, BloodSplat trainer or Studio viewer plugin."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SUFFIX = {"darwin": ".dylib", "win32": ".dll"}.get(sys.platform, ".so")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=os.environ.get("VULKAN_SDK"))
    parser.add_argument("--include", type=Path, help="Directory containing vulkan/vulkan.h")
    parser.add_argument("--lib", type=Path, help="Directory containing the Vulkan loader")
    parser.add_argument("--glslc", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--splat", action="store_true", help="Build the BloodSplat trainer instead of the matcher")
    mode.add_argument("--studio", action="store_true", help="Build the Studio viewer instead of the matcher")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.studio:
        app, binary, cpp = "studio", "studio", "viewer.cpp"
        kernels = ("project", "histogram", "scan", "scatter", "verify", "quad.vert", "blend.frag", "pack")
    elif args.splat:
        app, binary, cpp = "splat", "bsplat", "trainer.cpp"
        kernels = ("project", "scan", "scatter", "order", "tiles", "optimize", "edit", "reduce")
    else:
        app, binary, cpp, kernels = "cli", "bsfm", "matcher.cpp", ("search", "finish", "rank", "resolve")
    source = ROOT / "apps" / app / "native" / "vulkan"
    windows = sys.platform == "win32"
    if args.sdk:
        args.include = args.include or args.sdk / ("Include" if windows else "include")
        args.lib = args.lib or args.sdk / ("Lib" if windows else "lib")
        args.glslc = args.glslc or args.sdk / ("Bin/glslc.exe" if windows else "bin/glslc")
    compiler = os.environ.get("CXX", "cl" if windows else "c++")
    glslc = args.glslc or shutil.which("glslc")
    if not glslc or not shutil.which(glslc) or not shutil.which(compiler):
        parser.error("Install a Vulkan SDK with glslc and a C++17 compiler, or supply their paths.")
    out = (args.output or ROOT / "bin" / (binary + "-vulkan" + SUFFIX)).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bsfm-vk-", dir=out.parent) as name:
        tmp = Path(name)
        with (tmp / "shaders.h").open("w", encoding="ascii") as header:
            for kernel in kernels:
                code = tmp / (kernel + ".spv")
                shader = source / (kernel if "." in kernel else kernel + ".comp")
                subprocess.run([glslc, "--target-env=vulkan1.1", "-O", shader, "-o", code], check=True)
                words = struct.iter_unpack("<I", code.read_bytes())
                print(f"static const uint32_t {shader.stem}Code[] = {{", file=header)
                for i, (word,) in enumerate(words):
                    print(f"0x{word:08x}u,", end="\n" if i % 8 == 7 else " ", file=header)
                print("\n};", file=header)
        target = tmp / out.name
        if windows:
            cmd = [compiler, "/nologo", "/std:c++17", "/O2", "/EHsc", "/LD", f"/I{tmp}"]
            if args.include:
                cmd.append(f"/I{args.include.resolve()}")
            cmd += [source / cpp, f"/Fe:{target}", "/link", "vulkan-1.lib"]
            if args.lib:
                cmd.append(f"/LIBPATH:{args.lib.resolve()}")
        else:
            cmd = [compiler, "-std=c++17", "-O3", "-fvisibility=hidden", "-fPIC", "-pthread",
                   "-dynamiclib" if sys.platform == "darwin" else "-shared", f"-I{tmp}"]
            if args.include:
                cmd.append(f"-I{args.include.resolve()}")
            if args.lib:
                cmd += [f"-L{args.lib.resolve()}", f"-Wl,-rpath,{args.lib.resolve()}"]
            cmd += [source / cpp, "-lvulkan", "-o", target]
        subprocess.run(cmd, cwd=tmp, check=True)
        os.replace(target, out)
    if args.studio:
        print(f"Set BSTUDIO_VULKAN_LIBRARY to {out} to accelerate the Studio viewer.")
    else:
        print(f"Set {binary.upper()}_VULKAN_LIBRARY to {out} and use --backend vulkan.")


if __name__ == "__main__":
    main()
