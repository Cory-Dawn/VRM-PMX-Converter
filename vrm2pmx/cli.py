# -*- coding: utf-8 -*-
"""Command line entry point: python -m vrm2pmx.cli a.vrm b.vrm --scale 14"""
from __future__ import annotations

import argparse
import os
import math
import sys

from .batch import available_name, folder_key, model_name_for_file
from .convert import ConvertOptions, Converter
from .validate import validate
from .reverse import convert_pmx


def main(argv=None):
    ap = argparse.ArgumentParser(description="VRM 0.x → PMX 批量转换", allow_abbrev=False)
    ap.add_argument("inputs", nargs="+", help="一个或多个 .vrm 文件，开启实验性反转后支持 .pmx")
    ap.add_argument("-o", "--out", default="", help="输出目录（默认与源文件同目录）")
    ap.add_argument("-s", "--scale", type=float, default=14.0, help="缩放倍数，默认 14")
    ap.add_argument("-p", "--pose", type=float, default=30.0, help="手臂下摆角度，0 表示保持 T-pose")
    ap.add_argument("--no-physics", action="store_true", help="不生成物理")
    ap.add_argument("--strength", type=float, default=1.0, help="物理强度倍率（仅旧预设使用）")
    ap.add_argument("--preset", default="universal", help="物理预设，默认 universal（通用版 v14，不按名称分类）；旧正式版 final；诊断 universal_nocol（通用版无碰撞）、final_v14singles（final + v14 单段链）；旧版 universal_v7 / universal_v6 / universal_soft / universal_v5 仅供对比；调试可用 zero/chain 等")
    ap.add_argument("--softness", type=float, default=0.75,
                    help="通用版柔软度，默认 0.75；调小更硬、回落更快，建议 0.55–1.0")
    ap.add_argument("--no-auto-morphs", action="store_true",
                    help="VRM 转 PMX 时只导出已登记表情，关闭自动补全未登记形态键")
    ap.add_argument("--jp-names", action="store_true", help="把材质/形态键名称里的中文换成日文字形")
    ap.add_argument("--adjustment-bones", action="store_true", help="生成动作修正用调整骨（默认位于模型左侧）")
    ap.add_argument("--adjustment-offset", type=float, nargs=3, metavar=("X", "Y", "Z"),
                    default=(-20.0, 0.0, 0.0), help="调整骨位置偏移，默认 -20 0 0")
    reverse = ap.add_argument_group("实验性功能")
    reverse.add_argument("--experimental-reverse", action="store_true", help="启用 PMX → VRM 0.x，仅本次生效")
    reverse.add_argument("--author", default="", help="反向导出 VRM 的原作者名")
    reverse.add_argument("--overwrite-vrm", action="store_true", help="允许覆盖已存在的反向输出 VRM")
    args = ap.parse_args(argv)

    if not all(math.isfinite(value) for value in args.adjustment_offset):
        ap.error("调整骨位置必须为有限数值")

    ok = 0
    reserved = {folder_key(os.path.dirname(os.path.abspath(p))) for p in args.inputs}
    for path in args.inputs:
        print(f"\n===== {os.path.basename(path)} =====")
        is_pmx = path.lower().endswith(".pmx")
        if is_pmx and not args.experimental_reverse:
            print("已跳过 PMX。请添加 --experimental-reverse 开启实验性 PMX → VRM 0.x 转换。")
            continue
        opt = ConvertOptions(
            scale=args.scale,
            pose_angle_deg=args.pose,
            export_physics=not args.no_physics,
            physics_strength=args.strength,
            physics_softness=args.softness,
            physics_preset=args.preset,
            localize_names=args.jp_names,
            auto_morphs=not args.no_auto_morphs,
            adjustment_bones=args.adjustment_bones,
            adjustment_offset=tuple(args.adjustment_offset),
            out_dir=args.out,
        )
        try:
            if len(args.inputs) > 1:
                base = model_name_for_file(path)
                root = args.out or os.path.dirname(os.path.abspath(path))
                if folder_key(os.path.join(root, base)) in reserved:
                    opt.model_name = available_name(base, root, reserved)
                    print(f"提示：为保护本批输入或同名输出，另存为 {opt.model_name}")
                reserved.add(folder_key(os.path.join(root, opt.model_name or base)))
            if is_pmx:
                opt.overwrite = args.overwrite_vrm
                output, summary, warnings = convert_pmx(path, opt, args.author)
                for warning in warnings:
                    print("提示：", warning)
                print(f"输出：{output}\n{summary}\nVRM 0.x 回读自检通过")
                ok += 1
                continue
            rep = Converter(opt).convert(path)
            if not rep.ok:
                print("失败：", "；".join(rep.errors))
                continue
            problems = validate(rep.out_pmx)
        except Exception as exc:
            print("失败：", exc)
            continue
        for w in rep.warnings:
            print("提示：", w)
        print(f"输出：{rep.out_pmx}")
        print(f"顶点 {rep.vertices}  三角面 {rep.triangles}  骨骼 {rep.bones}  "
              f"表情 {rep.morphs}  材质 {rep.materials}  贴图 {rep.textures}")
        if rep.rigid_bodies:
            print(f"物理：刚体 {rep.rigid_bodies}  关节 {rep.joints}")
        if problems:
            for p in problems:
                print("自检问题：", p)
            continue
        print("自检通过")
        ok += 1
    print(f"\n完成 {ok}/{len(args.inputs)}")
    return 0 if ok == len(args.inputs) else 1


if __name__ == "__main__":
    sys.exit(main())
