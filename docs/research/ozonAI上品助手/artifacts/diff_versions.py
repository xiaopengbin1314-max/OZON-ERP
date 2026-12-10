#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""版本差分工具：对比两个版本的插件目录 / zip。

用法：
    python diff_versions.py <旧版本目录或zip> <新版本目录或zip> [输出json]

输出：
    - 文件增删与大小变化
    - manifest 差异（permissions / host_permissions / content_scripts 数量）
    - 新增/消失的中文文案（用于判断新功能方向）
"""
import json
import os
import re
import sys
import zipfile

CJK = re.compile(r"[\u4e00-\u9fff][\u4e00-\u9fff\w：:（）()，,。.\-【】\[\] ]{1,30}")


def read_entries(src):
    """返回 {相对路径: bytes}，支持目录或 zip。"""
    out = {}
    if os.path.isdir(src):
        for root, _, files in os.walk(src):
            for f in files:
                p = os.path.join(root, f)
                rel = os.path.relpath(p, src).replace("\\", "/")
                out[rel] = open(p, "rb").read()
    else:
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                rel = i.filename.split("/", 1)[-1]
                out[rel] = z.read(i)
    return out


def manifest(entries):
    raw = entries.get("manifest.json")
    return json.loads(raw.decode("utf-8")) if raw else {}


def labels(entries, names):
    s = set()
    for n in names:
        raw = entries.get(n)
        if not raw:
            continue
        try:
            text = raw.decode("utf-8", "ignore")
        except Exception:
            continue
        s |= {x.strip() for x in CJK.findall(text) if 2 <= len(x.strip()) <= 30}
    return s


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    old, new = sys.argv[1], sys.argv[2]
    out_path = sys.argv[3] if len(sys.argv) > 3 else "diff.json"

    a, b = read_entries(old), read_entries(new)
    ma, mb = manifest(a), manifest(b)

    ha = set(ma.get("host_permissions", []))
    hb = set(mb.get("host_permissions", []))
    result = {
        "only_in_old": sorted(set(a) - set(b)),
        "only_in_new": sorted(set(b) - set(a)),
        "size_changed": sorted(
            [k, len(a[k]), len(b[k])]
            for k in set(a) & set(b)
            if len(a[k]) != len(b[k])
        ),
        "manifest": {
            "permissions_old": ma.get("permissions"),
            "permissions_new": mb.get("permissions"),
            "host_only_new": sorted(hb - ha),
            "host_only_old": sorted(ha - hb),
            "content_scripts": [
                len(ma.get("content_scripts", [])),
                len(mb.get("content_scripts", [])),
            ],
            "version": [ma.get("version"), mb.get("version")],
        },
        "labels": {
            "new": sorted(labels(b, ["index.ts.js", "pluginCheckbox.js", "index.html.js",
                                     "ozon-main.js.js", "userSystemSettingsSync.js"])
                          - labels(a, ["index.ts.js", "pluginCheckbox.js", "index.html.js",
                                       "ozon-main.js.js", "userSystemSettingsSync.js"])),
        },
    }
    open(out_path, "w", encoding="utf-8").write(json.dumps(result, ensure_ascii=False, indent=1))
    print("only_old=%d only_new=%d changed=%d new_labels=%d"
          % (len(result["only_in_old"]), len(result["only_in_new"]),
             len(result["size_changed"]), len(result["labels"]["new"])))
    print("host_only_new:", result["manifest"]["host_only_new"])
    print("content_scripts:", result["manifest"]["content_scripts"])


if __name__ == "__main__":
    main()
